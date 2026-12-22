"""阶段 D 单元测试：T1 半仓分批止盈 + 保本 + T2 持久化、因子 IC 评估与信号 HTTP API。"""

from __future__ import annotations

import importlib.util
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.infra.events import EventHub
from astra_trade.backend.modules.agent.api import build_auto_gateway_router
from astra_trade.backend.modules.agent.repository.agent_repository import AgentRepository
from astra_trade.backend.modules.agent.repository.signal_repository import SignalRepository
from astra_trade.backend.modules.trading.job.stop_loss_monitor import StopLossMonitor
from astra_trade.backend.modules.trading.repository.risk_repository import RiskRepository
from astra_trade.backend.modules.trading.service.risk_service import RiskManager
from astra_trade.common.config import Settings
from astra_trade.common.domain.risk import RiskConfig
from astra_trade.common.domain.trading import PositionSide, PositionSnapshot
from astra_trade.common.utils.token import TOKEN_HEADER


def _load_evaluate_factors() -> Any:
    spec = importlib.util.spec_from_file_location(
        "evaluate_factors", Path(__file__).resolve().parents[2] / "scripts" / "evaluate_factors.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def test_stop_loss_monitor_partial_t1_breakeven_and_t2_close(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """多张持仓到达 T1 平 50% 并推保本，重启恢复后 t1_triggered 不丢失，到达 T2 全平。"""
    risk_repo = RiskRepository(session_factory)
    risk_mgr = RiskManager(risk_repo)
    await risk_mgr.update_config(RiskConfig(enable_trading=True))

    prot = await risk_mgr.create_protection(
        strategy_id="str_t1",
        symbol="BTC-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("2"),
        stop_loss_price_value=Decimal("98"),
        take_profit_price_value=Decimal("106"),
        target2_price_value=Decimal("110"),
        min_volume=Decimal("1"),
    )
    await risk_mgr.confirm_protection(prot.protection_id)

    class _FakeEngine:
        def __init__(self, vol: Decimal) -> None:
            self.vol = vol
            self.closes: list[tuple[Decimal, str]] = []

        async def positions(self) -> list[PositionSnapshot]:
            if self.vol <= 0:
                return []
            return [
                PositionSnapshot(
                    symbol="BTC-USDT",
                    position_side=PositionSide.LONG,
                    margin_mode="cross",
                    direction="long",
                    volume=self.vol,
                    available=self.vol,
                    entry_price=Decimal("100"),
                    mark_price=Decimal("106"),
                    unrealized_pnl=Decimal("24"),
                    leverage=3,
                    liquidation_price=None,
                    updated_at_ms=0,
                )
            ]

        async def close_position(
            self,
            *,
            symbol: str,
            position_side: PositionSide,
            volume: Decimal,
            strategy_id: str | None = None,
            idempotency_key: str | None = None,
            reason: str = "",
        ) -> None:
            self.closes.append((volume, reason))
            self.vol -= volume

    class _FakePrices:
        def __init__(self, px: Decimal) -> None:
            self.px = px

        async def price(self, symbol: str) -> Decimal:
            return self.px

    engine = _FakeEngine(Decimal("4"))
    prices = _FakePrices(Decimal("106.5"))
    monitor = StopLossMonitor(engine, risk_mgr, prices)
    await monitor.restore()

    # 1) 到达 T1 (106)：平 2 张（50%），止损推至保本（>= 100.15），目标切为 T2 (110)。
    await monitor.check_once()
    assert engine.closes == [(Decimal("2"), "take_profit_t1")]
    assert engine.vol == Decimal("2")

    # 2) 模拟 Worker 重启后从数据库恢复：t1_triggered=True 与新止损/T2 完整保留。
    monitor_restarted = StopLossMonitor(engine, risk_mgr, prices)
    await monitor_restarted.restore()
    restored = monitor_restarted.protections[0]
    assert restored.t1_triggered is True
    assert restored.stop_loss_price >= Decimal("100.15")
    assert restored.take_profit_price == Decimal("110")

    # 3) 到达 T2 (110)：全平剩余 2 张。
    prices.px = Decimal("110.5")
    triggered = await monitor_restarted.check_once()
    assert triggered == [prot.protection_id]
    assert engine.closes[-1] == (Decimal("2"), "take_profit_t2")
    assert engine.vol == Decimal("0")


async def test_stop_loss_monitor_single_lot_t1_moves_to_breakeven_without_partial_close(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """总仓位仅 1 张不可拆时：到达 T1 不提交半张平仓，直接推保本博取 T2。"""
    risk_repo = RiskRepository(session_factory)
    risk_mgr = RiskManager(risk_repo)
    await risk_mgr.update_config(RiskConfig(enable_trading=True))
    prot = await risk_mgr.create_protection(
        strategy_id="str_1lot",
        symbol="ETH-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("2"),
        stop_loss_price_value=Decimal("98"),
        take_profit_price_value=Decimal("106"),
        target2_price_value=Decimal("110"),
        min_volume=Decimal("1"),
    )
    await risk_mgr.confirm_protection(prot.protection_id)

    class _OneLotEngine:
        def __init__(self) -> None:
            self.closes: list[Decimal] = []

        async def positions(self) -> list[PositionSnapshot]:
            return [
                PositionSnapshot(
                    symbol="ETH-USDT",
                    position_side=PositionSide.LONG,
                    margin_mode="cross",
                    direction="long",
                    volume=Decimal("1"),
                    available=Decimal("1"),
                    entry_price=Decimal("100"),
                    mark_price=Decimal("106"),
                    unrealized_pnl=Decimal("6"),
                    leverage=3,
                    liquidation_price=None,
                    updated_at_ms=0,
                )
            ]

        async def close_position(self, **kwargs: Any) -> None:
            self.closes.append(Decimal(str(kwargs["volume"])))

    class _Price:
        async def price(self, symbol: str) -> Decimal:
            return Decimal("106.2")

    eng = _OneLotEngine()
    mon = StopLossMonitor(eng, risk_mgr, _Price())
    await mon.check_once()
    assert eng.closes == []
    updated = (await risk_mgr.active_protections())[0]
    assert updated.t1_triggered is True
    assert updated.stop_loss_price > Decimal("100")
    assert updated.take_profit_price == Decimal("110")


def test_factor_ic_evaluation_detects_predictive_factor() -> None:
    """验证因子 IC / RankIC / 5 分位收益差能准确识别正相关因子。"""
    mod = _load_evaluate_factors()
    x = np.linspace(-2.0, 2.0, 150, dtype=np.float64)
    y = 0.02 * x + 0.002 * np.sin(np.arange(150))
    stats = mod.compute_factor_ic_stats(x, y)
    assert int(stats["sample_size"]) == 150
    assert float(stats["ic_mean"]) > 0.95
    assert float(stats["rank_ic_mean"]) > 0.95
    assert float(stats["top_bottom_spread"]) > 0.05


async def test_agent_http_signal_and_setup_config_endpoints(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证 Agent HTTP 信号查询、归因统计与 setup-config 读写接口。"""

    class _MinimalRuntime:
        def __init__(self) -> None:
            self.repository = AgentRepository(session_factory)
            self.signal_repository = SignalRepository(session_factory)
            self.enabled = True
            self.service = None

        def status(self) -> dict[str, Any]:
            return {"enabled": True}

    rt = _MinimalRuntime()
    await rt.signal_repository.create_signal(
        {
            "signal_id": "sig_api_1",
            "dedup_key": "BTC-USDT:trend_pullback:long:1",
            "symbol": "BTC-USDT",
            "setup_type": "trend_pullback",
            "direction": "long",
            "regime": "TREND_UP",
            "score": 78,
            "entry_low": "99",
            "entry_high": "101",
            "suggested_entry": "100",
            "stop_price": "98",
            "target1": "106",
            "rr_t1": "2.8",
            "status": "shadow_logged",
        }
    )

    ctx = GatewayContext(
        settings=Settings(),
        manager=None,
        token="secret-tok",
        agent_runtime=rt,
        hub=EventHub(),
    )
    app = FastAPI()
    app.include_router(build_auto_gateway_router(ctx, app))
    transport = httpx.ASGITransport(app=app)
    headers = {TOKEN_HEADER: "secret-tok"}
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_list = await client.get("/api/agent/signals", headers=headers)
        assert r_list.status_code == 200
        assert len(r_list.json()) == 1

        r_det = await client.get("/api/agent/signals/sig_api_1", headers=headers)
        assert r_det.status_code == 200
        assert r_det.json()["signal_id"] == "sig_api_1"
        assert r_det.json()["outcomes"] == []

        r_perf = await client.get("/api/agent/signals/performance?horizon=24h", headers=headers)
        assert r_perf.status_code == 200
        assert r_perf.json()["horizon"] == "24h"

        r_cfg = await client.get("/api/agent/setup-config", headers=headers)
        assert r_cfg.status_code == 200
        assert r_cfg.json()["mode"] == "shadow"

        r_upd = await client.put(
            "/api/agent/setup-config",
            headers=headers,
            json={"mode": "live", "scan_profile": "intraday", "trigger_timeframe": "15m"},
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["mode"] == "live"
        assert r_upd.json()["trigger_timeframe"] == "15m"
