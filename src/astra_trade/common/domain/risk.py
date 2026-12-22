"""风控配置与领域模型。

风控参数是系统级最高限制，策略配置和 Agent 决策都不得突破。
止损开关对运行中的策略是强制项：可以拒绝启动，但不能在运行中关闭。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from astra_trade.common.utils.money import to_decimal

if TYPE_CHECKING:
    from astra_trade.common.domain.trading import OrderRequest

SUPPORTED_ATR_TIMEFRAMES = ("15m", "1h", "4h")


class TakeProfitMode(StrEnum):
    """止盈模式。"""

    MANUAL = "MANUAL"
    AGENT = "AGENT"
    NONE = "NONE"


class ProtectionStatus(StrEnum):
    """止损保护状态。"""

    PENDING = "pending"
    ACTIVE = "active"
    FAILED = "failed"
    UNKNOWN = "unknown"
    TRIGGERED = "triggered"
    CLOSED = "closed"


class ProtectionSource(StrEnum):
    """止损保护来源。"""

    EXCHANGE = "exchange"
    LOCAL = "local"


class RiskRecordType(StrEnum):
    """风控记录类型。"""

    CHECK = "check"
    PROTECTION = "protection"
    STOP_TRIGGER = "stop_trigger"
    EARLY_STOP = "early_stop"
    CONFIG_CHANGE = "config_change"
    GLOBAL_STOP = "global_stop"


class RiskConfigError(ValueError):
    """风控配置非法。"""


@dataclass(frozen=True, slots=True)
class RiskConfig:
    """系统级风控配置。

    Attributes:
        max_leverage: 最大杠杆倍数。
        max_position_amount: 单策略/单币种最大名义仓位（USDT）。
        max_total_position_amount: 账户总名义额度仓位（USDT），所有币种持仓名义合计上限。
        stop_loss_enabled: 强制止损开关；运行策略必须为 True。
        atr_timeframe: ATR 周期，支持 15m / 1h / 4h。
        atr_period: ATR 计算周期。
        atr_multiplier: ATR 倍数。
        take_profit_mode: 止盈模式。
        take_profit: 固定止盈距离或价格由策略解释；仅 MANUAL 时有效。
        enable_trading: 是否允许交易。
        global_stop: 全局停止新开仓。
        reverse_probe_enabled: 是否允许 AI 在平仓后研判并反手开反向单。
        reverse_min_confidence: 反向研判允许执行的最低置信度（0..1）。
        reverse_cooldown_seconds: 同一交易对两次反向开仓的最小间隔秒数。
    """

    max_leverage: int = 10
    max_position_amount: Decimal = Decimal("1000")
    max_total_position_amount: Decimal = Decimal("5000")
    stop_loss_enabled: bool = True
    atr_timeframe: str = "1h"
    atr_period: int = 14
    atr_multiplier: Decimal = Decimal("2.0")
    take_profit_mode: TakeProfitMode = TakeProfitMode.AGENT
    take_profit: Decimal | None = None
    enable_trading: bool = False
    global_stop: bool = False
    reverse_probe_enabled: bool = False
    reverse_min_confidence: Decimal = Decimal("0.6")
    reverse_cooldown_seconds: int = 900
    trailing_stop_enabled: bool = True
    breakeven_trigger_atr: Decimal = Decimal("1.0")
    breakeven_fee_buffer: Decimal = Decimal("0.001")
    trailing_stop_atr: Decimal = Decimal("1.0")
    take_profit_atr_multiplier: Decimal | None = Decimal("4.0")
    risk_per_trade_pct: Decimal = Decimal("0.01")

    def __post_init__(self) -> None:
        """校验关键参数范围。

        Raises:
            RiskConfigError: 参数越界或类型非法。
        """
        if self.max_leverage <= 0 or self.max_leverage > 125:
            raise RiskConfigError("max_leverage 必须在 1..125 之间")
        if self.max_position_amount <= 0:
            raise RiskConfigError("max_position_amount 必须大于 0")
        if self.max_total_position_amount <= 0:
            raise RiskConfigError("max_total_position_amount 必须大于 0")
        if self.max_position_amount > self.max_total_position_amount:
            raise RiskConfigError("max_position_amount 不能大于 max_total_position_amount")
        if self.atr_timeframe not in SUPPORTED_ATR_TIMEFRAMES:
            raise RiskConfigError(f"atr_timeframe 必须是 {SUPPORTED_ATR_TIMEFRAMES}")
        if self.atr_period < 2 or self.atr_period > 200:
            raise RiskConfigError("atr_period 必须在 2..200 之间")
        if self.atr_multiplier <= 0:
            raise RiskConfigError("atr_multiplier 必须大于 0")
        if self.take_profit is not None and self.take_profit <= 0:
            raise RiskConfigError("take_profit 必须大于 0")
        if self.take_profit_mode is TakeProfitMode.NONE:
            raise RiskConfigError("风控管理必须启用止盈模式，NONE 仅允许人工策略使用")
        if self.take_profit_mode is TakeProfitMode.MANUAL and self.take_profit is None:
            raise RiskConfigError("MANUAL 止盈模式必须提供 take_profit")
        if self.reverse_min_confidence < 0 or self.reverse_min_confidence > 1:
            raise RiskConfigError("reverse_min_confidence 必须在 0..1 之间")
        if self.reverse_cooldown_seconds < 0:
            raise RiskConfigError("reverse_cooldown_seconds 不能为负数")
        if self.breakeven_trigger_atr <= 0:
            raise RiskConfigError("breakeven_trigger_atr 必须大于 0")
        if self.breakeven_fee_buffer < 0 or self.breakeven_fee_buffer >= Decimal("0.1"):
            raise RiskConfigError("breakeven_fee_buffer 必须在 0..0.1 之间")
        if self.trailing_stop_atr <= 0:
            raise RiskConfigError("trailing_stop_atr 必须大于 0")
        if self.take_profit_atr_multiplier is not None and self.take_profit_atr_multiplier <= 0:
            raise RiskConfigError("take_profit_atr_multiplier 必须大于 0")
        if self.risk_per_trade_pct <= 0 or self.risk_per_trade_pct > Decimal("0.1"):
            raise RiskConfigError("risk_per_trade_pct 必须在 0..0.1 之间")

    def with_changes(self, **changes: Any) -> RiskConfig:
        """返回修改后的新配置。

        Args:
            **changes: 需要覆盖的字段。

        Returns:
            新的不可变配置对象。

        Raises:
            RiskConfigError: 修改后配置非法。
        """
        if "take_profit_mode" in changes and not isinstance(
            changes["take_profit_mode"], TakeProfitMode
        ):
            changes["take_profit_mode"] = TakeProfitMode(str(changes["take_profit_mode"]).upper())
        for key in (
            "max_position_amount",
            "max_total_position_amount",
            "atr_multiplier",
            "take_profit",
            "reverse_min_confidence",
            "breakeven_trigger_atr",
            "breakeven_fee_buffer",
            "trailing_stop_atr",
            "take_profit_atr_multiplier",
            "risk_per_trade_pct",
        ):
            if key in changes and changes[key] is not None:
                changes[key] = to_decimal(changes[key])
        if changes.get("reverse_cooldown_seconds") is not None:
            changes["reverse_cooldown_seconds"] = int(changes["reverse_cooldown_seconds"])
        if "trailing_stop_enabled" in changes:
            changes["trailing_stop_enabled"] = _to_bool(changes["trailing_stop_enabled"])
        return replace(self, **changes)

    def to_dict(self) -> dict[str, Any]:
        """转换为可 JSON 序列化的字典。"""
        payload = asdict(self)
        for key in (
            "max_position_amount",
            "max_total_position_amount",
            "atr_multiplier",
            "take_profit",
            "reverse_min_confidence",
            "breakeven_trigger_atr",
            "breakeven_fee_buffer",
            "trailing_stop_atr",
            "take_profit_atr_multiplier",
            "risk_per_trade_pct",
        ):
            value = payload[key]
            payload[key] = str(value) if value is not None else None
        payload["take_profit_mode"] = self.take_profit_mode.value
        return payload

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> RiskConfig:
        """从字典构造配置，忽略未知字段。

        Args:
            payload: 配置字典。

        Returns:
            风控配置。
        """
        allowed = {
            "max_leverage",
            "max_position_amount",
            "max_total_position_amount",
            "stop_loss_enabled",
            "atr_timeframe",
            "atr_period",
            "atr_multiplier",
            "take_profit_mode",
            "take_profit",
            "enable_trading",
            "global_stop",
            "reverse_probe_enabled",
            "reverse_min_confidence",
            "reverse_cooldown_seconds",
            "trailing_stop_enabled",
            "breakeven_trigger_atr",
            "breakeven_fee_buffer",
            "trailing_stop_atr",
            "take_profit_atr_multiplier",
            "risk_per_trade_pct",
        }
        data = {key: payload[key] for key in allowed if key in payload}
        for key in (
            "max_position_amount",
            "max_total_position_amount",
            "atr_multiplier",
            "take_profit",
            "reverse_min_confidence",
            "breakeven_trigger_atr",
            "breakeven_fee_buffer",
            "trailing_stop_atr",
            "take_profit_atr_multiplier",
            "risk_per_trade_pct",
        ):
            if key in data and data[key] is not None:
                data[key] = to_decimal(data[key])
        if "take_profit_mode" in data:
            data["take_profit_mode"] = TakeProfitMode(str(data["take_profit_mode"]).upper())
        if "reverse_probe_enabled" in data:
            data["reverse_probe_enabled"] = _to_bool(data["reverse_probe_enabled"])
        if "trailing_stop_enabled" in data:
            data["trailing_stop_enabled"] = _to_bool(data["trailing_stop_enabled"])
        if data.get("reverse_cooldown_seconds") is not None:
            data["reverse_cooldown_seconds"] = int(data["reverse_cooldown_seconds"])
        return cls(**data)


def _to_bool(value: object) -> bool:
    """把外部开关值转换为布尔；字符串按常见真值解析。"""
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


@dataclass(frozen=True, slots=True)
class RiskDecision:
    """一次风控检查结果。

    Attributes:
        approved: 是否通过。
        reason: 拒绝原因；通过时为空。
        checks: 已执行的检查项及结果。
        adjusted_request: 保留字段（当前风控不再对单笔降额，通常为 None）。
    """

    approved: bool
    reason: str = ""
    checks: tuple[tuple[str, bool], ...] = ()
    adjusted_request: OrderRequest | None = None


@dataclass(frozen=True, slots=True)
class StopProtection:
    """一笔持仓的止损保护。

    Attributes:
        protection_id: 保护记录 ID。
        strategy_id: 所属策略。
        symbol: 交易对。
        position_side: 持仓方向。
        entry_price: 开仓均价。
        atr: 计算止损时使用的 ATR。
        atr_timeframe: ATR 周期。
        atr_period: ATR 周期数。
        atr_multiplier: ATR 倍数。
        stop_loss_price: 止损价。
        take_profit_price: 止盈价，可为空。
        status: 保护状态。
        source: 交易所原生或本地监控。
        note: 补充说明。
    """

    protection_id: str
    strategy_id: str
    symbol: str
    position_side: str
    entry_price: Decimal
    atr: Decimal
    atr_timeframe: str
    atr_period: int
    atr_multiplier: Decimal
    stop_loss_price: Decimal
    take_profit_price: Decimal | None = None
    target2_price: Decimal | None = None
    t1_triggered: bool = False
    partial_ratio: Decimal = Decimal("0.5")
    min_volume: Decimal = Decimal("1")
    status: ProtectionStatus = ProtectionStatus.PENDING
    source: ProtectionSource = ProtectionSource.LOCAL
    note: str = ""

    def should_trigger(self, mark_price: Decimal) -> bool:
        """判断当前价格是否触发止损。

        Args:
            mark_price: 最新标记价格或成交价。

        Returns:
            多单跌破止损价、空单突破止损价时返回 True。
        """
        if self.position_side == "long":
            return mark_price <= self.stop_loss_price
        if self.position_side == "short":
            return mark_price >= self.stop_loss_price
        return False

    def should_take_profit(self, mark_price: Decimal) -> bool:
        """判断当前价格是否触发固定止盈。

        Args:
            mark_price: 最新标记价格或成交价。

        Returns:
            设置了止盈价且价格达到目标时返回 True。
        """
        if self.take_profit_price is None:
            return False
        if self.position_side == "long":
            return mark_price >= self.take_profit_price
        if self.position_side == "short":
            return mark_price <= self.take_profit_price
        return False

    def trailing_stop_candidate(
        self,
        mark_price: Decimal,
        *,
        breakeven_trigger_atr: Decimal,
        breakeven_fee_buffer: Decimal,
        trailing_stop_atr: Decimal,
    ) -> Decimal | None:
        """计算保本与移动追踪止损候选价；仅在严格收紧现有止损时返回。

        网格整体止损记录不做保本/移动收紧，避免正常区间震荡被误平。
        """
        if self.atr <= 0 or self.entry_price <= 0:
            return None
        if "网格" in self.note or "grid" in self.note.lower():
            return None
        if self.position_side == "long":
            if mark_price < self.entry_price + self.atr * breakeven_trigger_atr:
                return None
            breakeven_stop = self.entry_price * (Decimal("1") + breakeven_fee_buffer)
            trailing_stop = mark_price - self.atr * trailing_stop_atr
            candidate = max(breakeven_stop, trailing_stop)
            return candidate if candidate > self.stop_loss_price else None
        if self.position_side == "short":
            if mark_price > self.entry_price - self.atr * breakeven_trigger_atr:
                return None
            breakeven_stop = self.entry_price * (Decimal("1") - breakeven_fee_buffer)
            trailing_stop = mark_price + self.atr * trailing_stop_atr
            candidate = min(breakeven_stop, trailing_stop)
            return candidate if candidate < self.stop_loss_price else None
        return None


# 常见杠杆档位；Agent 上下文只展示这些档位，避免把 1..125 全部写进提示词。
MARGIN_LEVERAGES: tuple[int, ...] = (1, 2, 3, 5, 10)
_MONEY_STEP = Decimal("0.00000001")


def amount_text(value: Decimal) -> str:
    """把金额格式化为 8 位小数文本。

    统一向下取整，保证展示与自动收敛后的额度不会因四舍五入再次越界。

    Args:
        value: 金额。

    Returns:
        最多 8 位小数的金额字符串。
    """
    return format(value.quantize(_MONEY_STEP, rounding=ROUND_DOWN), "f")


def margin_cap(
    config: RiskConfig,
    leverage: int,
    *,
    existing_notional: Decimal = Decimal("0"),
    existing_total_notional: Decimal = Decimal("0"),
    available_margin: Decimal | None = None,
) -> Decimal:
    """计算指定杠杆下允许的最大保证金。

    上限同时受单币种剩余仓位额度、账户总名义剩余额度和可用保证金约束。

    Args:
        config: 当前账户风控配置。
        leverage: 用户或 Agent 选择的杠杆倍数。
        existing_notional: 同一交易对已有持仓的名义金额。
        existing_total_notional: 账户下全部持仓的名义金额合计。
        available_margin: 账户可用保证金；为空时不做约束。

    Returns:
        最大可用保证金（USDT）；无可用额度时返回 0。
    """
    if leverage <= 0:
        return Decimal("0")
    remaining_position = config.max_position_amount - existing_notional
    remaining_total = config.max_total_position_amount - existing_total_notional
    notional_cap = min(remaining_position, remaining_total)
    if available_margin is not None:
        notional_cap = min(notional_cap, available_margin * Decimal(leverage))
    return max(notional_cap, Decimal("0")) / Decimal(leverage)


def margins_by_leverage(
    config: RiskConfig,
    *,
    existing_notional: Decimal = Decimal("0"),
    existing_total_notional: Decimal = Decimal("0"),
    available_margin: Decimal | None = None,
) -> dict[str, str]:
    """列出常见杠杆档位下的最大保证金。

    Args:
        config: 当前账户风控配置。
        existing_notional: 同一交易对已有持仓的名义金额。
        existing_total_notional: 账户下全部持仓的名义金额合计。
        available_margin: 账户可用保证金；为空时不做约束。

    Returns:
        以杠杆倍数为键的金额表，供 Agent 上下文直接阅读。
    """
    leverages = [item for item in MARGIN_LEVERAGES if item <= config.max_leverage]
    if config.max_leverage not in leverages:
        leverages.append(config.max_leverage)
    return {
        str(leverage): amount_text(
            margin_cap(
                config,
                leverage,
                existing_notional=existing_notional,
                existing_total_notional=existing_total_notional,
                available_margin=available_margin,
            )
        )
        for leverage in sorted(leverages)
    }


def total_occupied_notional(
    position_by_symbol: Mapping[str, Decimal],
    strategy_by_symbol: Mapping[str, Decimal],
) -> Decimal:
    """按交易对合并持仓与在运行策略的名义占用，避免同币种重复计数。

    同一币种取 ``max(持仓名义, 在运行策略名义)``：
    - 策略刚启动尚未成交时，按策略计划/预算占用总额度；
    - 策略成交后持仓与策略额度重合，不会翻倍占用；
    - 无策略归属的孤立持仓仍计入账户总占用。
    """
    all_symbols = set(position_by_symbol) | set(strategy_by_symbol)
    return sum(
        (
            max(
                position_by_symbol.get(sym, Decimal("0")),
                strategy_by_symbol.get(sym, Decimal("0")),
            )
            for sym in all_symbols
        ),
        Decimal("0"),
    )


__all__ = [
    "MARGIN_LEVERAGES",
    "SUPPORTED_ATR_TIMEFRAMES",
    "ProtectionSource",
    "ProtectionStatus",
    "RiskConfig",
    "RiskConfigError",
    "RiskDecision",
    "RiskRecordType",
    "StopProtection",
    "TakeProfitMode",
    "amount_text",
    "margin_cap",
    "margins_by_leverage",
    "total_occupied_notional",
]
