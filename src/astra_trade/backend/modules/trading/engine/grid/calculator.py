"""网格参数计算。

网格风险按策略整体持仓计算，不能只关注单格订单。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_UP, Decimal

from astra_trade.common.domain.strategy import GridConfig, GridMode, StrategyValidationError
from astra_trade.common.utils.money import clean_decimal, money_text


@dataclass(frozen=True, slots=True)
class GridLevel:
    """一个网格价位。

    Attributes:
        index: 网格序号（从 0 开始）。
        price: 价格。
        side: 开仓方向（buy/sell）。
        position_side: 开仓后的持仓方向。
        volume: 单格数量。
        take_profit_price: 该格成交后的止盈价。
    """

    index: int
    price: Decimal
    side: str
    position_side: str
    volume: Decimal
    take_profit_price: Decimal


@dataclass(frozen=True, slots=True)
class GridPlan:
    """网格完整计划。"""

    grid_mode: GridMode
    lower_price: Decimal
    upper_price: Decimal
    grid_count: int
    spacing: Decimal
    reference_price: Decimal
    levels: tuple[GridLevel, ...]
    max_exposure: Decimal
    overall_stop_price: Decimal

    @property
    def stop_side(self) -> str:
        """与整体止损价位置一致的持仓/风控方向（``long`` 或 ``short``）。"""
        if self.grid_mode is GridMode.SHORT:
            return "short"
        if self.grid_mode is GridMode.LONG:
            return "long"
        return "short" if self.overall_stop_price > self.reference_price else "long"


def round_to_tick(value: Decimal, tick: Decimal, *, up: bool = False) -> Decimal:
    """按价格步长对齐；先清理 tick 的浮点尾差。

    工具体系在缺少网格上下限时也要按步长给出建议区间，因此对外公开。
    """
    step = clean_decimal(tick)
    if step <= 0:
        return value
    units = (value / step).to_integral_value(rounding=ROUND_UP if up else ROUND_DOWN)
    return (units * step).quantize(step)


def calculate_grid(
    config: GridConfig,
    *,
    reference_price: Decimal,
    atr: Decimal,
) -> GridPlan:
    """根据配置、参考价与 ATR 计算网格计划。

    Args:
        config: 网格参数。
        reference_price: 参考价（通常为当前价）。
        atr: 已完成 K 线 ATR，用于整体止损。

    Returns:
        包含价位、方向、单格数量、最大敞口与整体止损价的计划。

    Raises:
        StrategyValidationError: 参考价越界、ATR 非法或敞口超预算。
    """
    if reference_price <= 0:
        raise StrategyValidationError("网格参考价必须大于 0")
    if atr <= 0:
        raise StrategyValidationError("网格整体止损需要有效 ATR")
    spacing = config.spacing
    raw_levels = [
        config.lower_price + spacing * Decimal(index) for index in range(config.grid_count)
    ]
    levels: list[GridLevel] = []
    for index, raw_price in enumerate(raw_levels):
        price = round_to_tick(raw_price, config.price_tick, up=config.grid_mode is GridMode.SHORT)
        if config.grid_mode is GridMode.NEUTRAL:
            if price < reference_price:
                side, position_side = "buy", "long"
                take_profit = round_to_tick(price + spacing, config.price_tick, up=True)
            elif price > reference_price:
                side, position_side = "sell", "short"
                take_profit = round_to_tick(price - spacing, config.price_tick)
            else:
                continue
        elif config.grid_mode is GridMode.LONG:
            if price >= reference_price:
                continue
            side, position_side = "buy", "long"
            take_profit = round_to_tick(price + spacing, config.price_tick, up=True)
        else:
            if price <= reference_price:
                continue
            side, position_side = "sell", "short"
            take_profit = round_to_tick(price - spacing, config.price_tick)
        levels.append(
            GridLevel(
                index=index,
                price=price,
                side=side,
                position_side=position_side,
                volume=config.quantity_per_grid,
                take_profit_price=take_profit,
            )
        )

    if not levels:
        raise StrategyValidationError("参考价位于网格边界之外，当前不会挂单")

    max_exposure = sum(
        (
            level.price * level.volume * config.contract_size
            for level in levels
            if level.side == "buy"
        ),
        Decimal("0"),
    )
    # 中性网格的卖出格子同样可能形成空头敞口，按最大单侧估算。
    short_exposure = sum(
        (
            level.price * level.volume * config.contract_size
            for level in levels
            if level.side == "sell"
        ),
        Decimal("0"),
    )
    max_exposure = max(max_exposure, short_exposure)
    if max_exposure > config.max_position_amount:
        raise StrategyValidationError(
            f"网格最大敞口 {money_text(max_exposure)} 超过预算 "
            f"{money_text(config.max_position_amount)}"
        )

    stop_side = "long" if config.grid_mode is not GridMode.SHORT else "short"
    if config.grid_mode is GridMode.NEUTRAL:
        stop_side = (
            "long" if reference_price <= (config.lower_price + config.upper_price) / 2 else "short"
        )
    distance = atr * config.stop_atr_multiplier
    overall_stop = reference_price - distance if stop_side == "long" else reference_price + distance
    overall_stop = round_to_tick(
        max(overall_stop, Decimal("0.00000001")),
        config.price_tick,
        up=stop_side == "short",
    )
    return GridPlan(
        grid_mode=config.grid_mode,
        lower_price=config.lower_price,
        upper_price=config.upper_price,
        grid_count=config.grid_count,
        spacing=spacing,
        reference_price=reference_price,
        levels=tuple(levels),
        max_exposure=max_exposure,
        # 与其它价格一样去掉存储尾零，避免下游拿 str() 得到 90.00。
        overall_stop_price=clean_decimal(overall_stop),
    )


def exposure_for_levels(levels: Sequence[GridLevel], contract_size: Decimal) -> Decimal:
    """计算一组网格价位的名义敞口。"""
    return max(
        sum(
            (level.price * level.volume * contract_size for level in levels if level.side == side),
            Decimal("0"),
        )
        for side in ("buy", "sell")
    )


def margin_requirement(
    levels: Sequence[GridLevel],
    contract_size: Decimal,
    leverage: int,
    *,
    both_sides: bool = False,
) -> Decimal:
    """计算挂出网格所需占用的保证金。

    中性网格会同时在参考价上下挂出买单与卖单，两侧都占用保证金；只按
    最大单侧估算会把需求低估接近一半，导致预检放行后交易所拒单。

    Args:
        levels: 网格价位。
        contract_size: 合约面值。
        leverage: 杠杆倍数。
        both_sides: 是否按买卖两侧合计；中性网格应传 True。

    Returns:
        所需保证金（USDT）；杠杆非法时返回 0。
    """
    if leverage <= 0:
        return Decimal("0")
    buy = sum(
        (level.price * level.volume * contract_size for level in levels if level.side == "buy"),
        Decimal("0"),
    )
    sell = sum(
        (level.price * level.volume * contract_size for level in levels if level.side == "sell"),
        Decimal("0"),
    )
    notional = buy + sell if both_sides else max(buy, sell)
    return notional / Decimal(leverage)


__all__ = [
    "GridLevel",
    "GridPlan",
    "calculate_grid",
    "exposure_for_levels",
    "margin_requirement",
    "round_to_tick",
]
