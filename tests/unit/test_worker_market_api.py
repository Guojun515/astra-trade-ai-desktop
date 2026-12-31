"""Worker 行情接口测试：批量行情、TTL 缓存与参数校验。"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_backend_api import FakeManager

from astra_trade.backend.app import create_app
from astra_trade.backend.modules.trading.service import get_account_pnl
from astra_trade.common.domain.trading import (
    FillSnapshot,
    OrderSide,
    PositionSide,
    PositionSnapshot,
)

TOKEN = "test-token"
HEADERS = {"X-Astra-Token": TOKEN}


class FakeMarket:
    """记录调用次数的假行情服务。"""

    def __init__(self) -> None:
        self.calls = 0

    async def tickers(self, symbols: Any = None) -> dict[str, dict[str, Any]]:
        """返回全市场行情快照。"""
        self.calls += 1
        return {
            "BTC-USDT": {"last_price": "100"},
            "ETH-USDT": {"last_price": "200"},
            "SOL-USDT": {"last_price": "300"},
        }


class FakeTradingAccountService:
    """记录交易服务调用的假实现。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def get_market_data(self, symbol: str) -> dict[str, Any]:
        """返回预设的行情快照。"""
        self.calls.append(("get_market_data", {"symbol": symbol}))
        return {"last_price": "100"}

    async def get_kline(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, Any]]:
        """返回预设的 K 线列表。"""
        self.calls.append(("get_kline", {"symbol": symbol, "timeframe": timeframe, "limit": limit}))
        return [{"open_time_ms": 1}]

    async def edit_strategy(self, params: dict[str, Any]) -> dict[str, Any]:
        """返回预设的策略编辑结果。"""
        self.calls.append(("edit_strategy", dict(params)))
        return {"strategy_id": params.get("strategy_id"), "status": "draft"}

    async def check_strategy_risk(self, params: dict[str, Any]) -> dict[str, Any]:
        """风控预检默认通过。"""
        self.calls.append(("check_strategy_risk", dict(params)))
        return {"approved": True}


class FakeRuntime:
    """只提供行情相关成员的假运行时。"""

    def __init__(self) -> None:
        self.market = FakeMarket()
        self.tools = FakeTradingAccountService()

    def account_service_for(self, account: str | None = None) -> FakeTradingAccountService:
        """返回交易服务替身。"""
        return self.tools


class FakeHub:
    """记录清理参数的假行情总线。"""

    def __init__(self) -> None:
        self.deep: list[bool] = []

    def clear_snapshots(self, *, deep: bool = False) -> int:
        """记录是否深清理，并返回固定条目数。"""
        self.deep.append(deep)
        return 3


class FakeKlineStore:
    """记录节流表重置次数。"""

    def __init__(self) -> None:
        self.resets = 0

    def reset_throttle(self) -> None:
        """计数一次重置。"""
        self.resets += 1


def _patch_shrink(monkeypatch: Any) -> None:
    """把 SQLite 收缩替成空操作，避免单元测试真的连库。"""
    import astra_trade.backend.infra.db.engine as db_module

    async def noop() -> None:
        return None

    monkeypatch.setattr(db_module, "shrink_memory", noop)


def build_client() -> tuple[TestClient, FakeRuntime]:
    """构造测试客户端与假运行时。"""
    runtime = FakeRuntime()
    runtime.kline_session_mode = "rolling_24h"  # type: ignore[attr-defined]
    app = create_app(  # type: ignore[arg-type]
        FakeManager(),
        TOKEN,
        start_runtime=False,
        worker_runtime=runtime,
    )
    return TestClient(app), runtime


def _patch_system_config(monkeypatch: Any) -> None:
    """拦住清理时间写入，避免单元测试连接真实数据库。"""
    import astra_trade.backend.modules.system.service.system_service as system_service

    async def noop(_now_ms: int) -> None:
        return None

    monkeypatch.setattr(system_service, "_save_last_cleanup_ms", noop)


def test_market_tickers_filters_and_caches() -> None:
    """验证批量行情按请求代码过滤，且 TTL 内复用同一份快照。"""
    client, runtime = build_client()
    with client:
        first = client.get(
            "/api/market/tickers",
            headers=HEADERS,
            params={"symbols": "BTC-USDT,ETH-USDT"},
        )
        second = client.get(
            "/api/market/tickers",
            headers=HEADERS,
            params={"symbols": "SOL-USDT"},
        )

    assert first.status_code == 200
    assert set(first.json()["tickers"]) == {"BTC-USDT", "ETH-USDT"}
    assert set(second.json()["tickers"]) == {"SOL-USDT"}
    assert runtime.market.calls == 1


