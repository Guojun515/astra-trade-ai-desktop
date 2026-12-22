"""策略名义占用计算测试。"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from astra_trade.backend.modules.trading.service.query_service import _occupied_notional
from astra_trade.common.domain.strategy import StrategyMode, StrategyStatus
from astra_trade.common.domain.trading import PositionSide, PositionSnapshot


def _position(volume: str = "2", mark_price: str = "100", notional: str = "0") -> PositionSnapshot:
    """构造一笔 BTC 持仓。"""
    return PositionSnapshot(
        symbol="BTC-USDT",
        position_side=PositionSide.LONG,
        margin_mode="cross",
        volume=Decimal(volume),
        available=Decimal(volume),
        entry_price=Decimal("100"),
        mark_price=Decimal(mark_price),
        unrealized_pnl=Decimal("0"),
        leverage=3,
        notional=Decimal(notional),
    )


def _order(price: str | None = "101", remaining: str = "1") -> SimpleNamespace:
    """构造一笔挂单；市价单 price 为空。"""
    return SimpleNamespace(
        symbol="BTC-USDT",
        price=Decimal(price) if price is not None else None,
        avg_price=Decimal("99"),
        remaining_volume=Decimal(remaining),
    )


def _direct(status: StrategyStatus) -> SimpleNamespace:
    """构造 DIRECT 策略。"""
    return SimpleNamespace(
        strategy_id="str_direct",
        symbol="BTC-USDT",
        mode=StrategyMode.DIRECT,
        status=status,
        direct=SimpleNamespace(amount=Decimal("100"), leverage=3),
        grid=None,
    )


def _grid(status: StrategyStatus) -> SimpleNamespace:
    """构造 GRID 策略。"""
    return SimpleNamespace(
        strategy_id="str_grid",
        symbol="BTC-USDT",
        mode=StrategyMode.GRID,
        status=status,
        direct=None,
        grid=SimpleNamespace(max_position_amount=Decimal("1000")),
    )


def _snapshot(
    positions: list[PositionSnapshot] | None = None,
    orders: list[SimpleNamespace] | None = None,
    plans: dict[str, SimpleNamespace] | None = None,
) -> dict[str, object]:
    """构造占用快照。"""
    return {
        "positions": positions or [],
        "orders": orders or [],
        "plans": plans or {},
    }


def test_running_direct_uses_position_and_open_orders() -> None:
    """运行中 DIRECT 按持仓与挂单的实际名义额统计。"""
    occupied, source = _occupied_notional(
        _direct(StrategyStatus.RUNNING),
        _snapshot(positions=[_position()], orders=[_order()]),
    )

    assert occupied == Decimal("301")
    assert source == "position"


def test_idle_direct_uses_planned_notional() -> None:
    """未运行的 DIRECT 按保证金 × 杠杆统计计划占用。"""
    occupied, source = _occupied_notional(_direct(StrategyStatus.DRAFT), _snapshot())

    assert occupied == Decimal("300")
    assert source == "config"


def test_grid_prefers_loaded_plan_exposure() -> None:
    """网格有已加载计划时使用计划最大敞口。"""
    occupied, source = _occupied_notional(
        _grid(StrategyStatus.RUNNING),
        _snapshot(plans={"str_grid": SimpleNamespace(max_exposure=Decimal("500"))}),
    )

    assert occupied == Decimal("500")
    assert source == "plan"


def test_grid_without_plan_has_no_occupation() -> None:
    """网格未加载且无持仓时不虚报占用。"""
    occupied, source = _occupied_notional(_grid(StrategyStatus.DRAFT), _snapshot())

    assert occupied == Decimal("0")
    assert source == "none"
