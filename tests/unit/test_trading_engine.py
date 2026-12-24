"""交易引擎测试（临时 SQLite + 伪适配器）。"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest
from fakes import FakeTradingAdapter, unavailable

from astra_trade.backend.modules.trading.engine.engine import TradingEngine
from astra_trade.backend.modules.trading.repository.trading_repository import TradingRepository
from astra_trade.backend.modules.trading.service.account_service import AccountManager
from astra_trade.backend.modules.trading.service.order_service import OrderManager
from astra_trade.backend.modules.trading.service.position_service import PositionManager
from astra_trade.common.domain.errors import RiskRejectedError, TradingPausedError
from astra_trade.common.domain.trading import (
    AccountSnapshot,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionSnapshot,
)


def build_engine(
    repository: TradingRepository,
    adapter: FakeTradingAdapter,
    *,
    risk_gate: object | None = None,
) -> TradingEngine:
    """用仓储、伪适配器与管理器组装交易引擎。"""
    return TradingEngine(
        repository,
        OrderManager(repository, adapter, clock=lambda: 1000),
        PositionManager(repository, adapter),
        AccountManager(repository, adapter),
        risk_gate=risk_gate,  # type: ignore[arg-type]
    )


def open_request() -> OrderRequest:
    """构造一笔开多市价单请求。"""
    return OrderRequest(
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        volume=Decimal("1"),
        order_type=OrderType.MARKET,
        position_side=PositionSide.LONG,
        idempotency_key="open-1",
    )


def sample_position() -> PositionSnapshot:
    """构造一笔用于对账测试的多头持仓快照。"""
    return PositionSnapshot(
        symbol="BTC-USDT",
        position_side=PositionSide.LONG,
        margin_mode="cross",
        volume=Decimal("1"),
        available=Decimal("1"),
        entry_price=Decimal("100"),
        mark_price=Decimal("101"),
        unrealized_pnl=Decimal("1"),
        leverage=10,
        updated_at_ms=1000,
    )


async def test_open_position(repository: TradingRepository) -> None:
    """验证开仓成功后订单为 NEW 且引擎保持运行。"""
    adapter = FakeTradingAdapter()
    engine = build_engine(repository, adapter)

    order = await engine.open_position(open_request())

    assert order.status is OrderStatus.NEW
    assert order.side is OrderSide.BUY
    assert engine.paused is False


async def test_unknown_order_pauses_engine(repository: TradingRepository) -> None:
    """验证下单结果未知时引擎自动暂停并阻止后续下单。"""
    adapter = FakeTradingAdapter()
    adapter.place_error = unavailable("timeout")
    engine = build_engine(repository, adapter)

    order = await engine.open_position(open_request())

    assert order.status is OrderStatus.UNKNOWN
    assert engine.paused is True
    assert "订单状态不明确" in engine.pause_reason

    with pytest.raises(TradingPausedError):
        await engine.open_position(open_request())


async def test_close_position_uses_opposite_side(
    repository: TradingRepository,
) -> None:
    """验证平多会生成卖出且 reduce_only 的订单。"""
    adapter = FakeTradingAdapter()
    engine = build_engine(repository, adapter)

    order = await engine.close_position(
        symbol="BTC-USDT",
        position_side=PositionSide.LONG,
        volume="2",
        order_type=OrderType.MARKET,
    )

    assert order.side is OrderSide.SELL
    assert order.reduce_only is True
    request = adapter.placed[0][0]
    assert request.reduce_only is True
    assert request.side is OrderSide.SELL


async def test_close_position_requires_direction(
    repository: TradingRepository,
) -> None:
    """验证双向持仓无法直接平仓，必须指定方向。"""
    adapter = FakeTradingAdapter()
    engine = build_engine(repository, adapter)

    with pytest.raises(ValueError):
        await engine.close_position(
            symbol="BTC-USDT",
            position_side=PositionSide.BOTH,
            volume="1",
        )


async def test_risk_gate_rejection(repository: TradingRepository) -> None:
    """验证风控拒绝时不会向适配器提交订单。"""
    adapter = FakeTradingAdapter()

    class DenyAll:
        """始终拒绝订单的风险检查桩。"""

        async def check(
            self,
            request: OrderRequest,
            *,
            account: AccountSnapshot | None,
            positions: list[PositionSnapshot],
        ) -> None:
            """直接抛出 RiskRejectedError，模拟风控拒绝。"""
            raise RiskRejectedError("denied")

    engine = build_engine(repository, adapter, risk_gate=DenyAll())

    with pytest.raises(RiskRejectedError):
        await engine.open_position(open_request())
    assert adapter.placed == []


async def test_risk_gate_adjusted_request_is_submitted(
    repository: TradingRepository,
) -> None:
    """验证风控降额后的请求才会提交给适配器。"""

    class ReduceVolume:
        """把数量减半后放行的风控桩。"""

        async def check(
            self,
            request: OrderRequest,
            *,
            account: AccountSnapshot | None,
            positions: list[PositionSnapshot],
        ) -> OrderRequest:
            """返回降额后的下单请求。"""
            return replace(request, volume=request.volume / Decimal("2"))

    adapter = FakeTradingAdapter()
    engine = build_engine(repository, adapter, risk_gate=ReduceVolume())

    order = await engine.open_position(open_request())

    assert order.status is OrderStatus.NEW
    assert adapter.placed[0][0].volume == Decimal("0.5")


async def test_account_refresh_can_update_memory_without_persist(
    repository: TradingRepository,
) -> None:
    """周期刷新只更新内存快照，不写历史、不产生例行事件。"""
    adapter = FakeTradingAdapter()
    manager = AccountManager(repository, adapter)

    account = await manager.refresh(persist=False, record_event=False)

    assert await manager.latest() is account
    assert await repository.latest_account() is None
    events = await repository.list_events(limit=10)
    assert all(item["event_type"] != "account_updated" for item in events)


async def test_position_refresh_can_skip_event(repository: TradingRepository) -> None:
    """周期刷新持仓会覆盖本地快照，但不写例行事件。"""
    adapter = FakeTradingAdapter()
    adapter.positions = [sample_position()]
    manager = PositionManager(repository, adapter)

    positions = await manager.refresh(record_event=False)

    assert [item.symbol for item in positions] == ["BTC-USDT"]
    assert len(await repository.list_positions()) == 1
    events = await repository.list_events(limit=10)
    assert all(item["event_type"] != "position_updated" for item in events)


async def test_reconcile_restores_positions_and_account(
    repository: TradingRepository,
) -> None:
    """验证对账会用交易所数据恢复持仓与账户。"""
    adapter = FakeTradingAdapter()
    adapter.positions = [sample_position()]
    engine = build_engine(repository, adapter)

    report = await engine.reconcile()

    assert report.account_updated is True
    assert report.positions == 1
    assert report.unknown_orders == ()
    positions = await repository.list_positions()
    assert len(positions) == 1
    assert positions[0].entry_price == Decimal("100")
    account = await repository.latest_account()
    assert account is not None
    assert account.equity == Decimal("1000")


async def test_reconcile_unknown_order_pauses(
    repository: TradingRepository,
) -> None:
    """验证本地未完成订单在交易所缺失时标记未知并暂停。"""
    adapter = FakeTradingAdapter()
    engine = build_engine(repository, adapter)
    order = await engine.open_position(open_request())
    adapter.open_orders.clear()

    report = await engine.reconcile()

    assert report.unknown_orders == (order.local_order_id,)
    assert engine.paused is True
