"""ATR 指标计算（纯公式，无 I/O）。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol


class KlineLike(Protocol):
    """计算 ATR 所需的最小 K 线协议（只读属性以兼容 frozen dataclass）。"""

    @property
    def closed(self) -> bool:
        """K 线是否已收盘。"""
        ...

    @property
    def open_time_ms(self) -> int:
        """开盘时间（UTC 毫秒）。"""
        ...

    @property
    def high(self) -> Any:
        """最高价。"""
        ...

    @property
    def low(self) -> Any:
        """最低价。"""
        ...

    @property
    def close(self) -> Any:
        """收盘价。"""
        ...


# 策略结构止损距离硬上限（相对 ATR 倍数）：与默认风控止损倍数保持一致，防止宽结构止损放大单笔风险。
MAX_STOP_ATR_MULTIPLE: Decimal = Decimal("2.0")


class AtrError(ValueError):
    """ATR 无法计算（数据不足或参数非法）。"""


@dataclass(frozen=True, slots=True)
class AtrResult:
    """ATR 计算结果。

    Attributes:
        value: ATR 数值。
        period: 计算周期。
        timeframe: K 线周期。
        used_candles: 实际参与计算的已完成 K 线数量。
        last_closed_open_time_ms: 最后一根已完成 K 线的开盘时间。
    """

    value: Decimal
    period: int
    timeframe: str
    used_candles: int
    last_closed_open_time_ms: int


def closed_klines(klines: Sequence[KlineLike]) -> list[KlineLike]:
    """过滤并排序已完成 K 线。

    Args:
        klines: 原始 K 线序列，可能包含未完成 K 线。

    Returns:
        按开盘时间升序排列的已完成 K 线。
    """
    return sorted((item for item in klines if item.closed), key=lambda item: item.open_time_ms)


def true_ranges(klines: Sequence[KlineLike]) -> list[Decimal]:
    """计算真实波幅（True Range）。

    第一根 K 线没有前收盘价，直接使用 ``high - low``；后续为
    ``max(high-low, |high-prev_close|, |low-prev_close|)``。

    Args:
        klines: 已完成 K 线，按时间升序。

    Returns:
        与 K 线一一对应的真实波幅列表。
    """
    result: list[Decimal] = []
    previous_close: Decimal | None = None
    for candle in klines:
        high_low = candle.high - candle.low
        if previous_close is None:
            result.append(high_low)
        else:
            result.append(
                max(
                    high_low,
                    abs(candle.high - previous_close),
                    abs(candle.low - previous_close),
                )
            )
        previous_close = candle.close
    return result


def calculate_atr(
    klines: Sequence[KlineLike],
    period: int = 14,
    *,
    timeframe: str = "1h",
) -> Decimal:
    """使用 Wilder 平滑计算 ATR。

    只使用 ``closed=True`` 的 K 线。数据不足 ``period`` 根时抛出
    :class:`AtrError`，绝不使用未完成 K 线推断结果。

    Args:
        klines: K 线序列，可包含未完成 K 线。
        period: ATR 周期，必须为正整数。
        timeframe: K 线周期，仅用于结果元数据。

    Returns:
        ATR 数值（Decimal）。

    Raises:
        AtrError: 周期非法或已完成 K 线不足。
    """
    if period <= 0:
        raise AtrError("ATR 周期必须大于 0")
    closed = closed_klines(klines)
    if len(closed) < period:
        raise AtrError(f"ATR 数据不足：需要至少 {period} 根已完成 K 线，当前 {len(closed)} 根")
    ranges = true_ranges(closed)
    atr = sum(ranges[:period], Decimal("0")) / Decimal(period)
    for value in ranges[period:]:
        atr = (atr * Decimal(period - 1) + value) / Decimal(period)
    return atr


def calculate_atr_result(
    klines: Sequence[KlineLike],
    period: int = 14,
    *,
    timeframe: str = "1h",
) -> AtrResult:
    """计算 ATR 并返回带元数据的结果。

    Args:
        klines: K 线序列。
        period: ATR 周期。
        timeframe: K 线周期。

    Returns:
        包含数值、周期与最后一根已完成 K 线时间的 ATR 结果。
    """
    closed = closed_klines(klines)
    value = calculate_atr(closed, period, timeframe=timeframe)
    return AtrResult(
        value=value,
        period=period,
        timeframe=timeframe,
        used_candles=len(closed),
        last_closed_open_time_ms=closed[-1].open_time_ms,
    )


def stop_distance(atr: Decimal, multiplier: Decimal) -> Decimal:
    """计算止损距离 = ATR × 倍数。

    Args:
        atr: ATR 数值，必须大于 0。
        multiplier: ATR 倍数，必须大于 0。

    Returns:
        止损距离。

    Raises:
        AtrError: ATR 或倍数非正数。
    """
    if atr <= 0:
        raise AtrError("ATR 必须大于 0")
    if multiplier <= 0:
        raise AtrError("ATR 倍数必须大于 0")
    return atr * multiplier


def stop_loss_price(
    *,
    entry_price: Decimal,
    atr: Decimal,
    multiplier: Decimal,
    position_side: str,
) -> Decimal:
    """按 ATR 计算多单或空单止损价。

    多单：``entry - ATR × multiplier``；空单：``entry + ATR × multiplier``。

    Args:
        entry_price: 开仓均价，必须大于 0。
        atr: ATR 数值。
        multiplier: ATR 倍数。
        position_side: ``long`` 或 ``short``。

    Returns:
        止损价格。

    Raises:
        AtrError: 参数非法，或计算出的止损价不为正数。
    """
    if entry_price <= 0:
        raise AtrError("开仓均价必须大于 0")
    distance = stop_distance(atr, multiplier)
    side = position_side.lower()
    if side == "long":
        price = entry_price - distance
    elif side == "short":
        price = entry_price + distance
    else:
        raise AtrError("position_side 必须是 long 或 short")
    if price <= 0:
        raise AtrError("止损价必须大于 0")
    return price


def take_profit_price(
    *,
    entry_price: Decimal,
    distance: Decimal,
    position_side: str,
) -> Decimal:
    """按指定距离计算止盈价。

    Args:
        entry_price: 开仓均价。
        distance: 止盈距离，必须大于 0。
        position_side: ``long`` 或 ``short``。

    Returns:
        止盈价格。

    Raises:
        AtrError: 参数非法。
    """
    if entry_price <= 0 or distance <= 0:
        raise AtrError("开仓均价与止盈距离必须大于 0")
    side = position_side.lower()
    if side == "long":
        return entry_price + distance
    if side == "short":
        price = entry_price - distance
        if price <= 0:
            raise AtrError("止盈价必须大于 0")
        return price
    raise AtrError("position_side 必须是 long 或 short")


__all__ = [
    "MAX_STOP_ATR_MULTIPLE",
    "AtrError",
    "AtrResult",
    "KlineLike",
    "calculate_atr",
    "calculate_atr_result",
    "closed_klines",
    "stop_distance",
    "stop_loss_price",
    "take_profit_price",
    "true_ranges",
]
