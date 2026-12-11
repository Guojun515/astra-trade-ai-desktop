"""策略保证金与风控名义金额上限之间的换算。

策略配置里的 ``amount`` 是保证金，风控的 ``max_order_amount`` 是名义金额；
``名义金额 = 保证金 × 杠杆``。两者口径不同，所有默认值、Agent 提示与
预检结果都必须经过本模块换算，避免出现「保证金看起来没超限、实际名义
金额已经超限」的拒单。
"""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal

from astra_trade.trading.risk.config import RiskConfig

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
    "amount_text",
    "margin_cap",
    "margins_by_leverage",
    "reduce_to_order_cap",
]
