"""ATR 与止损价测试。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from astra_trade.libs.exchange.models import Kline
from astra_trade.libs.market.indicators.atr import (
    AtrError,
    calculate_atr,
    calculate_atr_result,
    stop_loss_price,
    take_profit_price,
    true_ranges,
)


def candle(
    open_time: int,
    *,
    high: str,
    low: str,
    close: str,
    closed: bool = True,
) -> Kline:
    """构造一根 K 线。"""
    return Kline(
        open_time_ms=open_time,
        open=Decimal(open_time),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=Decimal("1"),
        closed=closed,
    )


def sample_klines() -> list[Kline]:
    """构造 5 根固定 K 线。"""
    return [
        candle(1, high="10", low="8", close="9"),
        candle(2, high="12", low="9", close="11"),
        candle(3, high="13", low="10", close="12"),
        candle(4, high="15", low="11", close="14"),
        candle(5, high="16", low="12", close="15"),
    ]


def test_true_ranges() -> None:
    """验证首根 K 线使用 high-low，后续使用最大真实波幅。"""
    ranges = true_ranges(sample_klines())
    assert ranges == [
        Decimal("2"),
        Decimal("3"),
        Decimal("3"),
        Decimal("4"),
        Decimal("4"),
    ]


def test_atr_uses_only_closed_candles() -> None:
    """验证未完成 K 线不参与 ATR。"""
    items = sample_klines()
    items.append(candle(6, high="100", low="0", close="50", closed=False))
    assert calculate_atr(items, 3) == Decimal("92") / Decimal("27")
    with pytest.raises(AtrError):
        calculate_atr(items[:2], 3)


def test_atr_result_metadata() -> None:
    """验证结果包含最后一根已完成 K 线时间。"""
    result = calculate_atr_result(sample_klines(), 3, timeframe="15m")
    assert result.last_closed_open_time_ms == 5
    assert result.timeframe == "15m"
    assert result.used_candles == 5


def test_atr_invalid_period() -> None:
    """验证非法周期明确报错。"""
    with pytest.raises(AtrError):
        calculate_atr(sample_klines(), 0)


def test_stop_loss_price_long_and_short() -> None:
    """验证多空止损价方向正确。"""
    assert stop_loss_price(
        entry_price=Decimal("100"), atr=Decimal("5"), multiplier=Decimal("2"), position_side="long"
    ) == Decimal("90")
    assert stop_loss_price(
        entry_price=Decimal("100"), atr=Decimal("5"), multiplier=Decimal("2"), position_side="short"
    ) == Decimal("110")


def test_stop_loss_rejects_invalid_side() -> None:
    """验证非法持仓方向。"""
    with pytest.raises(AtrError):
        stop_loss_price(
            entry_price=Decimal("100"),
            atr=Decimal("5"),
            multiplier=Decimal("2"),
            position_side="both",
        )


def test_take_profit_price() -> None:
    """验证止盈价计算。"""
    assert take_profit_price(
        entry_price=Decimal("100"), distance=Decimal("10"), position_side="long"
    ) == Decimal("110")
    assert take_profit_price(
        entry_price=Decimal("100"), distance=Decimal("10"), position_side="short"
    ) == Decimal("90")
