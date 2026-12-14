"""交易域。

包含领域模型、订单/持仓/账户管理器、交易引擎与适配器协议。
"""

from astra_trade.libs.domain.trading import (
    AccountSnapshot,
    CancelOutcome,
    ExchangeOrder,
    FillSnapshot,
    OrderRequest,
    OrderSide,
    OrderSnapshot,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionSnapshot,
    ReconcileReport,
    TimeInForce,
    TradeEventType,
)

__all__ = [
    "AccountSnapshot",
    "CancelOutcome",
    "ExchangeOrder",
    "FillSnapshot",
    "OrderRequest",
    "OrderSide",
    "OrderSnapshot",
    "OrderStatus",
    "OrderType",
    "PositionSide",
    "PositionSnapshot",
    "ReconcileReport",
    "TimeInForce",
    "TradeEventType",
]
