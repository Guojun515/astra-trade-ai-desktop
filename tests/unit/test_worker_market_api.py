"""Worker 行情接口测试：批量行情、TTL 缓存与参数校验。"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from astra_trade.trading.domain import FillSnapshot, OrderSide, PositionSide, PositionSnapshot
from astra_trade.trading.worker.api import create_worker_app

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


class FakeTools:
    """记录工具调用的假工具注册表。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, name: str, arguments: dict[str, Any]) -> Any:
        """返回预设的工具结果。"""
        self.calls.append((name, arguments))
        if name == "get_market_data":
            return {"last_price": "100"}
        if name == "get_kline":
            return {"items": [{"open_time_ms": 1}]}
        if name == "edit_strategy":
            return {"strategy_id": arguments.get("strategy_id"), "status": "draft"}
        raise AssertionError(name)


class FakeRuntime:
    """只提供行情相关成员的假运行时。"""

    def __init__(self) -> None:
        self.market = FakeMarket()
        self.tools = FakeTools()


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
    import astra_trade.storage.db as db_module

    async def noop() -> None:
        return None

    monkeypatch.setattr(db_module, "shrink_memory", noop)


def build_client() -> tuple[TestClient, FakeRuntime]:
    """构造测试客户端与假运行时。"""
    runtime = FakeRuntime()
    app = create_worker_app(runtime, TOKEN, start_runtime=False)  # type: ignore[arg-type]
    return TestClient(app), runtime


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
    """验证 Worker 清理接口按 deep 清理快照并重置落库节流。"""
    _patch_shrink(monkeypatch)
    client, runtime = build_client()
    hub = FakeHub()
    store = FakeKlineStore()
    runtime.market_hub = hub  # type: ignore[attr-defined]
    runtime.kline_store = store  # type: ignore[attr-defined]

    with client:
        response = client.post("/api/system/cleanup", headers=HEADERS, json={"deep": True})

    assert response.status_code == 200
    payload = response.json()
    assert payload["deep"] is True
    assert payload["market_snapshots"] == 3
    assert payload["expired_cache"] == 0
    assert hub.deep == [True]
    assert store.resets == 1


def test_worker_cleanup_without_hub(monkeypatch: Any) -> None:
    """验证没有行情总线的运行时也能安全清理。"""
    _patch_shrink(monkeypatch)
    client, _ = build_client()

    with client:
        response = client.post("/api/system/cleanup", headers=HEADERS)

    assert response.status_code == 200
    payload = response.json()
    assert payload["deep"] is False
    # 没有总线时不返回行情快照统计，避免界面误以为清了数据。
    assert "market_snapshots" not in payload


def test_worker_cleanup_requires_token(monkeypatch: Any) -> None:
    """验证清理接口需要内部令牌。"""
    _patch_shrink(monkeypatch)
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
    assert response.json() == {"strategy_id": "str_1", "status": "draft"}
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
