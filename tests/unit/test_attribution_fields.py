"""归因字段单元测试：StopLossMonitor 标准 exit_cause、trade_fill.strategy_id 与覆盖率汇总。"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from astra_trade.backend.modules.trading.job.stop_loss_monitor import (
    StopLossMonitor,
    _classify_exit_cause,
)
from astra_trade.common.domain.atr import MAX_STOP_ATR_MULTIPLE
from astra_trade.common.domain.risk import ProtectionStatus, StopProtection
from astra_trade.common.domain.strategy import StrategyEventType, StrategyStatus
from astra_trade.common.domain.trading import (
    FillSnapshot,
    OrderSide,
    OrderStatus,
    PositionSide,
    PositionSnapshot,
)


def _make_protection(
    *,
    protection_id: str = "prot_1",
    strategy_id: str = "str_1",
    side: str = "long",
    entry: str = "100",
    sl: str = "95",
    tp: str | None = "110",
    t1_triggered: bool = False,
) -> StopProtection:
    return StopProtection(
        protection_id=protection_id,
        strategy_id=strategy_id,
        symbol="BTC-USDT",
        position_side=side,
        entry_price=Decimal(entry),
        atr_timeframe="1h",
        atr_period=14,
        atr_multiplier=Decimal("2"),
        atr=Decimal("2"),
        stop_loss_price=Decimal(sl),
        take_profit_price=Decimal(tp) if tp is not None else None,
        status=ProtectionStatus.ACTIVE,
        t1_triggered=t1_triggered,
    )


def test_classify_exit_cause_standard_values() -> None:
    """校验止损、移动止损（含保本）、止盈的标准化 exit_cause 映射。"""
    p_sl = _make_protection(side="long", entry="100", sl="95")
    assert _classify_exit_cause(p_sl, "stop_loss") == "stop_loss"
    assert _classify_exit_cause(p_sl, "stop_loss", trailing_tightened=True) == "trailing_stop"

    p_be_long = _make_protection(side="long", entry="100", sl="100.2")
    assert _classify_exit_cause(p_be_long, "stop_loss") == "trailing_stop"

    p_be_short = _make_protection(side="short", entry="100", sl="99.5")
    assert _classify_exit_cause(p_be_short, "stop_loss") == "trailing_stop"

    assert _classify_exit_cause(p_sl, "take_profit") == "take_profit"
    assert _classify_exit_cause(p_sl, "take_profit_t1") == "take_profit"
    assert _classify_exit_cause(p_sl, "take_profit_t2") == "take_profit"


@pytest.mark.asyncio
async def test_stop_loss_monitor_writes_exit_cause_and_fill_pnl() -> None:
    """StopLossMonitor 触发平仓时必须写入 POSITION_CLOSED、exit_cause 与真实成交盈亏。"""
    events: list[dict[str, Any]] = []
    status_updates: list[tuple[str, StrategyStatus]] = []
    marked: list[tuple[str, Any, str]] = []

    prot = _make_protection(strategy_id="str_ts", side="long", entry="100", sl="101", tp="120")

    class _FakeRisk:
        async def active_protections(self) -> list[StopProtection]:
            return [prot]

        async def mark_protection(self, pid: str, status: Any, *, reason: str = "") -> None:
            marked.append((pid, status, reason))

    class _FakeEngine:
        async def positions(self) -> list[PositionSnapshot]:
            return [
                PositionSnapshot(
                    symbol="BTC-USDT",
                    position_side=PositionSide.LONG,
                    margin_mode="cross",
                    volume=Decimal("2"),
                    available=Decimal("2"),
                    entry_price=Decimal("100"),
                    mark_price=Decimal("100.5"),
                    unrealized_pnl=Decimal("1"),
                    leverage=10,
                )
            ]

        async def close_position(self, **_: Any) -> Any:
            return SimpleNamespace(
                local_order_id="ord_close_1",
                status=OrderStatus.FILLED,
                avg_price=Decimal("100.8"),
                filled_volume=Decimal("2"),
                updated_at_ms=1798000000000,
            )

    class _FakePrices:
        async def price(self, _symbol: str) -> Decimal:
            return Decimal("100.5")

    class _FakeStrategyRepo:
        async def append_execution(
            self,
            strategy_id: str,
            event_type: StrategyEventType,
            *,
            status: str,
            message: str = "",
            payload: dict[str, Any] | None = None,
        ) -> None:
            events.append(
                {
                    "strategy_id": strategy_id,
                    "event_type": event_type,
                    "status": status,
                    "message": message,
                    "payload": payload or {},
                }
            )

        async def update_status(self, strategy_id: str, status: StrategyStatus) -> None:
            status_updates.append((strategy_id, status))

    async def _fill_lookup(local_order_id: str) -> list[FillSnapshot]:
        assert local_order_id == "ord_close_1"
        return [
            FillSnapshot(
                exchange_trade_id="t1",
                exchange_order_id="eo1",
                symbol="BTC-USDT",
                side=OrderSide.SELL,
                position_side=PositionSide.LONG,
                price=Decimal("100.8"),
                volume=Decimal("2"),
                fee=Decimal("0.1"),
                fee_currency="USDT",
                realized_pnl=Decimal("1.6"),
                strategy_id="str_ts",
            )
        ]

    monitor = StopLossMonitor(
        _FakeEngine(),
        _FakeRisk(),  # type: ignore[arg-type]
        _FakePrices(),
        strategy_repository=_FakeStrategyRepo(),  # type: ignore[arg-type]
        fill_lookup=_fill_lookup,
    )
    triggered = await monitor.check_once()
    assert triggered == ["prot_1"]
    assert len(events) == 1
    ev = events[0]
    assert ev["strategy_id"] == "str_ts"
    assert ev["event_type"] is StrategyEventType.POSITION_CLOSED
    pl = ev["payload"]
    assert pl["exit_cause"] == "trailing_stop"
    assert pl["exit_kind"] == "trailing_stop"
    assert pl["local_order_id"] == "ord_close_1"
    assert pl["realized_pnl"] == "1.6"
    assert pl["fee"] == "0.1"
    assert pl["realized_pnl_net"] == "1.5"
    assert pl["reference_price"] == "101"
    assert pl["slippage_abs"] == "0.2"
    assert pl["slippage_pct"] == "0.001980"
    assert pl["mfe_atr"] == "0.2500"
    assert pl["mae_atr"] == "0.0000"
    assert pl["mfe_r"] == "0.5000"
    assert pl["mae_r"] == "0.0000"
    assert pl["mfe_price"] == "100.5"
    assert pl["mae_price"] == "100"
    assert pl["mfe_at_ms"] is not None
    assert status_updates == [("str_ts", StrategyStatus.STOPPED)]


def test_attribution_exit_cause_and_fallback_excursion_fields() -> None:
    """各策略退出原因应归一化，无实时跟踪时可从保护单与退出价计算 MFE/MAE。"""
    from astra_trade.backend.modules.trading.common.attribution import (
        build_excursion_fields,
        classify_exit_cause,
    )

    assert Decimal("2.0") == MAX_STOP_ATR_MULTIPLE
    prot = _make_protection(entry="100", sl="95", side="long")
    assert classify_exit_cause("grid_overall_stop@90", protection=prot) == "stop_loss"
    assert classify_exit_cause("close:manual_ui", protection=prot) == "manual"
    assert classify_exit_cause("early_exit:risk", protection=prot) == "agent_early_stop"
    assert classify_exit_cause("stop:agent_stop_strategy", protection=prot) == "agent_stop"
    assert classify_exit_cause("manual_stop", protection=prot) == "manual"

    fields = build_excursion_fields(
        None,
        protection=prot,
        exit_price=Decimal("98"),
    )
    assert "mfe_r" in fields and "mae_r" in fields
    # 多单从 100 跌到 98：顺向波动 -2（-0.4R）、逆向波动 +2（0.4R），初始风险 5。
    assert fields["mfe_r"] == "-0.4000"
    assert fields["mae_r"] == "0.4000"
    empty = build_excursion_fields(None)
    assert empty["mfe_r"] is None and empty["mae_r"] is None


@pytest.mark.asyncio
async def test_stop_loss_close_persists_fills_before_position_closed(
    session_factory: Any,
) -> None:
    """市价止损平仓返回前必须先落库 trade_fill，position_closed 不得出现 null 费用/盈亏。"""
    from astra_trade.backend.modules.exchange.adapters.simulated.trading import (
        SimulatedTradingAdapter,
    )
    from astra_trade.backend.modules.market.common.in_memory import InMemoryMarketData
    from astra_trade.backend.modules.trading.engine.engine import TradingEngine
    from astra_trade.backend.modules.trading.repository.trading_repository import TradingRepository
    from astra_trade.backend.modules.trading.service.account_service import AccountManager
    from astra_trade.backend.modules.trading.service.order_service import OrderManager
    from astra_trade.backend.modules.trading.service.position_service import PositionManager
    from astra_trade.common.domain.trading import OrderRequest, OrderType
    from astra_trade.common.utils.money import clean_decimal

    market = InMemoryMarketData(prices={"BTC-USDT": Decimal("100")})
    adapter = SimulatedTradingAdapter(market, account_id=1, exchange_id=1)
    repo = TradingRepository(session_factory, exchange_id=1, account_id=1)
    engine = TradingEngine(
        repo,
        OrderManager(repo, adapter),
        PositionManager(repo, adapter),
        AccountManager(repo, adapter),
    )

    # 先开多单建立持仓。
    await engine.open_position(
        OrderRequest(
            symbol="BTC-USDT",
            side=OrderSide.BUY,
            volume=Decimal("2"),
            order_type=OrderType.MARKET,
            position_side=PositionSide.LONG,
            strategy_id="str_reg_1",
            idempotency_key="open_str_reg_1",
        )
    )

    # 行情跌破止损价，未经过 AccountRuntime._sync_fills 直接触发止损监控。
    market.prices["BTC-USDT"] = Decimal("94")
    prot = _make_protection(strategy_id="str_reg_1", side="long", entry="100", sl="95", tp="110")
    events: list[dict[str, Any]] = []

    class _FakeRisk:
        async def active_protections(self) -> list[StopProtection]:
            return [prot]

        async def mark_protection(self, pid: str, status: Any, *, reason: str = "") -> None:
            return None

    class _FakePrices:
        async def price(self, _symbol: str) -> Decimal:
            return Decimal("94")

    class _FakeStrategyRepo:
        async def append_execution(
            self,
            strategy_id: str,
            event_type: StrategyEventType,
            *,
            status: str,
            message: str = "",
            payload: dict[str, Any] | None = None,
        ) -> None:
            events.append({"event_type": event_type, "payload": payload or {}})

        async def update_status(self, strategy_id: str, status: StrategyStatus) -> None:
            return None

    monitor = StopLossMonitor(
        engine,
        _FakeRisk(),  # type: ignore[arg-type]
        _FakePrices(),
        strategy_repository=_FakeStrategyRepo(),  # type: ignore[arg-type]
        fill_lookup=repo.list_fills,
        strategy_fill_lookup=repo.list_fills_by_strategies,
    )
    triggered = await monitor.check_once()
    assert triggered == ["prot_1"]
    assert len(events) == 1
    pl = events[0]["payload"]
    assert events[0]["event_type"] is StrategyEventType.POSITION_CLOSED
    assert pl["fee"] is not None
    assert pl["realized_pnl"] is not None
    assert pl["realized_pnl_net"] is not None
    fills = await repo.list_fills(pl["local_order_id"])
    assert len(fills) == 1
    expected_fee = clean_decimal(fills[0].fee)
    expected_pnl = clean_decimal(fills[0].realized_pnl)
    assert pl["fee"] == str(expected_fee)
    assert pl["realized_pnl"] == str(expected_pnl)
    assert pl["realized_pnl_net"] == str(clean_decimal(expected_pnl - expected_fee))
    # 策略全生命周期口径：应包含开仓手续费。
    all_fills = (await repo.list_fills_by_strategies(["str_reg_1"]))["str_reg_1"]
    assert len(all_fills) == 2
    total_fee = clean_decimal(sum((f.fee for f in all_fills), Decimal("0")))
    total_pnl = clean_decimal(sum((f.realized_pnl for f in all_fills), Decimal("0")))
    assert total_fee > expected_fee
    assert pl["total_fee"] == str(total_fee)
    assert pl["net_pnl"] == str(clean_decimal(total_pnl - total_fee))
    assert pl["slippage_abs"] == "1"
    assert pl["slippage_pct"] == "0.010526"

    # 部分止盈（partial=True）不应写入策略级 total_fee / net_pnl。
    events.clear()
    await monitor._record_exit_event(
        prot,
        SimpleNamespace(
            local_order_id=pl["local_order_id"],
            status=OrderStatus.FILLED,
            avg_price=Decimal("94"),
            filled_volume=Decimal("1"),
            updated_at_ms=1798000000000,
        ),
        trigger_reason="take_profit_t1",
        trigger_price=Decimal("105"),
        partial=True,
    )
    assert len(events) == 1
    partial_pl = events[0]["payload"]
    assert partial_pl["fee"] == str(expected_fee)
    assert partial_pl["realized_pnl_net"] == str(clean_decimal(expected_pnl - expected_fee))
    assert partial_pl["total_fee"] is None
    assert partial_pl["net_pnl"] is None


@pytest.mark.asyncio
async def test_excursion_uses_initial_stop_and_restores_across_restart() -> None:
    """移动止损收紧与服务重启后，仍按初始止损计算 1R 并恢复历史 MFE/MAE 极值。"""
    from astra_trade.backend.modules.trading.common.attribution import ExcursionTracker
    from astra_trade.common.domain.risk import ProtectionSource

    tracker = ExcursionTracker()
    restored_prot = StopProtection(
        protection_id="prot_restart",
        strategy_id="str_restart",
        symbol="BTC-USDT",
        position_side="long",
        entry_price=Decimal("48101"),
        atr=Decimal("342.04"),
        atr_timeframe="1h",
        atr_period=14,
        atr_multiplier=Decimal("2"),
        stop_loss_price=Decimal("48218.84"),
        initial_stop_loss_price=Decimal("47740.12"),
        excursion={
            "mfe_price": "48731.9",
            "mfe_at_ms": 1798117434000,
            "mae_price": "48050",
            "mae_at_ms": 1798110000000,
        },
        status=ProtectionStatus.ACTIVE,
        source=ProtectionSource.LOCAL,
        note="tightened",
    )

    class _FakeRisk:
        async def active_protections(self) -> list[StopProtection]:
            return [restored_prot]

    class _FakePrices:
        async def price(self, symbol: str) -> Decimal:
            return Decimal("48473.8")

    monitor = StopLossMonitor(
        object(),
        _FakeRisk(),  # type: ignore[arg-type]
        _FakePrices(),
        excursion_tracker=tracker,
    )
    count = await monitor.restore()
    assert count == 1
    assert "prot_restart" in monitor._trailing_tightened
    rec = tracker.records["prot_restart"]
    assert rec["mfe_price"] == Decimal("48731.9")
    # 初始风险 R = 48101 - 47740.12 = 360.88，(48731.9 - 48101) / 360.88 ≈ 1.7482
    assert rec["mfe_r"].quantize(Decimal("0.0001")) == Decimal("1.7482")
