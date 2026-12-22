"""ATR 指标计算（兼容门面，实现位于 common.domain.atr）。"""

from __future__ import annotations

from astra_trade.common.domain.atr import (
    AtrError,
    AtrResult,
    calculate_atr,
    calculate_atr_result,
    closed_klines,
    stop_distance,
    stop_loss_price,
    take_profit_price,
    true_ranges,
)

__all__ = [
    "AtrError",
    "AtrResult",
    "calculate_atr",
    "calculate_atr_result",
    "closed_klines",
    "stop_distance",
    "stop_loss_price",
    "take_profit_price",
    "true_ranges",
]
