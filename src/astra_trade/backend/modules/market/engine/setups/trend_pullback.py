"""S1 形态检测器：趋势回踩延续（主力波段形态）。"""

from __future__ import annotations

from decimal import Decimal

import numpy as np
import talib

from astra_trade.backend.modules.market.engine.features import (
    MarketRegime,
    PriceZone,
    ScanProfile,
    ScanProfileName,
    SwingPoint,
)
from astra_trade.backend.modules.market.engine.setups.base import (
    Direction,
    SetupCandidate,
    SetupContext,
    SetupType,
    align_tick,
    compute_net_rr,
    to_dec,
)
from astra_trade.common.utils.ids import new_id


class TrendPullbackDetector:
    """检测多头/空头趋势中的健康回踩与小周期止跌收回确认。"""

    setup_type: SetupType = "trend_pullback"

    def required_features(self, profile: ScanProfile) -> frozenset[str]:
        """声明 S1 在指定 ScanProfile 下依赖的特征键。"""
        s_tf = profile.structure_tf
        t_tf = profile.trigger_tf
        return frozenset(
            {
                f"{s_tf}.talib.ema20",
                f"{s_tf}.talib.ema50",
                f"{s_tf}.talib.atr14",
                f"{s_tf}.talib.rsi14",
                f"{s_tf}.structure.supports",
                f"{s_tf}.structure.resistances",
                f"{t_tf}.talib.close",
                f"{t_tf}.talib.ema20",
                f"{t_tf}.talib.macd_hist_slope",
            }
        )

    def detect(self, ctx: SetupContext) -> SetupCandidate | None:
        """在 ``TREND_UP`` 中检测回踩做多，在 ``TREND_DOWN`` 中检测反弹做空。"""
        if ctx.regime is MarketRegime.TREND_UP:
            return self._detect_side(ctx, direction="long")
        if ctx.regime is MarketRegime.TREND_DOWN:
            return self._detect_side(ctx, direction="short")
        return None

    def _detect_side(self, ctx: SetupContext, *, direction: Direction) -> SetupCandidate | None:
        s_tf = ctx.profile.structure_tf
        t_tf = ctx.profile.trigger_tf
        s_frame = ctx.bundle.frame(s_tf)
        t_frame = ctx.bundle.frame(t_tf)
        if s_frame is None or t_frame is None or len(s_frame) < 30 or len(t_frame) < 25:
            return None

        f = ctx.features
        s_ema20 = f.get_float(f"{s_tf}.talib.ema20")
        s_ema50 = f.get_float(f"{s_tf}.talib.ema50")
        s_atr = f.get_float(f"{s_tf}.talib.atr14")
        t_close = f.get_float(f"{t_tf}.talib.close")
        t_ema20 = f.get_float(f"{t_tf}.talib.ema20")
        t_macd_slope = f.get_float(f"{t_tf}.talib.macd_hist_slope")
        if (
            s_ema20 is None
            or s_ema50 is None
            or s_atr is None
            or s_atr <= 0
            or t_close is None
            or t_ema20 is None
        ):
            return None

        # 最近 3 根结构周期 K 线的回踩极值与 RSI 重置窗口。
        recent_s_rsi = np.asarray(talib.RSI(s_frame.close, timeperiod=14), dtype=np.float64)[-3:]
        valid_rsi = recent_s_rsi[np.isfinite(recent_s_rsi)]
        if valid_rsi.shape[0] == 0:
            return None

        s_highs: list[SwingPoint] = list(f.get(f"{s_tf}.structure.swing_highs") or [])
        s_lows: list[SwingPoint] = list(f.get(f"{s_tf}.structure.swing_lows") or [])
        supports: list[PriceZone] = list(f.get(f"{s_tf}.structure.supports") or [])
        resistances: list[PriceZone] = list(f.get(f"{s_tf}.structure.resistances") or [])
        reasons: list[str] = []

        is_intraday = ctx.profile.name is ScanProfileName.INTRADAY
        trend_tf = ctx.profile.trend_tf
        trend_close = f.get_float(f"{trend_tf}.talib.close")
        trend_ema50 = f.get_float(f"{trend_tf}.talib.ema50")
        t_atr = f.get_float(f"{t_tf}.talib.atr14") or s_atr
        counter_trend_intraday = (
            is_intraday
            and trend_close is not None
            and trend_ema50 is not None
            and (
                (direction == "long" and trend_close < trend_ema50)
                or (direction == "short" and trend_close > trend_ema50)
            )
        )

        if direction == "long":
            recent_lows = s_frame.low[-3:]
            pb_rel = int(np.argmin(recent_lows))
            pb_low = float(recent_lows[pb_rel])
            anchor_ts = int(s_frame.open_time_ms[-3 + pb_rel])

            in_ema_zone = (s_ema50 - 0.50 * s_atr) <= pb_low <= (s_ema20 + 0.25 * s_atr)
            hit_flipped_sup = any(
                z.role_flipped and abs(pb_low - z.center) <= 0.40 * s_atr for z in supports
            )
            bull_fib = f.get_float(f"{s_tf}.structure.bull_pullback_fib")
            min_rsi = float(np.min(valid_rsi))
            deep_pullback_ok = (
                (in_ema_zone or hit_flipped_sup)
                and (bull_fib is None or 0.30 <= bull_fib <= 0.72)
                and (36.0 <= min_rsi <= 56.0)
                and float(s_frame.close[-1]) >= s_ema50
            )
            # 日内仅在趋势初段（ADX < 28）允许 15m EMA20 浅回踩，避免高 ADX 末段追高。
            s_adx = f.get_float(f"{s_tf}.talib.adx14")
            t_low_recent = float(np.min(t_frame.low[-3:]))
            shallow_intraday_ok = (
                is_intraday
                and (s_adx is None or s_adx < 28.0)
                and float(s_frame.close[-1]) > s_ema20 > s_ema50
                and t_low_recent <= (t_ema20 + 0.35 * t_atr)
                and t_low_recent >= (s_ema50 - 0.50 * s_atr)
            )
            if not (deep_pullback_ok or shallow_intraday_ok):
                return None
            if shallow_intraday_ok and not deep_pullback_ok:
                t_rel = int(np.argmin(t_frame.low[-3:]))
                pb_low = t_low_recent
                anchor_ts = int(t_frame.open_time_ms[-3 + t_rel])

            # 触发周期确认：收回 EMA20 并突破近 3 根高点，或出现强拒绝 K 线 + MACD 拐头。
            reclaimed = (
                t_close > t_ema20
                and float(np.min(t_frame.low[-4:])) <= t_ema20 * 1.002
                and t_close > float(np.max(t_frame.high[-4:-1]))
                and float(t_frame.close[-1]) > float(t_frame.open[-1])
            )
            rejection_bar = (
                f.get_bool(f"{s_tf}.talib.bullish_engulfing")
                or f.get_bool(f"{s_tf}.talib.pin_bar_bull")
                or f.get_bool(f"{t_tf}.talib.bullish_engulfing")
                or f.get_bool(f"{t_tf}.talib.pin_bar_bull")
            ) and (t_macd_slope is not None and t_macd_slope > 0)
            if not (reclaimed or rejection_bar):
                return None

            entry_high = align_tick(to_dec(t_close), ctx.price_tick, up=False)
            raw_entry_low = max(pb_low, t_close - 0.35 * s_atr)
            entry_low = align_tick(to_dec(min(raw_entry_low, t_close)), ctx.price_tick, up=False)
            suggested = align_tick(
                (entry_low + entry_high) / Decimal("2"), ctx.price_tick, up=False
            )

            t_swing_low = f.get_float(f"{t_tf}.structure.last_swing_low")
            base_stop_ref = min(pb_low, t_swing_low) if t_swing_low is not None else pb_low
            # 硬编码最小止损下限 0.75 × structure_ATR（不走配置）：避免过贴毛刺扫损并与 G5_STOP_WIDTH(>=0.70) 自冲突。
            # 注意：与风控 risk.atr_multiplier（如 2.0）无叠加关系——后者仅在未显式提供 stop_price 时作为回退使用。
            raw_stop = min(base_stop_ref - 0.30 * s_atr, float(suggested) - 0.75 * s_atr)
            stop_price = align_tick(to_dec(max(raw_stop, 0.000001)), ctx.price_tick, up=False)
            if stop_price >= suggested:
                return None

            risk_dist = float(suggested - stop_price)
            prev_high = (
                s_highs[-1].price if s_highs and s_highs[-1].price > float(suggested) else None
            )
            if prev_high is None:
                prev_high = float(np.max(s_frame.high[-30:]))
            if prev_high <= float(suggested) + risk_dist:
                prev_high = float(suggested) + 2.5 * risk_dist
            # 若前高过远（日内 >2.5R、波段 >4.5R）且前方有更近的有效阻力（至少 1.2R），优先取该阻力作为 T1 提高触达率。
            max_far_r = 2.5 if is_intraday else 4.5
            valid_res = [
                z.band_low for z in resistances if z.band_low >= float(suggested) + 1.2 * risk_dist
            ]
            if prev_high > float(suggested) + max_far_r * risk_dist and valid_res:
                t1_raw = min(prev_high, min(valid_res))
            elif is_intraday and prev_high > float(suggested) + 2.8 * risk_dist:
                t1_raw = float(suggested) + 1.5 * risk_dist
            else:
                t1_raw = prev_high
            # 日内逆大势反弹单：若 4h EMA50 在上方且空间足够，优先收敛 T1 至 4h EMA50。
            if (
                counter_trend_intraday
                and trend_ema50 is not None
                and trend_ema50 >= float(suggested) + 1.8 * risk_dist
            ):
                t1_raw = min(t1_raw, trend_ema50)
            target1 = align_tick(to_dec(t1_raw), ctx.price_tick, up=False)

            t2_raw = float(target1) + 0.618 * max(float(target1) - pb_low, risk_dist)
            if s_highs and s_lows:
                prior_lows = [pt for pt in s_lows if pt.index < s_highs[-1].index]
                if prior_lows:
                    leg = s_highs[-1].price - prior_lows[-1].price
                    if leg > 0:
                        t2_raw = max(t2_raw, prior_lows[-1].price + 1.272 * leg)
            target2 = align_tick(to_dec(t2_raw), ctx.price_tick, up=False)

            reasons.append(
                f"{ctx.profile.trend_tf}/{s_tf} 多头趋势确认 (Regime={ctx.regime.value})"
            )
            if shallow_intraday_ok and not deep_pullback_ok:
                reasons.append(f"{t_tf} 日内浅回踩 EMA20 支撑区 (低点={pb_low:.4f})")
            else:
                reasons.append(f"{s_tf} 回踩至价值区 (低点={pb_low:.4f}, RSI 最低={min_rsi:.1f})")
            reasons.append(
                f"{t_tf} 触发确认: {'收复 EMA20 并破近 3 根高点' if reclaimed else '拒绝 K 线 + MACD 拐头'}"
            )
            if counter_trend_intraday:
                reasons.append("[日内逆大势反弹 · 强制半仓 0.5x]")
        else:
            recent_highs = s_frame.high[-3:]
            pb_rel = int(np.argmax(recent_highs))
            pb_high = float(recent_highs[pb_rel])
            anchor_ts = int(s_frame.open_time_ms[-3 + pb_rel])

            in_ema_zone = (s_ema20 - 0.25 * s_atr) <= pb_high <= (s_ema50 + 0.50 * s_atr)
            hit_flipped_res = any(
                z.role_flipped and abs(pb_high - z.center) <= 0.40 * s_atr for z in resistances
            )
            bear_fib = f.get_float(f"{s_tf}.structure.bear_pullback_fib")
            max_rsi = float(np.max(valid_rsi))
            deep_pullback_ok = (
                (in_ema_zone or hit_flipped_res)
                and (bear_fib is None or 0.30 <= bear_fib <= 0.72)
                and (44.0 <= max_rsi <= 64.0)
                and float(s_frame.close[-1]) <= s_ema50
            )
            s_adx = f.get_float(f"{s_tf}.talib.adx14")
            t_high_recent = float(np.max(t_frame.high[-3:]))
            shallow_intraday_ok = (
                is_intraday
                and (s_adx is None or s_adx < 28.0)
                and float(s_frame.close[-1]) < s_ema20 < s_ema50
                and t_high_recent >= (t_ema20 - 0.35 * t_atr)
                and t_high_recent <= (s_ema50 + 0.50 * s_atr)
            )
            if not (deep_pullback_ok or shallow_intraday_ok):
                return None
            if shallow_intraday_ok and not deep_pullback_ok:
                t_rel = int(np.argmax(t_frame.high[-3:]))
                pb_high = t_high_recent
                anchor_ts = int(t_frame.open_time_ms[-3 + t_rel])

            reclaimed = (
                t_close < t_ema20
                and float(np.max(t_frame.high[-4:])) >= t_ema20 * 0.998
                and t_close < float(np.min(t_frame.low[-4:-1]))
                and float(t_frame.close[-1]) < float(t_frame.open[-1])
            )
            rejection_bar = (
                f.get_bool(f"{s_tf}.talib.bearish_engulfing")
                or f.get_bool(f"{s_tf}.talib.pin_bar_bear")
                or f.get_bool(f"{t_tf}.talib.bearish_engulfing")
                or f.get_bool(f"{t_tf}.talib.pin_bar_bear")
            ) and (t_macd_slope is not None and t_macd_slope < 0)
            if not (reclaimed or rejection_bar):
                return None

            entry_low = align_tick(to_dec(t_close), ctx.price_tick, up=True)
            raw_entry_high = min(pb_high, t_close + 0.35 * s_atr)
            entry_high = align_tick(to_dec(max(raw_entry_high, t_close)), ctx.price_tick, up=True)
            suggested = align_tick((entry_low + entry_high) / Decimal("2"), ctx.price_tick, up=True)

            t_swing_high = f.get_float(f"{t_tf}.structure.last_swing_high")
            base_stop_ref = max(pb_high, t_swing_high) if t_swing_high is not None else pb_high
            # 硬编码最小止损下限 0.75 × structure_ATR（不走配置）：避免过贴毛刺扫损并与 G5_STOP_WIDTH(>=0.70) 自冲突。
            # 注意：与风控 risk.atr_multiplier（如 2.0）无叠加关系——后者仅在未显式提供 stop_price 时作为回退使用。
            raw_stop = max(base_stop_ref + 0.30 * s_atr, float(suggested) + 0.75 * s_atr)
            stop_price = align_tick(to_dec(raw_stop), ctx.price_tick, up=True)
            if stop_price <= suggested:
                return None

            risk_dist = float(stop_price - suggested)
            prev_low = s_lows[-1].price if s_lows and s_lows[-1].price < float(suggested) else None
            if prev_low is None:
                prev_low = float(np.min(s_frame.low[-30:]))
            if prev_low >= float(suggested) - risk_dist:
                prev_low = max(0.000001, float(suggested) - 2.5 * risk_dist)
            max_far_r = 2.5 if is_intraday else 4.5
            valid_sup = [
                z.band_high for z in supports if z.band_high <= float(suggested) - 1.2 * risk_dist
            ]
            if prev_low < float(suggested) - max_far_r * risk_dist and valid_sup:
                t1_raw = max(prev_low, max(valid_sup))
            elif is_intraday and prev_low < float(suggested) - 2.8 * risk_dist:
                t1_raw = max(0.000001, float(suggested) - 1.5 * risk_dist)
            else:
                t1_raw = prev_low
            if (
                counter_trend_intraday
                and trend_ema50 is not None
                and trend_ema50 <= float(suggested) - 1.8 * risk_dist
            ):
                t1_raw = max(t1_raw, trend_ema50)
            target1 = align_tick(to_dec(max(t1_raw, 0.000001)), ctx.price_tick, up=True)

            t2_raw = max(
                0.000001, float(target1) - 0.618 * max(pb_high - float(target1), risk_dist)
            )
            if s_lows and s_highs:
                prior_highs = [pt for pt in s_highs if pt.index < s_lows[-1].index]
                if prior_highs:
                    leg = prior_highs[-1].price - s_lows[-1].price
                    if leg > 0:
                        t2_raw = min(t2_raw, max(0.000001, prior_highs[-1].price - 1.272 * leg))
            target2 = align_tick(to_dec(t2_raw), ctx.price_tick, up=True)

            reasons.append(
                f"{ctx.profile.trend_tf}/{s_tf} 空头趋势确认 (Regime={ctx.regime.value})"
            )
            if shallow_intraday_ok and not deep_pullback_ok:
                reasons.append(f"{t_tf} 日内浅反抽 EMA20 阻力区 (高点={pb_high:.4f})")
            else:
                reasons.append(
                    f"{s_tf} 反弹至均线阻力区 (高点={pb_high:.4f}, RSI 最高={max_rsi:.1f})"
                )
            reasons.append(
                f"{t_tf} 触发确认: {'跌破 EMA20 并破近 3 根低点' if reclaimed else '看跌拒绝 K 线 + MACD 拐头'}"
            )
            if counter_trend_intraday:
                reasons.append("[日内逆大势反抽 · 强制半仓 0.5x]")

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


__all__ = ["TrendPullbackDetector"]
