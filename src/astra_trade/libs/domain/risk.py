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

from astra_trade.libs.common.money import to_decimal

if TYPE_CHECKING:
    from astra_trade.libs.domain.trading import OrderRequest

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
        max_order_amount: 单笔最大下单名义金额（USDT）。
        max_position_amount: 单策略/单交易对最大持仓名义金额。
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
    max_order_amount: Decimal = Decimal("1000")
    max_position_amount: Decimal = Decimal("5000")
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

    def __post_init__(self) -> None:
        """校验关键参数范围。

        Raises:
            RiskConfigError: 参数越界或类型非法。
        """
        if self.max_leverage <= 0 or self.max_leverage > 125:
            raise RiskConfigError("max_leverage 必须在 1..125 之间")
        if self.max_order_amount <= 0:
            raise RiskConfigError("max_order_amount 必须大于 0")
        if self.max_position_amount <= 0:
            raise RiskConfigError("max_position_amount 必须大于 0")
        if self.max_order_amount > self.max_position_amount:
            raise RiskConfigError("max_order_amount 不能大于 max_position_amount")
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
            "max_order_amount",
            "max_position_amount",
            "atr_multiplier",
            "take_profit",
            "reverse_min_confidence",
        ):
            if key in changes and changes[key] is not None:
                changes[key] = to_decimal(changes[key])
        if changes.get("reverse_cooldown_seconds") is not None:
            changes["reverse_cooldown_seconds"] = int(changes["reverse_cooldown_seconds"])
        return replace(self, **changes)

    def to_dict(self) -> dict[str, Any]:
        """转换为可 JSON 序列化的字典。"""
        payload = asdict(self)
        for key in (
            "max_order_amount",
            "max_position_amount",
            "atr_multiplier",
            "take_profit",
            "reverse_min_confidence",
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
            "max_order_amount",
            "max_position_amount",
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
        }
        data = {key: payload[key] for key in allowed if key in payload}
        for key in (
            "max_order_amount",
            "max_position_amount",
            "atr_multiplier",
            "take_profit",
            "reverse_min_confidence",
        ):
            if key in data and data[key] is not None:
                data[key] = to_decimal(data[key])
        if "take_profit_mode" in data:
            data["take_profit_mode"] = TakeProfitMode(str(data["take_profit_mode"]).upper())
        if "reverse_probe_enabled" in data:
            data["reverse_probe_enabled"] = _to_bool(data["reverse_probe_enabled"])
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
        adjusted_request: 单笔金额超限被自动降额后的下单请求；未降额时为空。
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
    available_margin: Decimal | None = None,
) -> Decimal:
    """计算指定杠杆下允许的最大保证金。

    上限同时受单笔名义金额、剩余持仓额度和账户可用保证金约束。

    Args:
        config: 当前账户风控配置。
        leverage: 用户或 Agent 选择的杠杆倍数。
        existing_notional: 同一交易对已有持仓的名义金额。
        available_margin: 账户可用保证金；为空时不做约束。

    Returns:
        最大可用保证金（USDT）；无可用额度时返回 0。
    """
    if leverage <= 0:
        return Decimal("0")
    remaining_position = config.max_position_amount - existing_notional
    notional_cap = min(config.max_order_amount, remaining_position)
    if available_margin is not None:
        notional_cap = min(notional_cap, available_margin * Decimal(leverage))
    return max(notional_cap, Decimal("0")) / Decimal(leverage)


def reduce_to_order_cap(
    *,
    volume: Decimal,
    notional: Decimal,
    cap: Decimal,
    min_volume: Decimal = Decimal("1"),
) -> tuple[Decimal, Decimal] | None:
    """把下单数量与名义金额压到单笔名义上限以内。

    超限时按 ``名义金额 / 数量`` 反推单张名义金额，再向下取整到整数张，
    保证降额后的名义金额不超过上限；数量按张取整，不做四舍五入。

    Args:
        volume: 原下单数量（张）。
        notional: 原名义金额（USDT）。
        cap: 单笔名义金额上限（USDT）。
        min_volume: 最小下单张数；默认 1。

    Returns:
        ``(数量, 名义金额)``；未超限时返回原值，降额后不足最小下单量时返回 None。
    """
    if volume <= 0 or notional <= 0 or cap <= 0:
        return None
    if notional <= cap:
        return volume, notional
    unit = notional / volume
    if unit <= 0:
        return None
    reduced = (cap / unit).to_integral_value(rounding=ROUND_DOWN)
    while reduced > 0 and unit * reduced > cap:
        reduced -= Decimal("1")
    if reduced <= 0 or reduced < min_volume:
        return None
    return reduced, unit * reduced


def margins_by_leverage(
    config: RiskConfig,
    *,
    existing_notional: Decimal = Decimal("0"),
    available_margin: Decimal | None = None,
) -> dict[str, str]:
    """列出常见杠杆档位下的最大保证金。

    Args:
        config: 当前账户风控配置。
        existing_notional: 同一交易对已有持仓的名义金额。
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
                available_margin=available_margin,
            )
        )
        for leverage in sorted(leverages)
    }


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
    "reduce_to_order_cap",
]
