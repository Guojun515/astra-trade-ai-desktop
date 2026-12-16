"""基于已完成 K 线序列的轻量技术指标摘要（供 Agent 决策直接读取）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _ema(values: Sequence[float], period: int) -> float | None:
    if len(values) < period or period <= 0:
        return None
    k = 2.0 / (period + 1)
    ema_val = sum(values[:period]) / period
    for v in values[period:]:
        ema_val = v * k + ema_val * (1.0 - k)
    return ema_val


def _rsi(closes: Sequence[float], period: int = 14) -> float | None:
    if len(closes) <= period:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        if delta >= 0:
            gains += delta
        else:
            losses -= delta
    avg_gain = gains / period
    avg_loss = losses / period
    for i in range(period + 1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gain = delta if delta > 0 else 0.0
        loss = -delta if delta < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0.0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def _atr(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> float | None:
    if len(closes) <= period:
        return None
    trs: list[float] = []
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    if len(trs) < period:
        return None
    atr_val = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr_val = (atr_val * (period - 1) + tr) / period
    return atr_val


def summarize_klines(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """从 K 线列表计算 EMA、RSI、ATR 乖离率、区间位置百分比与量比。"""
    if not items:
        return {}
    ordered = sorted(items, key=lambda x: int(x.get("open_time_ms") or 0))
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    volumes: list[float] = []
    for row in ordered:
        h = _to_float(row.get("high"))
        lo = _to_float(row.get("low"))
        c = _to_float(row.get("close"))
        v = _to_float(row.get("volume"))
        if h is None or lo is None or c is None:
            continue
        highs.append(h)
        lows.append(lo)
        closes.append(c)
        volumes.append(v if v is not None else 0.0)

    if not closes:
        return {}

    latest_close = closes[-1]
    ema20 = _ema(closes, 20)
    ema50 = _ema(closes, 50)
    rsi14 = _rsi(closes, 14)
    atr14 = _atr(highs, lows, closes, 14)

    lookback = min(len(closes), 50)
    range_high = max(highs[-lookback:])
    range_low = min(lows[-lookback:])
    span = range_high - range_low
    range_pos_pct = ((latest_close - range_low) / span * 100.0) if span > 0 else 50.0

    summary: dict[str, Any] = {
        "bars": len(closes),
        "latest_close": round(latest_close, 8),
        "range_lookback": lookback,
        "range_high": round(range_high, 8),
        "range_low": round(range_low, 8),
        "range_position_pct": round(range_pos_pct, 1),
    }

    if ema20 is not None:
        summary["ema20"] = round(ema20, 8)
    if ema50 is not None:
        summary["ema50"] = round(ema50, 8)
    if ema20 is not None and ema50 is not None:
        if ema20 > ema50 and latest_close > ema20:
            summary["trend"] = "bullish"
        elif ema20 < ema50 and latest_close < ema20:
            summary["trend"] = "bearish"
        else:
            summary["trend"] = "mixed"
    elif ema20 is not None:
        summary["trend"] = "bullish" if latest_close > ema20 else "bearish"

    if atr14 is not None and atr14 > 0:
        summary["atr14"] = round(atr14, 8)
        if ema20 is not None:
            summary["ema20_deviation_atr"] = round((latest_close - ema20) / atr14, 2)

    if rsi14 is not None:
        summary["rsi14"] = round(rsi14, 1)

    vol_window = min(len(volumes), 20)
    avg_vol = sum(volumes[-vol_window:]) / vol_window if vol_window > 0 else 0.0
    if avg_vol > 0:
        summary["volume_ratio"] = round(volumes[-1] / avg_vol, 2)

    return summary


__all__ = ["summarize_klines"]