def test_market_tickers_requires_symbols_and_token() -> None:
    """验证批量行情校验 symbols 参数与内部令牌。"""
    client, runtime = build_client()
    with client:
        empty = client.get("/api/market/tickers", headers=HEADERS)
        anonymous = client.get("/api/market/tickers", params={"symbols": "BTC-USDT"})

    assert empty.status_code == 400
    assert anonymous.status_code == 401
    assert runtime.market.calls == 0


def test_worker_cleanup_clears_snapshots(monkeypatch: Any) -> None:
    """验证内存清理按 deep 清理行情快照并重置落库节流。"""
    _patch_shrink(monkeypatch)
    _patch_system_config(monkeypatch)
    client, runtime = build_client()
    hub = FakeHub()
    store = FakeKlineStore()
    runtime.market_hub = hub  # type: ignore[attr-defined]
    runtime.kline_store = store  # type: ignore[attr-defined]

    with client:
        response = client.post("/api/system/cleanup", headers=HEADERS, json={"deep": True})

    assert response.status_code == 200
    payload = response.json()["details"]["worker"]
    assert payload["deep"] is True
    assert payload["market_snapshots"] == 3
    assert payload["expired_cache"] == 0
    assert hub.deep == [True]
    assert store.resets == 1


@pytest.mark.asyncio
async def test_market_tickers_does_not_block_on_slow_day_open_warmup() -> None:
    """utc_8 模式下冷缓存预热当日开盘价不得阻塞 ``market_tickers`` 立即返回。"""
    import asyncio
    import time
    from types import SimpleNamespace

    from astra_trade.backend.modules.market.service.market_query_service import market_tickers

    class _SlowService:
        async def get_kline(self, _symbol: str, _tf: str, _limit: int) -> list[dict[str, Any]]:
            await asyncio.sleep(1.0)
            return []

    class _FastMarket:
        async def tickers(self) -> dict[str, dict[str, Any]]:
            return {"BTC-USDT": {"last_price": "50000", "change_percent_24h": "1.2"}}

    runtime = SimpleNamespace(
        kline_session_mode="utc_8",
        market=_FastMarket(),
        account_service_for=lambda _acc: _SlowService(),
    )
    started = time.perf_counter()
    res = await market_tickers(runtime, wanted=["BTC-USDT"])
    elapsed = time.perf_counter() - started
    assert "BTC-USDT" in res
    assert elapsed < 0.3
    for task in list(runtime._market_query_state.day_open_tasks):
        task.cancel()
    await asyncio.gather(*list(runtime._market_query_state.day_open_tasks), return_exceptions=True)


def test_worker_cleanup_without_hub(monkeypatch: Any) -> None:
    """验证没有行情总线的运行时也能安全清理。"""
    _patch_shrink(monkeypatch)
    _patch_system_config(monkeypatch)
    client, _ = build_client()

    with client:
        response = client.post("/api/system/cleanup", headers=HEADERS)

    assert response.status_code == 200
    payload = response.json()["details"]["worker"]
    assert payload["deep"] is False
    # 没有总线时不返回行情快照统计，避免界面误以为清了数据。
    assert "market_snapshots" not in payload


def test_worker_cleanup_requires_token(monkeypatch: Any) -> None:
    """验证清理接口需要内部令牌。"""
    _patch_shrink(monkeypatch)
    _patch_system_config(monkeypatch)
    client, _ = build_client()
    with client:
        response = client.post("/api/system/cleanup")
    assert response.status_code == 401


