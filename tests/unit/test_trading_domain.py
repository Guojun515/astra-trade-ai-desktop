"""交易领域模型与状态机测试。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from astra_trade.common.domain.errors import InvalidOrderTransition
from astra_trade.common.domain.trading import (
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
    TimeInForce,
    can_transition,
    ensure_transition,
)


def test_market_order_rejects_price() -> None:
    """验证市价单不允许指定价格。"""
    with pytest.raises(ValueError):
        OrderRequest(
            symbol="BTC-USDT",
            side=OrderSide.BUY,
            volume=Decimal("1"),
            order_type=OrderType.MARKET,
            price=Decimal("100"),
        )


def test_limit_order_requires_price() -> None:
    """验证限价单缺少价格时构造失败。"""
    with pytest.raises(ValueError):
        OrderRequest(
            symbol="BTC-USDT",
            side=OrderSide.BUY,
            volume=Decimal("1"),
            order_type=OrderType.LIMIT,
        )


def test_invalid_margin_mode_rejected() -> None:
    """验证不支持的保证金模式会被拒绝。"""
    with pytest.raises(ValueError):
        OrderRequest(
            symbol="BTC-USDT",
            side=OrderSide.BUY,
            volume=Decimal("1"),
            order_type=OrderType.MARKET,
            margin_mode="portfolio",
        )


def test_effective_idempotency_key() -> None:
    """验证未提供显式幂等键时回退到客户端订单 ID。"""
    request = OrderRequest(
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        volume=Decimal("1"),
        order_type=OrderType.MARKET,
        client_order_id="123",
    )
    assert request.effective_idempotency_key() == "123"


def test_missing_idempotency_key_rejected() -> None:
    """验证既无幂等键也无客户端订单 ID 时拒绝下单。"""
    request = OrderRequest(
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        volume=Decimal("1"),
        order_type=OrderType.MARKET,
    )
    with pytest.raises(ValueError):
        request.effective_idempotency_key()


def test_status_helpers() -> None:
    """验证订单状态的终态、开放态与风险暴露判断。"""
    assert OrderStatus.FILLED.is_terminal
    assert not OrderStatus.NEW.is_terminal
    assert OrderStatus.PARTIALLY_FILLED.is_open
    assert not OrderStatus.CANCELED.is_open
    assert OrderStatus.UNKNOWN.has_exposure


def test_status_transitions() -> None:
    """验证合法的订单状态流转与禁止的终态回退。"""
    assert can_transition(OrderStatus.PENDING_NEW, OrderStatus.NEW)
    assert can_transition(OrderStatus.NEW, OrderStatus.PARTIALLY_FILLED)
    assert can_transition(OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED)
    assert can_transition(OrderStatus.CANCEL_PENDING, OrderStatus.CANCELED)
    assert can_transition(OrderStatus.UNKNOWN, OrderStatus.NEW)
    assert not can_transition(OrderStatus.FILLED, OrderStatus.CANCELED)
    assert not can_transition(OrderStatus.CANCELED, OrderStatus.NEW)


def test_ensure_transition_raises() -> None:
    """验证非法状态流转会抛出 InvalidOrderTransition。"""
    with pytest.raises(InvalidOrderTransition):
        ensure_transition(OrderStatus.FILLED, OrderStatus.NEW)


def test_time_in_force_values() -> None:
    """验证有效期与持仓方向枚举的稳定字符串值。"""
    assert TimeInForce.GTC.value == "gtc"
    assert PositionSide.BOTH.value == "both"
