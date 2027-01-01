"""交易领域模型与订单状态机。

这一层不依赖 SQLAlchemy、交易所 SDK 或具体适配器实现，
便于在订单管理器、引擎与测试之间共享。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from astra_trade.common.domain.errors import InvalidOrderTransition
from astra_trade.common.utils.time import utc_now_ms

# ---------------------------------------------------------------------------
# 枚举
# ---------------------------------------------------------------------------


class OrderSide(StrEnum):
    """订单方向。"""

    BUY = "buy"
    SELL = "sell"


class PositionSide(StrEnum):
    """持仓方向。单边模式使用 ``both``。"""

    LONG = "long"
    SHORT = "short"
    BOTH = "both"


class OrderType(StrEnum):
    """订单类型。"""

    MARKET = "market"
    LIMIT = "limit"
    POST_ONLY = "post_only"


class TimeInForce(StrEnum):
    """订单有效期策略。"""

    GTC = "gtc"
    IOC = "ioc"
    FOK = "fok"
    RPI = "rpi"


class OrderStatus(StrEnum):
    """订单状态。"""

    PENDING_NEW = "pending_new"
    NEW = "new"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCEL_PENDING = "cancel_pending"
    PARTIALLY_CANCELED = "partially_canceled"
    CANCELED = "canceled"
    REJECTED = "rejected"
    UNKNOWN = "unknown"

    @property
    def is_terminal(self) -> bool:
        """是否为终态（不再变化）。"""
        return self in {
            OrderStatus.FILLED,
            OrderStatus.PARTIALLY_CANCELED,
            OrderStatus.CANCELED,
            OrderStatus.REJECTED,
        }

    @property
    def is_open(self) -> bool:
        """是否仍可能在交易所存活。"""
        return self in {
            OrderStatus.PENDING_NEW,
            OrderStatus.NEW,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.CANCEL_PENDING,
            OrderStatus.UNKNOWN,
        }

    @property
    def has_exposure(self) -> bool:
        """是否可能已经产生成交。"""
        return self not in {OrderStatus.PENDING_NEW, OrderStatus.REJECTED}


class TradeEventType(StrEnum):
    """交易事件类型。"""

    ORDER_CREATED = "order_created"
    ORDER_SUBMITTED = "order_submitted"
    ORDER_ACCEPTED = "order_accepted"
    ORDER_PARTIALLY_FILLED = "order_partially_filled"
    ORDER_FILLED = "order_filled"
    ORDER_CANCELED = "order_canceled"
    ORDER_REJECTED = "order_rejected"
    ORDER_UNKNOWN = "order_unknown"
    POSITION_UPDATED = "position_updated"
    ACCOUNT_UPDATED = "account_updated"
    RECONCILED = "reconciled"
    TRADING_PAUSED = "trading_paused"
    TRADING_RESUMED = "trading_resumed"


# 订单状态流转表。UNKNOWN 可以由对账恢复到任意确定状态。
ALLOWED_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.PENDING_NEW: frozenset(
        {
            OrderStatus.PENDING_NEW,
            OrderStatus.NEW,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.CANCEL_PENDING,
            OrderStatus.CANCELED,
            OrderStatus.REJECTED,
            OrderStatus.UNKNOWN,
        }
    ),
    OrderStatus.NEW: frozenset(
        {
            OrderStatus.NEW,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.CANCEL_PENDING,
            OrderStatus.CANCELED,
            OrderStatus.REJECTED,
            OrderStatus.UNKNOWN,
        }
    ),
    OrderStatus.PARTIALLY_FILLED: frozenset(
        {
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.CANCEL_PENDING,
            OrderStatus.PARTIALLY_CANCELED,
            OrderStatus.CANCELED,
            OrderStatus.UNKNOWN,
        }
    ),
    OrderStatus.CANCEL_PENDING: frozenset(
        {
            OrderStatus.CANCEL_PENDING,
            OrderStatus.CANCELED,
            OrderStatus.PARTIALLY_CANCELED,
            OrderStatus.FILLED,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.UNKNOWN,
        }
    ),
    OrderStatus.UNKNOWN: frozenset(OrderStatus),
    OrderStatus.FILLED: frozenset(),
    OrderStatus.PARTIALLY_CANCELED: frozenset(),
    OrderStatus.CANCELED: frozenset(),
    OrderStatus.REJECTED: frozenset(),
}


def can_transition(current: OrderStatus, target: OrderStatus) -> bool:
    """判断订单状态是否允许流转。"""
    return target in ALLOWED_TRANSITIONS.get(current, frozenset())


def ensure_transition(current: OrderStatus, target: OrderStatus) -> None:
    """校验状态流转，非法时抛出异常。"""
    if not can_transition(current, target):
        raise InvalidOrderTransition(f"订单状态不能从 {current.value} 流转到 {target.value}")


# ---------------------------------------------------------------------------
# 订单请求与快照
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OrderRequest:
    """下单请求。

    Attributes:
        symbol: 交易对，例如 ``BTC-USDT``。
        side: 买入或卖出。
        volume: 数量（张或币，由适配器解释）。
        order_type: 订单类型。
        position_side: 持仓方向；单边模式使用 ``both``。
        price: 限价单价格；市价单必须为空。
        reduce_only: 是否只减仓。
        margin_mode: ``cross`` 或 ``isolated``。
        time_in_force: 有效期策略。
        idempotency_key: 幂等键；为空时由订单管理器生成。
        client_order_id: 交易所客户端订单 ID；为空时使用幂等键。
        strategy_id: 发起订单的策略标识。
        metadata: 附加信息，不参与交易语义。
        leverage: 请求使用的杠杆倍数；0 表示使用风控默认上限校验。
        notional: 订单名义金额（USDT）；为空时风控按价格 × 数量估算。
    """

    symbol: str
    side: OrderSide
    volume: Decimal
    order_type: OrderType = OrderType.LIMIT
    position_side: PositionSide = PositionSide.BOTH
    price: Decimal | None = None
    reduce_only: bool = False
    margin_mode: str = "cross"
    time_in_force: TimeInForce = TimeInForce.GTC
    idempotency_key: str | None = None
    client_order_id: str | None = None
    strategy_id: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    leverage: int = 0
    notional: Decimal | None = None
    # 交易所原生止损/止盈触发价；开仓时由风控计算后写入。
    stop_loss_price: Decimal | None = None
    take_profit_price: Decimal | None = None
    stop_loss_limit_price: Decimal | None = None
    take_profit_limit_price: Decimal | None = None

    def __post_init__(self) -> None:
        """校验基本下单参数。"""
        if not self.symbol:
            raise ValueError("symbol 不能为空")
        if self.volume <= 0:
            raise ValueError("volume 必须大于 0")
        if self.order_type == OrderType.MARKET:
            if self.price is not None:
                raise ValueError("市价单不能指定价格")
        elif self.price is None or self.price <= 0:
            raise ValueError("限价单必须指定大于 0 的价格")
        if self.margin_mode not in {"cross", "isolated"}:
            raise ValueError("margin_mode 必须是 cross 或 isolated")
        self._validate_protection_prices()

    def _validate_protection_prices(self) -> None:
        """校验止损、止盈相关价格必须为正数。

        Raises:
            ValueError: 任一保护价格不是正数。
        """
        for label, value in (
            ("stop_loss_price", self.stop_loss_price),
            ("take_profit_price", self.take_profit_price),
            ("stop_loss_limit_price", self.stop_loss_limit_price),
            ("take_profit_limit_price", self.take_profit_limit_price),
        ):
            if value is not None and value <= 0:
                raise ValueError(f"{label} 必须大于 0")
        if self.price is None:
            return
        if self.stop_loss_price is not None:
            invalid = (self.side is OrderSide.BUY and self.stop_loss_price >= self.price) or (
                self.side is OrderSide.SELL and self.stop_loss_price <= self.price
            )
            if invalid:
                raise ValueError("止损价方向与订单方向不符")
        if self.take_profit_price is not None:
            invalid = (self.side is OrderSide.BUY and self.take_profit_price <= self.price) or (
                self.side is OrderSide.SELL and self.take_profit_price >= self.price
            )
            if invalid:
                raise ValueError("止盈价方向与订单方向不符")

    def effective_idempotency_key(self) -> str:
        """返回幂等键；未显式提供时使用客户端订单 ID。"""
        key = self.idempotency_key or self.client_order_id
        if not key:
            raise ValueError("缺少幂等键")
        return key


@dataclass(frozen=True, slots=True)
class ExchangeOrder:
    """适配器返回的交易所订单快照。"""

    exchange_order_id: str
    status: OrderStatus
    volume: Decimal = Decimal("0")
    filled_volume: Decimal = Decimal("0")
    avg_price: Decimal = Decimal("0")
    price: Decimal | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)
    # 以下字段用于启动对账时把交易所订单恢复为本地订单。
    symbol: str = ""
    side: OrderSide = OrderSide.BUY
    position_side: PositionSide = PositionSide.BOTH
    order_type: OrderType = OrderType.LIMIT
    client_order_id: str = ""
    reduce_only: bool = False
    updated_at_ms: int = 0


@dataclass(frozen=True, slots=True)
class OrderSnapshot:
    """本地订单快照。"""

    local_order_id: str
    exchange_order_id: str
    idempotency_key: str
    client_order_id: str
    request_id: str
    symbol: str
    side: OrderSide
    position_side: PositionSide
    order_type: OrderType
    status: OrderStatus
    price: Decimal | None
    volume: Decimal
    filled_volume: Decimal
    avg_price: Decimal
    reduce_only: bool
    margin_mode: str
    time_in_force: TimeInForce
    strategy_id: str | None
    error_message: str | None
    created_at_ms: int
    updated_at_ms: int
    submitted_at_ms: int | None = None
    exchange_id: int = 0
    account_id: int = 0

    @property
    def remaining_volume(self) -> Decimal:
        """未成交数量。"""
        return max(self.volume - self.filled_volume, Decimal("0"))

    @property
    def is_uncertain(self) -> bool:
        """订单状态是否不明确，需要暂停交易并等待对账。"""
        if self.status is OrderStatus.UNKNOWN:
            return True
        # 本地已创建但从未拿到交易所订单 ID，可能是提交过程中崩溃。
        return self.status is OrderStatus.PENDING_NEW and not self.exchange_order_id


@dataclass(frozen=True, slots=True)
class FillSnapshot:
    """成交快照。"""

    exchange_trade_id: str
    exchange_order_id: str
    symbol: str
    side: OrderSide
    position_side: PositionSide
    price: Decimal
    volume: Decimal
    fee: Decimal = Decimal("0")
    fee_currency: str = ""
    realized_pnl: Decimal = Decimal("0")
    created_at_ms: int = field(default_factory=utc_now_ms)
    exchange_id: int = 0
    account_id: int = 0
    strategy_id: str | None = None


@dataclass(frozen=True, slots=True)
class PositionSnapshot:
    """持仓快照。

    Attributes:
        volume: 持仓张数（交易所下单口径）。
        notional: 持仓名义价值（USDT），对应交易所「持仓量(USDT)」。
        initial_margin: 占用保证金（USDT）。
        profit_rate: 收益率小数，例如 ``0.2843`` 表示 28.43%。
        margin_rate: 保证金率小数，例如 ``0.0093`` 表示 0.93%。
    """

    symbol: str
    position_side: PositionSide
    margin_mode: str
    volume: Decimal
    available: Decimal
    entry_price: Decimal
    mark_price: Decimal
    unrealized_pnl: Decimal
    leverage: int
    liquidation_price: Decimal | None = None
    direction: str = ""
    notional: Decimal = Decimal("0")
    initial_margin: Decimal = Decimal("0")
    profit_rate: Decimal | None = None
    margin_rate: Decimal | None = None
    exchange_id: int = 0
    account_id: int = 0
    updated_at_ms: int = field(default_factory=utc_now_ms)

    @property
    def is_open(self) -> bool:
        """是否仍有持仓。"""
        return self.volume > 0


@dataclass(frozen=True, slots=True)
class AccountSnapshot:
    """账户余额快照。"""

    currency: str
    equity: Decimal
    available: Decimal
    margin: Decimal
    unrealized_pnl: Decimal
    updated_at_ms: int = field(default_factory=utc_now_ms)
    exchange_id: int = 0
    account_id: int = 0


@dataclass(frozen=True, slots=True)
class CancelOutcome:
    """撤单结果。"""

    succeeded: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()
    messages: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """是否全部成功。"""
        return bool(self.succeeded) and not self.failed


@dataclass(frozen=True, slots=True)
class ExecutionPolicy:
    """下单执行策略（支持 Maker 优先降费与超时撤单/IOC 回退）。"""

    mode: Literal["market", "limit", "post_only"] = "limit"
    post_only_timeout_ms: int = 15_000
    on_timeout: Literal["cancel", "fallback_ioc"] = "cancel"

    def apply(self, request: OrderRequest) -> OrderRequest:
        """按执行策略改写订单请求并完整保留关键字段（``client_order_id``/``leverage``/``notional``）。"""
        if self.mode == "post_only":
            if request.order_type is not OrderType.LIMIT:
                return request
            meta = dict(request.metadata)
            meta["execution_policy"] = {
                "mode": self.mode,
                "post_only_timeout_ms": self.post_only_timeout_ms,
                "on_timeout": self.on_timeout,
            }
            return OrderRequest(
                symbol=request.symbol,
                side=request.side,
                volume=request.volume,
                order_type=OrderType.POST_ONLY,
                position_side=request.position_side,
                price=request.price,
                reduce_only=request.reduce_only,
                margin_mode=request.margin_mode,
                time_in_force=TimeInForce.GTC,
                idempotency_key=request.idempotency_key,
                client_order_id=request.client_order_id,
                strategy_id=request.strategy_id,
                metadata=meta,
                leverage=request.leverage,
                notional=request.notional,
                stop_loss_price=request.stop_loss_price,
                take_profit_price=request.take_profit_price,
                stop_loss_limit_price=request.stop_loss_limit_price,
                take_profit_limit_price=request.take_profit_limit_price,
            )
        if self.mode == "market" and request.order_type is not OrderType.MARKET:
            meta = dict(request.metadata)
            meta["execution_policy"] = {
                "mode": self.mode,
                "post_only_timeout_ms": self.post_only_timeout_ms,
                "on_timeout": self.on_timeout,
            }
            return OrderRequest(
                symbol=request.symbol,
                side=request.side,
                volume=request.volume,
                order_type=OrderType.MARKET,
                position_side=request.position_side,
                price=None,
                reduce_only=request.reduce_only,
                margin_mode=request.margin_mode,
                time_in_force=TimeInForce.IOC,
                idempotency_key=request.idempotency_key,
                client_order_id=request.client_order_id,
                strategy_id=request.strategy_id,
                metadata=meta,
                leverage=request.leverage,
                notional=request.notional,
                stop_loss_price=request.stop_loss_price,
                take_profit_price=request.take_profit_price,
                stop_loss_limit_price=request.stop_loss_limit_price,
                take_profit_limit_price=request.take_profit_limit_price,
            )
        return request


@dataclass(frozen=True, slots=True)
class ReconcileReport:
    """启动对账结果。"""

    orders: int
    positions: int
    account_updated: bool
    unknown_orders: tuple[str, ...] = ()


__all__ = [
    "ALLOWED_TRANSITIONS",
    "AccountSnapshot",
    "CancelOutcome",
    "ExchangeOrder",
    "ExecutionPolicy",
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
    "can_transition",
    "ensure_transition",
]