class FakeTradingRepository:
    """返回固定成交与持仓的假交易仓储。"""

    def __init__(self) -> None:
        self.since_ms: list[int] = []

    async def list_fills_since(self, since_ms: int) -> list[FillSnapshot]:
        """记录区间起点，返回一笔盈利与一笔亏损成交。"""
        self.since_ms.append(since_ms)
        return [
            FillSnapshot(
                exchange_trade_id="t1",
                exchange_order_id="o1",
                symbol="BTC-USDT",
                side=OrderSide.SELL,
                position_side=PositionSide.BOTH,
                price=Decimal("100"),
                volume=Decimal("1"),
                fee=Decimal("0.2"),
                realized_pnl=Decimal("10"),
                created_at_ms=1_000,
            ),
            FillSnapshot(
                exchange_trade_id="t2",
                exchange_order_id="o2",
                symbol="BTC-USDT",
                side=OrderSide.SELL,
                position_side=PositionSide.BOTH,
                price=Decimal("100"),
                volume=Decimal("1"),
                fee=Decimal("0.1"),
                realized_pnl=Decimal("-4"),
                created_at_ms=2_000,
            ),
        ]

    async def list_positions(self) -> list[PositionSnapshot]:
        """返回一笔持仓，用于汇总未实现盈亏。"""
        return [
            PositionSnapshot(
                symbol="BTC-USDT",
                position_side=PositionSide.LONG,
                margin_mode="cross",
                volume=Decimal("1"),
                available=Decimal("1"),
                entry_price=Decimal("100"),
                mark_price=Decimal("103"),
                unrealized_pnl=Decimal("3"),
                leverage=5,
            )
        ]


def test_pnl_analysis_endpoint_aggregates_fills() -> None:
    """盈亏分析接口只汇总区间成交，与当前持仓无关。"""
    client, runtime = build_client()
    repository = FakeTradingRepository()
    # 不提供 trading（持仓能力）：接口不应依赖持仓数据。
    runtime.account = lambda account=None: SimpleNamespace(  # type: ignore[attr-defined]
        trading_repository=repository,
    )

    with client:
        response = client.get("/api/analysis/pnl", headers=HEADERS, params={"days": 7})

    assert response.status_code == 200
    payload = response.json()
    assert payload["days"] == 7
    assert payload["summary"] == {
        "realized_pnl": "6",
        "fees": "0.3",
        "fill_count": 2,
        "win_count": 1,
        "loss_count": 1,
        "win_rate": 0.5,
    }
    assert "unrealized_pnl" not in payload["summary"]
    assert payload["symbols"] == [
        {
            "symbol": "BTC-USDT",
            "realized_pnl": "6",
            "fees": "0.3",
            "fill_count": 2,
            "win_count": 1,
            "loss_count": 1,
            "win_rate": 0.5,
        }
    ]
    # 两笔成交落在同一天，按日只产生一行。
    assert len(payload["daily"]) == 1
    assert payload["daily"][0]["fill_count"] == 2
    assert payload["daily"][0]["realized_pnl"] == "6"
    assert len(repository.since_ms) == 1


class EmptyFillRepository:
    """区间内无成交、但有持仓的假仓储。"""

    def __init__(self) -> None:
        self.since_ms: list[int] = []

    async def list_fills_since(self, since_ms: int) -> list[FillSnapshot]:
        """返回空成交。"""
        self.since_ms.append(since_ms)
        return []

    async def list_positions(self) -> list[PositionSnapshot]:
        """返回一笔 ETH 持仓；盈亏分析不应读取它。"""
        return [
            PositionSnapshot(
                symbol="ETH-USDT",
                position_side=PositionSide.LONG,
                margin_mode="cross",
                volume=Decimal("2"),
                available=Decimal("2"),
                entry_price=Decimal("2000"),
                mark_price=Decimal("2010"),
                unrealized_pnl=Decimal("20"),
                leverage=3,
            )
        ]


def test_pnl_analysis_ignores_positions() -> None:
    """没有成交时盈亏分析为空，不会因持仓而出现未实现数据。"""
    client, runtime = build_client()
    repository = EmptyFillRepository()
    runtime.account = lambda account=None: SimpleNamespace(  # type: ignore[attr-defined]
        trading_repository=repository,
    )

    with client:
        payload = client.get("/api/analysis/pnl", headers=HEADERS, params={"days": 7}).json()

    assert payload["summary"] == {
        "realized_pnl": "0",
        "fees": "0",
        "fill_count": 0,
        "win_count": 0,
        "loss_count": 0,
        "win_rate": 0.0,
    }
    assert payload["symbols"] == []


