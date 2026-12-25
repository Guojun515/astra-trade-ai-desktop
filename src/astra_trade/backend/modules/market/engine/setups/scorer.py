"""候选信号共振打分器协议（Scorer）与规则打分器（RuleScorer）。

未来可无缝替换为按因子 IC 回归权重的 ``LinearScorer`` 或机器学习 ``ModelScorer``，
而无需改动形态检测器与硬闸门。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from astra_trade.backend.modules.market.engine.features import (
    DEFAULT_SCAN_PROFILE,
    FeatureVector,
    MarketRegime,
    PriceZone,
    ScanProfile,
    ScanProfileName,
)
from astra_trade.backend.modules.market.engine.setups.base import SetupCandidate


@dataclass(frozen=True, slots=True)
class ScoreResult:
    """一次打分结果与逐项拆解明细。"""

    score: int
    breakdown: dict[str, int]


class Scorer(Protocol):
    """候选信号打分器统一协议。"""

    def required_features(self, profile: ScanProfile) -> frozenset[str]:
        """声明打分器依赖的特征键集合。"""
        ...

    def score(
        self,
        candidate: SetupCandidate,
        features: FeatureVector,
        *,
        profile: ScanProfile = DEFAULT_SCAN_PROFILE,
    ) -> ScoreResult:
        """对单个候选信号输出 0..100 的综合评分与拆解。"""
        ...


class RuleScorer:
    """v1 可解释规则共振打分器（基础分 50，按多周期结构、量能、背离与衍生品情绪加减）。"""

    def required_features(self, profile: ScanProfile) -> frozenset[str]:
        """声明默认规则打分器使用的特征键。"""
        t_tf = profile.trend_tf
        s_tf = profile.structure_tf
        g_tf = profile.trigger_tf
        return frozenset(
            {
                f"{t_tf}.talib.close",
                f"{t_tf}.talib.ema20",
                f"{t_tf}.talib.ema50",
                f"{s_tf}.structure.state",
                f"{s_tf}.talib.adx14",
                f"{s_tf}.talib.ema20_deviation_atr",
                f"{g_tf}.talib.volume_ratio",
                f"{g_tf}.talib.close_location",
                "sym.crypto.funding_pctl_30d",
            }
        )

    def score(
        self,
        candidate: SetupCandidate,
        features: FeatureVector,
        *,
        profile: ScanProfile = DEFAULT_SCAN_PROFILE,
    ) -> ScoreResult:
        """计算共振得分并裁剪至 0..100。"""
        t_tf = profile.trend_tf
        s_tf = profile.structure_tf
        g_tf = profile.trigger_tf
        is_long = candidate.direction == "long"

        breakdown: dict[str, int] = {"base": 50}

        # 1. 大势周期方向共振 / 逆势扣分。
        t_close = features.get_float(f"{t_tf}.talib.close")
        t_ema20 = features.get_float(f"{t_tf}.talib.ema20")
        t_ema50 = features.get_float(f"{t_tf}.talib.ema50")
        headwind_penalty = -5 if profile.name is ScanProfileName.INTRADAY else -15
        if t_close is not None and t_ema20 is not None and t_ema50 is not None:
            if is_long:
                if t_close > t_ema50 and t_ema20 > t_ema50:
                    breakdown["trend_alignment"] = 10
                elif t_close < t_ema50 and t_ema20 < t_ema50:
                    breakdown["trend_headwind"] = headwind_penalty
            else:
                if t_close < t_ema50 and t_ema20 < t_ema50:
                    breakdown["trend_alignment"] = 10
                elif t_close > t_ema50 and t_ema20 > t_ema50:
                    breakdown["trend_headwind"] = headwind_penalty

        # 2. 主结构周期结构同向（或 S3 区间双边多次触及）。
        s_state = features.get_str(f"{s_tf}.structure.state", "MIXED")
        supports: list[PriceZone] = list(features.get(f"{s_tf}.structure.supports") or [])
        resistances: list[PriceZone] = list(features.get(f"{s_tf}.structure.resistances") or [])
        if candidate.setup_type == "range_reversion":
            if any(z.touches >= 2 for z in supports) and any(z.touches >= 2 for z in resistances):
                breakdown["range_touches"] = 10
        elif (is_long and s_state == "HH_HL") or (not is_long and s_state == "LH_LL"):
            breakdown["structure_alignment"] = 10

        # 3. 关键价位极性转换重合加分（实测正贡献最强项，权重由 10 提升至 15）。
        zones = supports if is_long else resistances
        s_atr = features.get_float(f"{s_tf}.talib.atr14") or 0.0
        entry_f = float(candidate.suggested_entry)
        if s_atr > 0 and any(
            z.role_flipped and abs(entry_f - z.center) <= 0.6 * s_atr for z in zones
        ):
            breakdown["level_confluence"] = 15

        # 4. 触发 K 线放量确认与强收盘位置加分（剔除历史负相关的 rr_bonus 远端盈亏比奖励）。
        vol_ratio = features.get_float(f"{g_tf}.talib.volume_ratio")
        if vol_ratio is not None and vol_ratio >= 1.25:
            breakdown["trigger_volume"] = 5

        close_loc = features.get_float(f"{g_tf}.talib.close_location")
        if close_loc is not None and (
            (is_long and close_loc >= 0.70) or (not is_long and close_loc <= 0.30)
        ):
            breakdown["trigger_close_strength"] = 5

        # 5. RSI 背离共振。
        div_key = "rsi_bull_div" if is_long else "rsi_bear_div"
        if features.get_bool(f"{g_tf}.structure.{div_key}") or features.get_bool(
            f"{s_tf}.structure.{div_key}"
        ):
            breakdown["rsi_divergence"] = 10

        # 6. 趋势过热惩罚：主结构 ADX 过高且均线乖离较大时，往往处于趋势衰竭末端。
        s_adx = features.get_float(f"{s_tf}.talib.adx14")
        s_dev_atr = features.get_float(f"{s_tf}.talib.ema20_deviation_atr")
        if s_adx is not None and s_adx >= 32.0:
            if s_adx >= 38.0 or (s_dev_atr is not None and abs(s_dev_atr) >= 0.8):
                breakdown["trend_overheat"] = -15
            else:
                breakdown["trend_overheat"] = -10

        # 7. 衍生品资金费率反向拥挤加分 / 同向微拥挤扣分。
        fr = features.get_float("sym.crypto.funding_rate")
        fr_pctl = features.get_float("sym.crypto.funding_pctl_30d")
        if is_long:
            if (fr is not None and fr < 0) or (fr_pctl is not None and fr_pctl <= 0.25):
                breakdown["contrarian_funding"] = 5
            elif fr_pctl is not None and 0.75 < fr_pctl <= 0.90:
                breakdown["crowded_funding"] = -10
        else:
            if (fr is not None and fr > 0) or (fr_pctl is not None and fr_pctl >= 0.75):
                breakdown["contrarian_funding"] = 5
            elif fr_pctl is not None and 0.10 <= fr_pctl < 0.25:
                breakdown["crowded_funding"] = -10

        # 8. 过渡市场状态降级惩罚。
        if candidate.regime is MarketRegime.TRANSITION:
            breakdown["transition_penalty"] = -10

        total = max(0, min(100, sum(breakdown.values())))
        return ScoreResult(score=total, breakdown=breakdown)


__all__ = ["RuleScorer", "ScoreResult", "Scorer"]
