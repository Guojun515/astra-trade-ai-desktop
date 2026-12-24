"""DIRECT 策略交易计划生成。"""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_UP, Decimal

from astra_trade.common.domain.atr import (
    MAX_STOP_ATR_MULTIPLE,
    stop_loss_price,
    take_profit_price,
)
from astra_trade.common.domain.risk import TakeProfitMode
from astra_trade.common.domain.strategy import DirectConfig, StrategyValidationError, TradePlan
from astra_trade.common.utils.money import clean_decimal, money_text


def _round_price(value: Decimal, tick: Decimal, *, up: bool) -> Decimal:
    """按价格步长对齐；先清理 tick 的浮点尾差。"""
    step = clean_decimal(tick)
    if step <= 0:
        return value
    units = (value / step).to_integral_value(rounding=ROUND_UP if up else ROUND_DOWN)
    return (units * step).quantize(step)


def build_direct_plan(
    *,
    strategy_id: str,
    symbol: str,
    config: DirectConfig,
    entry_price: Decimal,
    atr: Decimal,
    atr_multiplier: Decimal,
    atr_timeframe: str = "1h",
    atr_period: int = 14,
    take_profit_atr_multiplier: Decimal | None = None,
) -> TradePlan:
    """根据 DIRECT 配置、当前价格与 ATR 生成交易计划。

    Args:
        strategy_id: 策略 ID。
        symbol: 交易对。
        config: DIRECT 参数。
        entry_price: 预计开仓价。
        atr: 已完成 K 线计算的 ATR。
        atr_multiplier: ATR 倍数。
        atr_timeframe: ATR 周期。
        atr_period: ATR 计算周期。
        take_profit_atr_multiplier: AGENT 模式下默认的兜底 ATR 止盈倍数；为空时不设兜底，且不裁剪显式目标价。

    Returns:
        包含数量、止损价与名义金额的交易计划。

    Raises:
        StrategyValidationError: 数量低于最小下单量或止损价非法。
    """
    if entry_price <= 0:
        raise StrategyValidationError("开仓价必须大于 0")
    if atr <= 0:
        raise StrategyValidationError("ATR 必须大于 0")

    position_side = config.direction
    planned_entry = (
        _round_price(config.entry_price, config.price_tick, up=position_side == "short")
        if config.entry_type == "limit" and config.entry_price is not None
        else entry_price
    )
    notional = config.amount * Decimal(config.leverage)
    raw_volume = notional / (planned_entry * config.contract_size)
    volume = raw_volume.to_integral_value(rounding=ROUND_DOWN)
    if volume < config.min_volume:
        raise StrategyValidationError(
            f"按金额计算的持仓量 {money_text(volume)} 低于最小下单量 "
            f"{money_text(config.min_volume)}"
        )
    actual_notional = volume * planned_entry * config.contract_size

    if config.stop_loss_price is not None:
        raw_stop = config.stop_loss_price
    else:
        try:
            raw_stop = stop_loss_price(
                entry_price=planned_entry,
                atr=atr,
                multiplier=atr_multiplier,
                position_side=position_side,
            )
        except ValueError as exc:
            raise StrategyValidationError(f"止损价计算失败: {exc}") from exc
    stop = _round_price(raw_stop, config.price_tick, up=position_side == "short")
    if position_side == "long" and stop >= planned_entry:
        raise StrategyValidationError("多单止损价必须低于开仓价")
    if position_side == "short" and stop <= planned_entry:
        raise StrategyValidationError("空单止损价必须高于开仓价")
    # 结构止损此前不受 atr_multiplier 约束，是唯一没有上限保护的止损入口；
    # 统一硬约束止损距离 ≤ 2.0×ATR（MAX_STOP_ATR_MULTIPLE），避免宽止损放大单笔计划亏损。
    if config.stop_loss_price is not None and atr > 0:
        stop_multiple = abs(planned_entry - stop) / atr
        if stop_multiple > MAX_STOP_ATR_MULTIPLE:
            raise StrategyValidationError(
                f"止损距离 {stop_multiple.quantize(Decimal('0.01'))}×ATR 超过上限 "
                f"{MAX_STOP_ATR_MULTIPLE}×ATR"
            )

    tp_distance: Decimal | None = None
    if config.take_profit_distance is not None:
        tp_distance = config.take_profit_distance
    elif (
        config.take_profit_mode is TakeProfitMode.AGENT
        and take_profit_atr_multiplier is not None
        and take_profit_atr_multiplier > 0
    ):
        tp_distance = atr * take_profit_atr_multiplier

    take_profit: Decimal | None = None
    if config.target1_price is not None:
        take_profit = _round_price(
            config.target1_price, config.price_tick, up=position_side == "long"
        )
    elif tp_distance is not None:
        take_profit = _round_price(
            take_profit_price(
                entry_price=planned_entry,
                distance=tp_distance,
                position_side=position_side,
            ),
            config.price_tick,
            up=position_side == "long",
        )

    return TradePlan(
        strategy_id=strategy_id,
        symbol=symbol,
        side="buy" if position_side == "long" else "sell",
        position_side=position_side,
        price=planned_entry,
        volume=volume,
        leverage=config.leverage,
        stop_loss_price=stop,
        take_profit_price=take_profit,
        notional=actual_notional,
        reason="direct_structure" if config.stop_loss_price is not None else "direct_atr",
        metadata={
            "atr": str(atr),
            "atr_timeframe": atr_timeframe,
            "atr_period": atr_period,
            "atr_multiplier": str(atr_multiplier),
            "contract_size": str(config.contract_size),
            "min_volume": str(config.min_volume),
            "entry_type": config.entry_type,
            **(
                {"target1_price": str(config.target1_price)}
                if config.target1_price is not None
                else {}
            ),
            **(
                {"target2_price": str(config.target2_price)}
                if config.target2_price is not None
                else {}
            ),
            **({"signal_id": config.signal_id} if config.signal_id else {}),
        },
    )


__all__ = ["build_direct_plan"]