def test_worker_strategy_edit_uses_tool() -> None:
    """Worker 策略编辑接口按路径 ID 调用编辑工具。"""
    client, runtime = build_client()
    with client:
        response = client.put(
            "/api/strategies/str_1",
            headers=HEADERS,
            json={"name": "新名称"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["strategy_id"] == "str_1"
    assert payload["status"] == "draft"
    assert runtime.tools.calls[-1] == (
        "edit_strategy",
        {"name": "新名称", "strategy_id": "str_1"},
    )


def test_market_data_reuses_cache() -> None:
    """验证单合约行情与 K 线在 TTL 内只触发一次工具调用。"""
    client, runtime = build_client()
    with client:
        first = client.get(
            "/api/market/BTC-USDT",
            headers=HEADERS,
            params={"timeframe": "1h", "limit": 10},
        )
        second = client.get(
            "/api/market/BTC-USDT",
            headers=HEADERS,
            params={"timeframe": "1h", "limit": 10},
        )

    assert first.status_code == 200
    assert first.json() == {
        "ticker": {"last_price": "100"},
        "klines": [{"open_time_ms": 1}],
    }
    assert second.json() == first.json()
    assert sorted(name for name, _ in runtime.tools.calls) == ["get_kline", "get_market_data"]


class PnlRepository:
    """按区间返回成交汇总的假交易仓储。

    区间内的充入资金只体现在权益快照上，成交汇总里没有任何痕迹，
    因此两个盈亏都必须与资金划转无关。
    """

    def __init__(self) -> None:
        self.since_ms: list[int] = []

    async def realized_pnl_totals(self, since_ms: int = 0) -> tuple[Decimal, Decimal, int]:
        """记录区间起点，返回该区间的已实现盈亏、手续费与成交笔数。"""
        self.since_ms.append(since_ms)
        if since_ms == 0:
            return Decimal("-6.8"), Decimal("0.4"), 3
        if since_ms <= 5_000:
            return Decimal("3.2"), Decimal("0.2"), 1
        return Decimal("0"), Decimal("0"), 0


class FakeTradingAccount:
    """返回固定权益快照的假交易能力。"""

    def __init__(self, equity: Decimal) -> None:
        self._equity = equity

    async def account(self) -> Any:
        """返回一条权益快照。"""
        return SimpleNamespace(equity=self._equity, updated_at_ms=9_000)


def _bind_pnl_runtime(runtime: FakeRuntime, repository: PnlRepository, equity: Decimal) -> None:
    """把假仓储与假权益快照挂到运行时上。"""
    runtime.account = lambda account=None: SimpleNamespace(  # type: ignore[attr-defined]
        trading_repository=repository,
        trading=FakeTradingAccount(equity),
    )


async def test_account_pnl_uses_fills_not_equity_delta() -> None:
    """区间盈亏与累计盈亏都取成交汇总，充入本金不算盈利。"""
    _, runtime = build_client()
    repository = PnlRepository()
    # 权益从 1000 涨到 1500 是充入本金，不是赚了 500。
    _bind_pnl_runtime(runtime, repository, Decimal("1500"))

    payload = await get_account_pnl(runtime, None, 1_000)

    assert payload["range_pnl"] == "3"
    assert payload["total_pnl"] == "-7.2"
    # 权益快照仍返回，供账户卡片展示。
    assert payload["latest_equity"] == "1500"
    assert payload["updated_at_ms"] == 9_000
    # 区间起点透传给成交汇总，累计盈亏取全历史（0）。
    assert repository.since_ms == [1_000, 0]


async def test_account_pnl_empty_range_without_fills() -> None:
    """区间内没有成交时区间盈亏留空，不会把 0 当成盈亏。"""
    _, runtime = build_client()
    repository = PnlRepository()
    _bind_pnl_runtime(runtime, repository, Decimal("1500"))

    payload = await get_account_pnl(runtime, None, 10_000)

    assert payload["range_pnl"] is None
    assert payload["total_pnl"] == "-7.2"


async def test_account_pnl_hides_non_positive_equity() -> None:
    """异常权益读数（0）不作为有效权益返回，避免界面显示 0 资产。"""
    _, runtime = build_client()
    repository = PnlRepository()
    _bind_pnl_runtime(runtime, repository, Decimal("0"))

    payload = await get_account_pnl(runtime, None, 0)

    assert payload["latest_equity"] is None
    assert payload["range_pnl"] == "-7.2"
