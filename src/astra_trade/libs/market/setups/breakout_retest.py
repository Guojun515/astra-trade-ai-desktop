"""S2 形态检测器：放量突破后回踩确认（严格禁止突破首根追单）。"""

from __future__ import annotations

from decimal import Decimal

import numpy as np

from astra_trade.libs.common.ids import new_id
from astra_trade.libs.market.features.profile import ScanProfile
from astra_trade.libs.market.features.regime import MarketRegime
from astra_trade.libs.market.setups.base import (
    Direction,
    SetupCandidate,
    SetupContext,
    SetupType,
    align_tick,
    compute_net_rr,
    to_dec,
)

_EPS = 1e-12


class BreakoutRetestDetector:
    """检测结构周期放量突破箱体后、1~8 根内回踩不破并由触发周期二次启动的形态。"""

    setup_type: SetupType = "breakout_retest"

    def required_features(self, profile: ScanProfile) -> frozenset[str]:
        """声明 S2 在指定 ScanProfile 下依赖的特征键。"""
        s_tf = profile.structure_tf
        t_tf = profile.trigger_tf
        return frozenset(
            {
                f"{s_tf}.talib.atr14",
                f"{t_tf}.talib.close",
                f"{t_tf}.talib.close_location",
            }
        )

    def detect(self, ctx: SetupContext) -> SetupCandidate | None:
        """在趋势或过渡态中检测突破回踩（震荡未破位不触发）。"""
        if ctx.regime is MarketRegime.RANGE:
            return None
        if ctx.regime is MarketRegime.TREND_UP:
            return self._detect_side(ctx, direction="long")
        if ctx.regime is MarketRegime.TREND_DOWN:
            return self._detect_side(ctx, direction="short")
        # TRANSITION 态双向均检查，优先返回有有效回踩的一侧。
        return self._detect_side(ctx, direction="long") or self._detect_side(ctx, direction="short")

    def _detect_side(self, ctx: SetupContext, *, direction: Direction) -> SetupCandidate | None:
        s_tf = ctx.profile.structure_tf
        t_tf = ctx.profile.trigger_tf
        s_frame = ctx.bundle.frame(s_tf)
        t_frame = ctx.bundle.frame(t_tf)
        if s_frame is None or t_frame is None or len(s_frame) < 30 or len(t_frame) < 10:
            return None

        f = ctx.features
        s_atr = f.get_float(f"{s_tf}.talib.atr14")
        t_close = f.get_float(f"{t_tf}.talib.close")
        t_close_loc = f.get_float(f"{t_tf}.talib.close_location")
        if s_atr is None or s_atr <= 0 or t_close is None or t_close_loc is None:
            return None

        last_idx = len(s_frame) - 1
        # 突破 K 线必须严格早于当前末根（1..8 根之前），禁止突破首根直接追单！
        start_b = max(20, last_idx - 8)
        end_b = last_idx - 1
        if end_b < start_b:
            return None

        # 从最近往回寻找有效突破 K 线。
        for b_idx in range(end_b, start_b - 1, -1):
            box_high = float(np.max(s_frame.high[b_idx - 20 : b_idx]))
            box_low = float(np.min(s_frame.low[b_idx - 20 : b_idx]))
            box_height = box_high - box_low
            if box_height <= _EPS or box_height > 6.0 * s_atr:
                continue

            avg_vol = float(np.mean(s_frame.volume[b_idx - 20 : b_idx]))
            if avg_vol <= _EPS:
                continue
            b_vol_ratio = float(s_frame.volume[b_idx]) / avg_vol
            if b_vol_ratio < 1.4:
                continue
            b_span = max(float(s_frame.high[b_idx] - s_frame.low[b_idx]), _EPS)
            b_close_loc = (float(s_frame.close[b_idx]) - float(s_frame.low[b_idx])) / b_span
            anchor_ts = int(s_frame.open_time_ms[b_idx])

            if direction == "long":
                level = box_high
                if float(s_frame.close[b_idx]) <= level + 0.15 * s_atr or b_close_loc < 0.60:
                    continue
                after_closes = s_frame.close[b_idx + 1 :]
                after_lows = s_frame.low[b_idx + 1 :]
                if float(np.min(after_closes)) < level - 0.15 * s_atr:
                    continue
                retest_low = float(np.min(after_lows))
                if not ((level - 0.40 * s_atr) <= retest_low <= (level + 0.35 * s_atr)):
                    continue
                # 触发周期二次启动阳线。
                if (
                    t_close <= level + 0.10 * s_atr
                    or float(t_frame.close[-1]) <= float(t_frame.open[-1])
                    or t_close_loc < 0.60
                ):
                    continue

                entry_low = align_tick(to_dec(level), ctx.price_tick, up=False)
                entry_high = align_tick(to_dec(t_close), ctx.price_tick, up=False)
                suggested = align_tick(
                    (entry_low + entry_high) / Decimal("2"), ctx.price_tick, up=False
                )
                raw_stop = min(retest_low, level - 0.40 * s_atr) - 0.15 * s_atr
                stop_price = align_tick(to_dec(raw_stop), ctx.price_tick, up=False)
                if stop_price >= suggested:
                    continue
                risk_dist = float(suggested - stop_price)
                target1 = align_tick(
                    to_dec(level + max(box_height, 2.2 * risk_dist)),
                    ctx.price_tick,
                    up=False,
                )
                target2 = align_tick(
                    to_dec(level + max(1.618 * box_height, 3.2 * risk_dist)),
                    ctx.price_tick,
                    up=False,
                )
                reasons = [
                    f"{s_tf} 放量突破箱体上沿 {level:.4f} (量比={b_vol_ratio:.2f}×)",
                    f"突破后回踩至 {retest_low:.4f} 未跌破，确认支撑有效",
                    f"{t_tf} 阳线二次收复 {t_close:.4f} (close_loc={t_close_loc:.2f})",
                ]
            else:
                level = box_low
                if float(s_frame.close[b_idx]) >= level - 0.15 * s_atr or b_close_loc > 0.40:
                    continue
                after_closes = s_frame.close[b_idx + 1 :]
                after_highs = s_frame.high[b_idx + 1 :]
                if float(np.max(after_closes)) > level + 0.15 * s_atr:
                    continue
                retest_high = float(np.max(after_highs))
                if not ((level - 0.35 * s_atr) <= retest_high <= (level + 0.40 * s_atr)):
                    continue
                if (
                    t_close >= level - 0.10 * s_atr
                    or float(t_frame.close[-1]) >= float(t_frame.open[-1])
                    or t_close_loc > 0.40
                ):
                    continue

                entry_low = align_tick(to_dec(t_close), ctx.price_tick, up=True)
                entry_high = align_tick(to_dec(level), ctx.price_tick, up=True)
                suggested = align_tick(
                    (entry_low + entry_high) / Decimal("2"), ctx.price_tick, up=True
                )
                raw_stop = max(retest_high, level + 0.40 * s_atr) + 0.15 * s_atr
                stop_price = align_tick(to_dec(raw_stop), ctx.price_tick, up=True)
                if stop_price <= suggested:
                    continue
                risk_dist = float(stop_price - suggested)
                target1 = align_tick(
                    to_dec(max(0.000001, level - max(box_height, 2.2 * risk_dist))),
                    ctx.price_tick,
                    up=True,
                )
                target2 = align_tick(
                    to_dec(max(0.000001, level - max(1.618 * box_height, 3.2 * risk_dist))),
                    ctx.price_tick,
                    up=True,
                )
                reasons = [
                    f"{s_tf} 放量跌破箱体下沿 {level:.4f} (量比={b_vol_ratio:.2f}×)",
                    f"跌破后反抽至 {retest_high:.4f} 受阻未收回",
                    f"{t_tf} 阴线二次走弱 {t_close:.4f} (close_loc={t_close_loc:.2f})",
                ]

            rr_t1 = compute_net_rr(
                entry=suggested,
                stop=stop_price,
                target=target1,
                direction=direction,
                fee_rate=ctx.fee_rate,
            )
            now_ms = ctx.now_ms or ctx.bundle.as_of_ms
            return SetupCandidate(
                signal_id=new_id("sig"),
                dedup_key=f"{ctx.symbol}:{self.setup_type}:{direction}:{anchor_ts}",
                symbol=ctx.symbol,
                setup_type=self.setup_type,
                direction=direction,
                regime=ctx.regime,
                entry_low=entry_low,
                entry_high=entry_high,
                suggested_entry=suggested,
                stop_price=stop_price,
                target1=target1,
                target2=target2,
                rr_t1=rr_t1,
                reasons=reasons,
                features_digest=ctx.features.digest(ctx.digest_whitelist),
                anchor_open_time_ms=anchor_ts,
                created_at_ms=now_ms,
                valid_until_ms=now_ms + ctx.profile.valid_duration_ms,
            )
        return None


__all__ = ["BreakoutRetestDetector"]
