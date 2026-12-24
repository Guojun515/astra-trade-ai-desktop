"""策略领域模型与参数校验。

策略模块只生成交易计划，所有下单必须经过统一 Trading Engine 与风控。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from astra_trade.common.domain.risk import TakeProfitMode
from astra_trade.common.utils.money import clean_decimal, to_decimal


class StrategyMode(StrEnum):
    """交易模式。"""

    DIRECT = "DIRECT"
    GRID = "GRID"


class StrategySource(StrEnum):
    """策略创建主体；创建后不可修改。"""

    MANUAL = "MANUAL"
    AGENT = "AGENT"


class StrategyStatus(StrEnum):
    """策略生命周期状态。"""

    DRAFT = "draft"
    STARTING = "starting"
    PENDING_ENTRY = "pending_entry"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    STOPPED = "stopped"
    EXPIRED = "expired"
    ERROR = "error"

    @property
    def can_open(self) -> bool:
        """当前状态是否允许产生新开仓。"""
        return self is StrategyStatus.RUNNING


class GridMode(StrEnum):
    """网格模式。"""

    NEUTRAL = "NEUTRAL"
    LONG = "LONG"
    SHORT = "SHORT"


class StrategyEventType(StrEnum):
    """策略执行事件。"""

    CREATED = "created"
    STARTED = "started"
    PAUSED = "paused"
    RESUMED = "resumed"
    STOPPED = "stopped"
    PLAN_GENERATED = "plan_generated"
    ORDER_PLACED = "order_placed"
    POSITION_OPENED = "position_opened"
    POSITION_CLOSED = "position_closed"
    FILLED = "filled"
    REPLENISHED = "replenished"
    ADJUSTED = "adjusted"
    MIGRATED = "migrated"
    STOP_LOSS_TRIGGERED = "stop_loss_triggered"
    ERROR = "error"


class StrategyValidationError(ValueError):
    """策略参数非法。"""


@dataclass(frozen=True, slots=True)
class DirectConfig:
    """DIRECT 策略参数。

    Attributes:
        direction: ``long``、``short``，或 ``ai``（启动时读取最近一条有效 AI 开仓决策）。
        amount: 投入保证金（USDT）。
        leverage: 杠杆倍数。
        contract_size: 每张合约对应的基础币数量。
        take_profit_mode: 止盈模式。
        take_profit_distance: 固定止盈距离（价格单位），可选。
        price_tick: 最小价格变动单位。
        min_volume: 最小下单张数。
    """

    direction: str = "long"
    amount: Decimal = Decimal("100")
    leverage: int = 3
    contract_size: Decimal = Decimal("1")
    take_profit_mode: TakeProfitMode = TakeProfitMode.NONE
    take_profit_distance: Decimal | None = None
    price_tick: Decimal = Decimal("0.01")
    min_volume: Decimal = Decimal("1")
    entry_type: str = "market"
    entry_price: Decimal | None = None
    stop_loss_price: Decimal | None = None
    target1_price: Decimal | None = None
    target2_price: Decimal | None = None
    expire_at_ms: int | None = None
    entry_drift_ceiling: Decimal | None = None
    signal_id: str | None = None
    pending_order_id: str | None = None

    def __post_init__(self) -> None:
        """校验参数。"""
        # SQLite 回读的 Decimal 可能带浮点尾差，先归一后再参与价格对齐。
        object.__setattr__(self, "amount", clean_decimal(self.amount))
        object.__setattr__(self, "contract_size", clean_decimal(self.contract_size))
        object.__setattr__(self, "price_tick", clean_decimal(self.price_tick))
        object.__setattr__(self, "min_volume", clean_decimal(self.min_volume))
        object.__setattr__(self, "entry_type", str(self.entry_type or "market").strip().lower())
        if self.take_profit_distance is not None:
            object.__setattr__(
                self, "take_profit_distance", clean_decimal(self.take_profit_distance)
            )
        for opt_field in (
            "entry_price",
            "stop_loss_price",
            "target1_price",
            "target2_price",
            "entry_drift_ceiling",
        ):
            val = getattr(self, opt_field)
            if val is not None:
                cleaned = clean_decimal(val)
                if cleaned <= 0:
                    raise StrategyValidationError(f"{opt_field} 必须大于 0")
                object.__setattr__(self, opt_field, cleaned)
        if self.entry_type not in {"market", "limit"}:
            raise StrategyValidationError("entry_type 必须是 market 或 limit")
        if self.entry_type == "limit" and self.entry_price is None:
            raise StrategyValidationError("限价开仓（limit）必须提供 entry_price")
        if self.direction not in {"long", "short", "ai"}:
            raise StrategyValidationError("交易方向必须是 long、short 或 ai")
        if self.amount <= 0:
            raise StrategyValidationError("DIRECT amount 必须大于 0")
        if not 1 <= self.leverage <= 125:
            raise StrategyValidationError("DIRECT leverage 必须在 1..125")
        if self.contract_size <= 0 or self.price_tick <= 0 or self.min_volume <= 0:
            raise StrategyValidationError("合约规格必须大于 0")
        if self.take_profit_distance is not None and self.take_profit_distance <= 0:
            raise StrategyValidationError("take_profit_distance 必须大于 0")
        if self.take_profit_mode is TakeProfitMode.MANUAL and self.take_profit_distance is None:
            raise StrategyValidationError("MANUAL 止盈必须提供 take_profit_distance")

    @property
    def position_side(self) -> str:
        """策略持仓方向。"""
        return self.direction


@dataclass(frozen=True, slots=True)
class GridConfig:
    """GRID 策略参数。

    Attributes:
        grid_mode: NEUTRAL / LONG / SHORT。
        lower_price: 网格下限。
        upper_price: 网格上限。
        grid_count: 网格数量（>= 2）。
        quantity_per_grid: 单格下单张数。
        contract_size: 每张合约对应的基础币数量。
        price_tick: 最小价格变动单位。
        take_profit_mode: 止盈模式。
        take_profit_distance: 固定止盈距离（价格单位），可选。
        stop_atr_multiplier: 整体止损使用的 ATR 倍数。
        max_position_amount: 策略预算上限（USDT）。
    """

    grid_mode: GridMode = GridMode.NEUTRAL
    lower_price: Decimal = Decimal("90")
    upper_price: Decimal = Decimal("110")
    grid_count: int = 5
    quantity_per_grid: Decimal = Decimal("1")
    contract_size: Decimal = Decimal("1")
    price_tick: Decimal = Decimal("0.01")
    take_profit_mode: TakeProfitMode = TakeProfitMode.NONE
    take_profit_distance: Decimal | None = None
    stop_atr_multiplier: Decimal = Decimal("2.0")
    max_position_amount: Decimal = Decimal("1000")

    def __post_init__(self) -> None:
        """校验参数。"""
        # SQLite 回读的 Decimal 可能带浮点尾差，先归一后再参与价格对齐。
        for name in (
            "lower_price",
            "upper_price",
            "quantity_per_grid",
            "contract_size",
            "price_tick",
            "stop_atr_multiplier",
            "max_position_amount",
        ):
            object.__setattr__(self, name, clean_decimal(getattr(self, name)))
        if self.take_profit_distance is not None:
            object.__setattr__(
                self, "take_profit_distance", clean_decimal(self.take_profit_distance)
            )
        if self.lower_price <= 0 or self.upper_price <= 0:
            raise StrategyValidationError("网格上下限必须大于 0")
        if self.lower_price >= self.upper_price:
            raise StrategyValidationError("网格下限必须小于上限")
        if self.grid_count < 2:
            raise StrategyValidationError("网格数量必须大于等于 2")
        if self.quantity_per_grid <= 0:
            raise StrategyValidationError("单格数量必须大于 0")
        if self.contract_size <= 0 or self.price_tick <= 0:
            raise StrategyValidationError("合约规格必须大于 0")
        if self.stop_atr_multiplier <= 0:
            raise StrategyValidationError("整体止损 ATR 倍数必须大于 0")
        if self.max_position_amount <= 0:
            raise StrategyValidationError("max_position_amount 必须大于 0")
        if self.take_profit_mode is TakeProfitMode.MANUAL and self.take_profit_distance is None:
            raise StrategyValidationError("MANUAL 止盈必须提供 take_profit_distance")

    @property
    def spacing(self) -> Decimal:
        """网格间距。"""
        return (self.upper_price - self.lower_price) / Decimal(self.grid_count - 1)


@dataclass(frozen=True, slots=True)
class StrategyDefinition:
    """策略完整定义。"""

    strategy_id: str
    name: str
    symbol: str
    mode: StrategyMode
    status: StrategyStatus = StrategyStatus.DRAFT
    exchange_id: int = 0
    account_id: int = 0
    source: StrategySource = StrategySource.MANUAL
    source_execution_id: str | None = None
    source_decision_id: str | None = None
    idempotency_key: str | None = None
    budget: Decimal = Decimal("1000")
    stop_loss_enabled: bool = True
    direct: DirectConfig | None = None
    grid: GridConfig | None = None
    created_at_ms: int = 0
    updated_at_ms: int = 0
    error: str = ""

    def __post_init__(self) -> None:
        """校验模式与配置一致。"""
        if not self.strategy_id:
            raise StrategyValidationError("strategy_id 不能为空")
        if not self.symbol:
            raise StrategyValidationError("symbol 不能为空")
        if self.mode is StrategyMode.DIRECT and self.direct is None:
            raise StrategyValidationError("DIRECT 策略缺少 direct 配置")
        if self.mode is StrategyMode.GRID and self.grid is None:
            raise StrategyValidationError("GRID 策略缺少 grid 配置")
        if self.budget <= 0:
            raise StrategyValidationError("策略预算必须大于 0")
        object.__setattr__(self, "budget", clean_decimal(self.budget))
        if self.source is StrategySource.AGENT and not (
            self.source_execution_id and self.source_decision_id
        ):
            raise StrategyValidationError("Agent 策略必须关联运行 ID 与决策 ID")
        if self.source is StrategySource.AGENT and self.take_profit_mode is TakeProfitMode.NONE:
            raise StrategyValidationError("Agent 策略必须启用止盈模式")

    @property
    def take_profit_mode(self) -> TakeProfitMode:
        """当前策略使用的止盈模式。"""
        config = self.direct if self.direct is not None else self.grid
        return config.take_profit_mode if config is not None else TakeProfitMode.NONE

    @property
    def agent_monitored(self) -> bool:
        """是否纳入 Agent 持续监控；人工不启用止盈的策略除外。"""
        return self.take_profit_mode is not TakeProfitMode.NONE

    @property
    def position_side(self) -> str:
        """策略默认持仓方向。"""
        if self.direct is not None:
            return self.direct.direction
        return "long" if self.grid and self.grid.grid_mode is GridMode.LONG else "short"


@dataclass(frozen=True, slots=True)
class TradePlan:
    """策略生成的交易计划。"""

    strategy_id: str
    symbol: str
    side: str
    position_side: str
    price: Decimal
    volume: Decimal
    leverage: int
    stop_loss_price: Decimal
    take_profit_price: Decimal | None = None
    notional: Decimal = Decimal("0")
    reduce_only: bool = False
    reason: str = ""
    metadata: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """校验计划基本字段。"""
        if self.side not in {"buy", "sell"}:
            raise StrategyValidationError("交易计划 side 必须是 buy 或 sell")
        if self.position_side not in {"long", "short"}:
            raise StrategyValidationError("交易计划 position_side 必须是 long 或 short")
        if self.price <= 0 or self.volume <= 0:
            raise StrategyValidationError("交易计划价格与数量必须大于 0")
        if self.stop_loss_price <= 0:
            raise StrategyValidationError("交易计划必须包含有效止损价")


def decimal_or_none(value: object) -> Decimal | None:
    """把可选值转为 Decimal。"""
    if value is None or value == "":
        return None
    return to_decimal(value)


__all__ = [
    "DirectConfig",
    "GridConfig",
    "GridMode",
    "StrategyDefinition",
    "StrategyEventType",
    "StrategyMode",
    "StrategySource",
    "StrategyStatus",
    "StrategyValidationError",
    "TradePlan",
    "decimal_or_none",
]
