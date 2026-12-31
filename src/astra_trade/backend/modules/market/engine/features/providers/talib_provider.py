"""基于开源 TA-Lib 的标准技术指标与 K 线形态因子插件。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np
import talib
from numpy.typing import NDArray

from astra_trade.backend.modules.market.engine.features.bundle import (
    BarFrame,
    DataBundle,
    align_series_to_base,
    normalize_timeframe,
)
from astra_trade.backend.modules.market.engine.features.vector import FeatureSpec

# 周期自适应区间回看根数。
RANGE_LOOKBACK_BY_TF: dict[str, int] = {
    "1w": 52,
    "1d": 60,
    "4h": 90,
    "1h": 120,
    "30m": 96,
    "15m": 96,
    "5m": 120,
    "1m": 120,
}

_EPS = 1e-12


def _last_finite(arr: NDArray[np.float64]) -> float | None:
    """读取序列末位有限浮点值，NaN 或空数组返回 None。"""
    if arr.shape[0] == 0:
        return None
    val = float(arr[-1])
    return val if np.isfinite(val) else None


def _rolling_range(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    lookback: int,
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """逐根无泄露计算过去 ``lookback`` 根的高点、低点与区间位置百分比。"""
    n = close.shape[0]
    r_high = np.full(n, np.nan, dtype=np.float64)
    r_low = np.full(n, np.nan, dtype=np.float64)
    r_pct = np.full(n, np.nan, dtype=np.float64)
    for i in range(n):
        start = max(0, i - lookback + 1)
        hi = float(np.max(high[start : i + 1]))
        lo = float(np.min(low[start : i + 1]))
        r_high[i] = hi
        r_low[i] = lo
        span = hi - lo
        r_pct[i] = ((float(close[i]) - lo) / span * 100.0) if span > _EPS else 50.0
    return r_high, r_low, r_pct


def _volume_ratio_series(volume: NDArray[np.float64], window: int = 20) -> NDArray[np.float64]:
    """计算量比序列：当前根成交量 / 前 ``window`` 根已完成 K 线均量（不含自身）。"""
    n = volume.shape[0]
    out = np.full(n, np.nan, dtype=np.float64)
    for i in range(1, n):
        start = max(0, i - window)
        avg = float(np.mean(volume[start:i]))
        if avg > _EPS:
            out[i] = float(volume[i]) / avg
    return out


def _ema_slope_series(
    ema: NDArray[np.float64], atr: NDArray[np.float64], step: int = 5
) -> NDArray[np.float64]:
    """计算 ATR 归一化均线斜率：(EMA[i] - EMA[i-step]) / (step * ATR[i])。"""
    n = ema.shape[0]
    out = np.full(n, np.nan, dtype=np.float64)
    if n <= step:
        return out
    denom = step * atr[step:]
    diff = ema[step:] - ema[:-step]
    valid = np.isfinite(diff) & np.isfinite(denom) & (denom > _EPS)
    out[step:] = np.where(valid, diff / np.where(valid, denom, 1.0), np.nan)
    return out


def _rolling_vwap(
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    volume: NDArray[np.float64],
    window: int = 20,
) -> NDArray[np.float64]:
    """逐根无泄露计算滚动 ``window`` 根成交量加权均价（VWAP）。"""
    n = close.shape[0]
    out = np.full(n, np.nan, dtype=np.float64)
    tp = (high + low + close) / 3.0
    for i in range(n):
        start = max(0, i - window + 1)
        vol_sum = float(np.sum(volume[start : i + 1]))
        if vol_sum > _EPS:
            out[i] = float(np.sum(tp[start : i + 1] * volume[start : i + 1])) / vol_sum
    return out


def _rolling_percentile(arr: NDArray[np.float64], window: int = 60) -> NDArray[np.float64]:
    """逐根无泄露计算当前值在过去 ``window`` 根有限值中的历史分位 0..1。"""
    n = arr.shape[0]
    out = np.full(n, np.nan, dtype=np.float64)
    for i in range(n):
        val = arr[i]
        if not np.isfinite(val):
            continue
        start = max(0, i - window + 1)
        seg = arr[start : i + 1]
        finite = seg[np.isfinite(seg)]
        if finite.shape[0] >= 5:
            out[i] = float(np.count_nonzero(finite <= val)) / float(finite.shape[0])
    return out


def _compute_frame_series(frame: BarFrame) -> dict[str, NDArray[np.float64]]:
    """计算单个周期 BarFrame 的全部 TA-Lib 与派生数值序列。"""
    n = len(frame)
    if n == 0:
        return {}
    o = frame.open
    h = frame.high
    lo = frame.low
    c = frame.close
    v = frame.volume

    ema20 = np.asarray(talib.EMA(c, timeperiod=20), dtype=np.float64)
    ema50 = np.asarray(talib.EMA(c, timeperiod=50), dtype=np.float64)
    ema200 = np.asarray(talib.EMA(c, timeperiod=200), dtype=np.float64)
    atr14 = np.asarray(talib.ATR(h, lo, c, timeperiod=14), dtype=np.float64)
    rsi14 = np.asarray(talib.RSI(c, timeperiod=14), dtype=np.float64)
    adx14 = np.asarray(talib.ADX(h, lo, c, timeperiod=14), dtype=np.float64)
    plus_di14 = np.asarray(talib.PLUS_DI(h, lo, c, timeperiod=14), dtype=np.float64)
    minus_di14 = np.asarray(talib.MINUS_DI(h, lo, c, timeperiod=14), dtype=np.float64)
    _, _, macd_hist = talib.MACD(c, fastperiod=12, slowperiod=26, signalperiod=9)
    macd_hist = np.asarray(macd_hist, dtype=np.float64)

    atr_pct = np.where(
        np.isfinite(atr14) & (c > _EPS),
        atr14 / np.where(c > _EPS, c, 1.0) * 100.0,
        np.nan,
    )
    ema20_slope = _ema_slope_series(ema20, atr14, step=5)
    ema50_slope = _ema_slope_series(ema50, atr14, step=5)
    ema20_dev_atr = np.where(
        np.isfinite(ema20) & np.isfinite(atr14) & (atr14 > _EPS),
        (c - ema20) / np.where(atr14 > _EPS, atr14, 1.0),
        np.nan,
    )

    macd_hist_slope = np.full(n, np.nan, dtype=np.float64)
    if n > 1:
        diff = macd_hist[1:] - macd_hist[:-1]
        valid_m = np.isfinite(diff) & np.isfinite(atr14[1:]) & (atr14[1:] > _EPS)
        macd_hist_slope[1:] = np.where(valid_m, diff / np.where(valid_m, atr14[1:], 1.0), np.nan)

    lookback = RANGE_LOOKBACK_BY_TF.get(frame.timeframe, 90)
    range_high, range_low, range_pos_pct = _rolling_range(h, lo, c, lookback)
    volume_ratio = _volume_ratio_series(v, window=20)

    # 成本锚点 VWAP 与波动率挤压（BB-KC Squeeze）正交因子。
    vwap20 = _rolling_vwap(h, lo, c, v, window=20)
    vwap20_dev_atr = np.where(
        np.isfinite(vwap20) & np.isfinite(atr14) & (atr14 > _EPS),
        (c - vwap20) / np.where(atr14 > _EPS, atr14, 1.0),
        np.nan,
    )
    bb_upper, bb_mid, bb_lower = talib.BBANDS(c, timeperiod=20, nbdevup=2.0, nbdevdn=2.0)
    bb_upper = np.asarray(bb_upper, dtype=np.float64)
    bb_mid = np.asarray(bb_mid, dtype=np.float64)
    bb_lower = np.asarray(bb_lower, dtype=np.float64)
    bb_width_pct = np.where(
        np.isfinite(bb_upper) & np.isfinite(bb_lower) & np.isfinite(bb_mid) & (bb_mid > _EPS),
        (bb_upper - bb_lower) / np.where(bb_mid > _EPS, bb_mid, 1.0) * 100.0,
        np.nan,
    )
    kc_upper = ema20 + 1.5 * atr14
    kc_lower = ema20 - 1.5 * atr14
    squeeze_on = (
        np.isfinite(bb_upper)
        & np.isfinite(bb_lower)
        & np.isfinite(kc_upper)
        & np.isfinite(kc_lower)
        & (bb_upper < kc_upper)
        & (bb_lower > kc_lower)
    ).astype(np.float64)
    atr_pctl_60 = _rolling_percentile(atr_pct, window=60)

    span = np.maximum(h - lo, _EPS)
    close_location = (c - lo) / span
    body = np.abs(c - o)
    lower_wick = np.minimum(o, c) - lo
    upper_wick = h - np.maximum(o, c)

    # TA-Lib 标准形态叠加实体/影线质量过滤，剔除十字星与极小振幅噪音。
    cdl_engulf = np.asarray(talib.CDLENGULFING(o, h, lo, c), dtype=np.float64)
    cdl_hammer = np.asarray(talib.CDLHAMMER(o, h, lo, c), dtype=np.float64)
    cdl_shooting = np.asarray(talib.CDLSHOOTINGSTAR(o, h, lo, c), dtype=np.float64)

    has_atr = np.isfinite(atr14) & (atr14 > _EPS)
    min_body = np.where(has_atr, 0.4 * atr14, 0.0)
    min_range = np.where(has_atr, 0.6 * atr14, 0.0)

    bullish_engulfing = ((cdl_engulf > 0) & (c > o) & (body >= min_body)).astype(np.float64)
    bearish_engulfing = ((cdl_engulf < 0) & (c < o) & (body >= min_body)).astype(np.float64)
    pin_bar_bull = (
        ((cdl_hammer > 0) | ((lower_wick >= 0.6 * span) & (close_location >= 0.65)))
        & (span >= min_range)
    ).astype(np.float64)
    pin_bar_bear = (
        ((cdl_shooting < 0) | ((upper_wick >= 0.6 * span) & (close_location <= 0.35)))
        & (span >= min_range)
    ).astype(np.float64)

    return {
        "close": c,
        "ema20": ema20,
        "ema50": ema50,
        "ema200": ema200,
        "ema20_slope": ema20_slope,
        "ema50_slope": ema50_slope,
        "ema20_deviation_atr": ema20_dev_atr,
        "atr14": atr14,
        "atr_pct": atr_pct,
        "rsi14": rsi14,
        "adx14": adx14,
        "plus_di14": plus_di14,
        "minus_di14": minus_di14,
        "macd_hist": macd_hist,
        "macd_hist_slope": macd_hist_slope,
        "range_high": range_high,
        "range_low": range_low,
        "range_position_pct": range_pos_pct,
        "volume_ratio": volume_ratio,
        "vwap20": vwap20,
        "vwap20_dev_atr": vwap20_dev_atr,
        "bb_width_pct": bb_width_pct,
        "squeeze_on": squeeze_on,
        "atr_pctl_60": atr_pctl_60,
        "close_location": close_location,
        "bullish_engulfing": bullish_engulfing,
        "bearish_engulfing": bearish_engulfing,
        "pin_bar_bull": pin_bar_bull,
        "pin_bar_bear": pin_bar_bear,
    }


_BOOL_FIELDS = frozenset(
    {"bullish_engulfing", "bearish_engulfing", "pin_bar_bull", "pin_bar_bear", "squeeze_on"}
)
_DIGEST_FIELDS = frozenset(
    {
        "close",
        "ema20",
        "ema50",
        "ema50_slope",
        "ema20_deviation_atr",
        "vwap20_dev_atr",
        "bb_width_pct",
        "squeeze_on",
        "atr_pctl_60",
        "atr14",
        "rsi14",
        "adx14",
        "range_position_pct",
        "volume_ratio",
        "close_location",
    }
)


class TaLibFeatureProvider:
    """开源 TA-Lib 标准技术指标与 K 线形态因子插件。"""

    namespace: str = "talib"
    version: str = "1.1.0"

    def specs(self, timeframes: Sequence[str]) -> list[FeatureSpec]:
        """声明本插件在各周期输出的全部因子规格。"""
        items: list[tuple[str, str, int, str]] = [
            ("close", "float", 1, "已收盘末根收盘价"),
            ("ema20", "float", 20, "20 周期指数移动平均"),
            ("ema50", "float", 50, "50 周期指数移动平均"),
            ("ema200", "float", 200, "200 周期指数移动平均"),
            ("ema20_slope", "float", 25, "EMA20 5 根归一化斜率"),
            ("ema50_slope", "float", 55, "EMA50 5 根归一化斜率"),
            ("ema20_deviation_atr", "float", 20, "收盘价相对 EMA20 的 ATR 乖离"),
            ("atr14", "float", 15, "14 周期 Wilder ATR"),
            ("atr_pct", "float", 15, "ATR 占收盘价百分比"),
            ("rsi14", "float", 15, "14 周期 Wilder RSI"),
            ("adx14", "float", 28, "14 周期 ADX 趋势强度"),
            ("plus_di14", "float", 15, "14 周期 +DI"),
            ("minus_di14", "float", 15, "14 周期 -DI"),
            ("macd_hist", "float", 35, "MACD(12,26,9) 柱状图"),
            ("macd_hist_slope", "float", 36, "MACD 柱 1 根 ATR 归一化斜率"),
            ("range_high", "float", 1, "自适应窗口最高价"),
            ("range_low", "float", 1, "自适应窗口最低价"),
            ("range_position_pct", "float", 1, "当前收盘在区间中的百分比位置"),
            ("volume_ratio", "float", 2, "量比（当根 / 前 20 根均量）"),
            ("vwap20", "float", 1, "20 周期滚动成交量加权均价"),
            ("vwap20_dev_atr", "float", 15, "收盘价相对 VWAP20 的 ATR 偏离"),
            ("bb_width_pct", "float", 20, "布林带宽百分比"),
            ("squeeze_on", "bool", 20, "布林带收口于肯特纳通道内（波动率挤压）"),
            ("atr_pctl_60", "float", 20, "ATR 百分比 60 根滚动历史分位 0..1"),
            ("close_location", "float", 1, "收盘价在当根振幅中的位置 0..1"),
            ("bullish_engulfing", "bool", 2, "看涨吞没（含实体过滤）"),
            ("bearish_engulfing", "bool", 2, "看跌吞没（含实体过滤）"),
            ("pin_bar_bull", "bool", 1, "看涨长下影拒绝线"),
            ("pin_bar_bear", "bool", 1, "看跌长上影拒绝线"),
            ("trend", "str", 20, "EMA 多空排列趋势标签"),
        ]
        result: list[FeatureSpec] = []
        for raw_tf in timeframes:
            tf = normalize_timeframe(raw_tf)
            for name, dtype, min_bars, desc in items:
                result.append(
                    FeatureSpec(
                        key=f"{tf}.{self.namespace}.{name}",
                        dtype=dtype,  # type: ignore[arg-type]
                        min_bars=min_bars,
                        description=desc,
                        digest_default=name in _DIGEST_FIELDS,
                    )
                )
        return result

    def compute(self, bundle: DataBundle) -> dict[str, Any]:
        """计算截面最新已收盘 K 线的全部 TA-Lib 指标与形态。"""
        out: dict[str, Any] = {}
        for raw_tf, frame in bundle.bars.items():
            tf = normalize_timeframe(raw_tf)
            if frame.is_empty:
                continue
            series = _compute_frame_series(frame)
            for name, arr in series.items():
                val = _last_finite(arr)
                key = f"{tf}.{self.namespace}.{name}"
                if name in _BOOL_FIELDS:
                    out[key] = bool(val is not None and val > 0.5)
                else:
                    out[key] = val

            close_val = out.get(f"{tf}.{self.namespace}.close")
            ema20_val = out.get(f"{tf}.{self.namespace}.ema20")
            ema50_val = out.get(f"{tf}.{self.namespace}.ema50")
            if close_val is not None and ema20_val is not None and ema50_val is not None:
                if ema20_val > ema50_val and close_val > ema20_val:
                    trend = "bullish"
                elif ema20_val < ema50_val and close_val < ema20_val:
                    trend = "bearish"
                else:
                    trend = "mixed"
                out[f"{tf}.{self.namespace}.trend"] = trend
            elif close_val is not None and ema20_val is not None:
                out[f"{tf}.{self.namespace}.trend"] = (
                    "bullish" if close_val > ema20_val else "bearish"
                )
        return out

    def compute_series(
        self, bundle: DataBundle, base_timeframe: str = "1h"
    ) -> dict[str, NDArray[np.float64]]:
        """计算对齐到 ``base_timeframe`` 的向量化历史序列（零未来函数）。"""
        base = bundle.frame(base_timeframe)
        if base is None or base.is_empty:
            return {}
        out: dict[str, NDArray[np.float64]] = {}
        for raw_tf, frame in bundle.bars.items():
            tf = normalize_timeframe(raw_tf)
            if frame.is_empty:
                continue
            series = _compute_frame_series(frame)
            for name, arr in series.items():
                out[f"{tf}.{self.namespace}.{name}"] = align_series_to_base(frame, arr, base)
            c_arr = series["close"]
            e20 = series["ema20"]
            e50 = series["ema50"]
            trend_arr = np.full(len(frame), np.nan, dtype=np.float64)
            has_e20 = np.isfinite(c_arr) & np.isfinite(e20)
            has_both = has_e20 & np.isfinite(e50)
            trend_arr[has_e20] = np.where(c_arr[has_e20] > e20[has_e20], 1.0, -1.0)
            if np.any(has_both):
                bull = has_both & (e20 > e50) & (c_arr > e20)
                bear = has_both & (e20 < e50) & (c_arr < e20)
                mixed = has_both & (~bull) & (~bear)
                trend_arr[bull] = 1.0
                trend_arr[bear] = -1.0
                trend_arr[mixed] = 0.0
            out[f"{tf}.{self.namespace}.trend"] = align_series_to_base(frame, trend_arr, base)
        return out


__all__ = ["RANGE_LOOKBACK_BY_TF", "TaLibFeatureProvider"]
