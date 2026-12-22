"""S3 形态检测器：震荡箱体边缘均值回归（仅限 Regime == RANGE）。"""

from __future__ import annotations

from decimal import Decimal

import numpy as np

from astra_trade.backend.modules.market.engine.features import MarketRegime, ScanProfile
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


class RangeReversionDetector:
    """在确认为震荡箱体（RANGE）时，于箱体上下沿出现拒绝信号与背离/极值 RSI 后做均值回归。"""

    setup_type: SetupType = "range_reversion"

    def required_features(self, profile: ScanProfile) -> frozenset[str]:
        """声明 S3 在指定 ScanProfile 下依赖的特征键。"""
        s_tf = profile.structure_tf
        t_tf = profile.trigger_tf
        return frozenset(
            {
                f"{s_tf}.talib.atr14",
                f"{s_tf}.talib.rsi14",
                f"{s_tf}.talib.range_position_pct",
                f"{t_tf}.talib.close",
            }
        )

    def detect(self, ctx: SetupContext) -> SetupCandidate | None:
        """仅在 ``MarketRegime.RANGE`` 下允许边缘抄底/摸顶；趋势市一律返回 None。"""
        if ctx.regime is not MarketRegime.RANGE:
            return None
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
        s_rsi = f.get_float(f"{s_tf}.talib.rsi14")
        s_pos = f.get_float(f"{s_tf}.talib.range_position_pct")
        t_close = f.get_float(f"{t_tf}.talib.close")
        if s_atr is None or s_atr <= 0 or s_rsi is None or s_pos is None or t_close is None:
            return None

        lookback = min(len(s_frame), 50)
        box_high = float(np.max(s_frame.high[-lookback:]))
        box_low = float(np.min(s_frame.low[-lookback:]))
        box_mid = (box_high + box_low) / 2.0

        if direction == "long":
            if s_pos > 18.0:
                return None
            recent_lows = s_frame.low[-2:]
            rel = int(np.argmin(recent_lows))
            edge_low = float(recent_lows[rel])
            anchor_ts = int(s_frame.open_time_ms[-2 + rel])
            if edge_low > box_low + 0.45 * s_atr:
                return None

            rejection = (
                f.get_bool(f"{s_tf}.talib.pin_bar_bull")
                or f.get_bool(f"{s_tf}.talib.bullish_engulfing")
                or f.get_bool(f"{t_tf}.talib.pin_bar_bull")
                or f.get_bool(f"{t_tf}.talib.bullish_engulfing")
            )
            div_or_oversold = (
                f.get_bool(f"{s_tf}.structure.rsi_bull_div")
                or f.get_bool(f"{t_tf}.structure.rsi_bull_div")
                or s_rsi <= 34.0
            )
            if not (rejection and div_or_oversold):
                return None

            entry_low = align_tick(
                to_dec(min(max(box_low, edge_low), t_close)), ctx.price_tick, up=False
            )
            entry_high = align_tick(to_dec(t_close), ctx.price_tick, up=False)
            suggested = align_tick(
                (entry_low + entry_high) / Decimal("2"), ctx.price_tick, up=False
            )
            stop_price = align_tick(
                to_dec(min(box_low, edge_low) - 0.50 * s_atr), ctx.price_tick, up=False
            )
            target1 = align_tick(to_dec(box_mid), ctx.price_tick, up=False)
            target2 = align_tick(to_dec(box_high - 0.35 * s_atr), ctx.price_tick, up=False)
            if stop_price >= suggested or target1 <= suggested:
                return None
            reasons = [
                f"{s_tf} 震荡箱体确认 (Regime=RANGE, 区间位置={s_pos:.1f}%)",
                f"触及箱体下沿 {box_low:.4f} 并出现看涨拒绝 K 线 (RSI={s_rsi:.1f})",
                f"均值回归目标 T1=中轨 {box_mid:.4f}, T2=箱体上沿附近",
            ]
        else:
            if s_pos < 82.0:
                return None
            recent_highs = s_frame.high[-2:]
            rel = int(np.argmax(recent_highs))
            edge_high = float(recent_highs[rel])
            anchor_ts = int(s_frame.open_time_ms[-2 + rel])
            if edge_high < box_high - 0.45 * s_atr:
                return None

            rejection = (
                f.get_bool(f"{s_tf}.talib.pin_bar_bear")
                or f.get_bool(f"{s_tf}.talib.bearish_engulfing")
                or f.get_bool(f"{t_tf}.talib.pin_bar_bear")
                or f.get_bool(f"{t_tf}.talib.bearish_engulfing")
            )
            div_or_overbought = (
                f.get_bool(f"{s_tf}.structure.rsi_bear_div")
                or f.get_bool(f"{t_tf}.structure.rsi_bear_div")
                or s_rsi >= 66.0
            )
            if not (rejection and div_or_overbought):
                return None

            entry_low = align_tick(to_dec(t_close), ctx.price_tick, up=True)
            entry_high = align_tick(
                to_dec(max(min(box_high, edge_high), t_close)), ctx.price_tick, up=True
            )
            suggested = align_tick((entry_low + entry_high) / Decimal("2"), ctx.price_tick, up=True)
            stop_price = align_tick(
                to_dec(max(box_high, edge_high) + 0.50 * s_atr), ctx.price_tick, up=True
            )
            target1 = align_tick(to_dec(box_mid), ctx.price_tick, up=True)
            target2 = align_tick(to_dec(box_low + 0.35 * s_atr), ctx.price_tick, up=True)
            if stop_price <= suggested or target1 >= suggested:
                return None
            reasons = [
                f"{s_tf} 震荡箱体确认 (Regime=RANGE, 区间位置={s_pos:.1f}%)",
                f"触及箱体上沿 {box_high:.4f} 并出现看跌拒绝 K 线 (RSI={s_rsi:.1f})",
                f"均值回归目标 T1=中轨 {box_mid:.4f}, T2=箱体下沿附近",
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


__all__ = ["RangeReversionDetector"]
