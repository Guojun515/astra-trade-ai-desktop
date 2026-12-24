"""市场状态分类器（MarketRegime）。

按 ``ScanProfile`` 的大势周期（``trend_tf``）与主结构周期（``structure_tf``）特征，
无歧义地将当前市场归类为 ``TREND_UP`` / ``TREND_DOWN`` / ``RANGE`` / ``TRANSITION``。
"""

from __future__ import annotations

from enum import StrEnum

from astra_trade.backend.modules.market.engine.features.bundle import normalize_timeframe
from astra_trade.backend.modules.market.engine.features.profile import (
    DEFAULT_SCAN_PROFILE,
    ScanProfile,
    ScanProfileName,
)
from astra_trade.backend.modules.market.engine.features.vector import FeatureVector


class MarketRegime(StrEnum):
    """市场运行状态。"""

    TREND_UP = "TREND_UP"
    TREND_DOWN = "TREND_DOWN"
    RANGE = "RANGE"
    TRANSITION = "TRANSITION"


def classify_regime(
    features: FeatureVector,
    *,
    profile: ScanProfile = DEFAULT_SCAN_PROFILE,
) -> MarketRegime:
    """基于大势周期与主结构周期特征判定当前市场状态。"""
    t_tf = normalize_timeframe(profile.trend_tf)
    s_tf = normalize_timeframe(profile.structure_tf)

    t_close = features.get_float(f"{t_tf}.talib.close")
    t_ema50 = features.get_float(f"{t_tf}.talib.ema50")
    t_ema50_slope = features.get_float(f"{t_tf}.talib.ema50_slope")

    s_close = features.get_float(f"{s_tf}.talib.close")
    s_ema20 = features.get_float(f"{s_tf}.talib.ema20")
    s_ema50 = features.get_float(f"{s_tf}.talib.ema50")
    s_ema50_slope = features.get_float(f"{s_tf}.talib.ema50_slope")
    s_adx = features.get_float(f"{s_tf}.talib.adx14")
    s_atr = features.get_float(f"{s_tf}.talib.atr14")
    s_range_high = features.get_float(f"{s_tf}.talib.range_high")
    s_range_low = features.get_float(f"{s_tf}.talib.range_low")
    s_struct = features.get_str(f"{s_tf}.structure.state", "MIXED")

    # 1. 多头趋势：大势站上 EMA50 且斜率未拐空，主结构多头排列并有结构或 ADX 支撑。
    if (
        t_close is not None
        and t_ema50 is not None
        and s_close is not None
        and s_ema20 is not None
        and s_ema50 is not None
    ):
        t_up = t_close > t_ema50 and (t_ema50_slope is None or t_ema50_slope > -0.02)
        s_up = s_close > s_ema50 and s_ema20 > s_ema50
        if t_up and s_up and (s_struct == "HH_HL" or (s_adx is not None and s_adx >= 20.0)):
            return MarketRegime.TREND_UP

        # 2. 空头趋势：严格镜像。
        t_down = t_close < t_ema50 and (t_ema50_slope is None or t_ema50_slope < 0.02)
        s_down = s_close < s_ema50 and s_ema20 < s_ema50
        if t_down and s_down and (s_struct == "LH_LL" or (s_adx is not None and s_adx >= 20.0)):
            return MarketRegime.TREND_DOWN

    # 3. 震荡箱体：主结构 ADX 偏弱、均线走平且具备足够振幅空间（>= 4×ATR）。
    if (
        s_adx is not None
        and s_adx < 20.0
        and s_ema50_slope is not None
        and abs(s_ema50_slope) < 0.08
        and s_atr is not None
        and s_atr > 0
        and s_range_high is not None
        and s_range_low is not None
        and (s_range_high - s_range_low) >= 4.0 * s_atr
    ):
        return MarketRegime.RANGE

    # 4. 日内模式专属：允许以 1h 主结构主导日内趋势（逆 4h 时由上层执行半仓与目标收敛）。
    if (
        profile.name is ScanProfileName.INTRADAY
        and s_close is not None
        and s_ema20 is not None
        and s_ema50 is not None
    ):
        s_up = (
            s_close > s_ema50
            and s_ema20 > s_ema50
            and (s_ema50_slope is None or s_ema50_slope > -0.02)
        )
        if s_up and (s_struct == "HH_HL" or (s_adx is not None and s_adx >= 20.0)):
            return MarketRegime.TREND_UP
        s_down = (
            s_close < s_ema50
            and s_ema20 < s_ema50
            and (s_ema50_slope is None or s_ema50_slope < 0.02)
        )
        if s_down and (s_struct == "LH_LL" or (s_adx is not None and s_adx >= 20.0)):
            return MarketRegime.TREND_DOWN

    # 5. 其余视为过渡态（仅允许 S2 突破回踩且降分）。
    return MarketRegime.TRANSITION


__all__ = ["MarketRegime", "classify_regime"]
