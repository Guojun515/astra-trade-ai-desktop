"""市场结构、零未来函数分形摆动点、支撑阻力聚类与 RSI 背离插件。

弥补开源指标库缺少「结构定义」的空白：
- 分形高低点（left=3, right=3）严格延迟 3 根确认，确保零未来函数；
- 按 0.5×ATR 聚类支撑阻力带并标记极性转换（role_flipped）；
- 识别推动浪回撤比与 RSI 摆动背离。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import talib
from numpy.typing import NDArray

from astra_trade.backend.modules.market.engine.features.bundle import (
    BarFrame,
    DataBundle,
    align_series_to_base,
    normalize_timeframe,
    timeframe_ms,
)
from astra_trade.backend.modules.market.engine.features.vector import FeatureSpec

_EPS = 1e-12
_FRACTAL_N = 3


@dataclass(frozen=True, slots=True)
class SwingPoint:
    """已确认分形摆动点。"""

    index: int
    open_time_ms: int
    price: float
    rsi: float | None
    kind: str  # "high" | "low"


@dataclass(frozen=True, slots=True)
class PriceZone:
    """按 ATR 聚类得到的支撑或阻力价位带。"""

    center: float
    band_low: float
    band_high: float
    touches: int
    last_index: int
    role_flipped: bool


def find_confirmed_swings(
    frame: BarFrame,
    rsi: NDArray[np.float64],
    *,
    up_to_index: int,
    n: int = _FRACTAL_N,
) -> tuple[list[SwingPoint], list[SwingPoint]]:
    """在时刻 ``up_to_index`` 内提取所有已确认分形摆动点（严格 ``i <= up_to_index - n``）。"""
    highs: list[SwingPoint] = []
    lows: list[SwingPoint] = []
    max_i = up_to_index - n
    if max_i < n:
        return highs, lows

    h = frame.high
    lo = frame.low
    ts = frame.open_time_ms
    for i in range(n, max_i + 1):
        left_h = float(np.max(h[i - n : i]))
        right_h = float(np.max(h[i + 1 : i + n + 1]))
        if h[i] >= left_h and h[i] > right_h:
            rsi_val = float(rsi[i]) if np.isfinite(rsi[i]) else None
            highs.append(
                SwingPoint(
                    index=i,
                    open_time_ms=int(ts[i]),
                    price=float(h[i]),
                    rsi=rsi_val,
                    kind="high",
                )
            )
        left_l = float(np.min(lo[i - n : i]))
        right_l = float(np.min(lo[i + 1 : i + n + 1]))
        if lo[i] <= left_l and lo[i] < right_l:
            rsi_val = float(rsi[i]) if np.isfinite(rsi[i]) else None
            lows.append(
                SwingPoint(
                    index=i,
                    open_time_ms=int(ts[i]),
                    price=float(lo[i]),
                    rsi=rsi_val,
                    kind="low",
                )
            )
    return highs, lows


def _classify_structure(
    swing_highs: Sequence[SwingPoint],
    swing_lows: Sequence[SwingPoint],
    atr: float | None,
) -> str:
    """根据最近两个已确认高低点判定结构状态（HH_HL / LH_LL / MIXED）。"""
    if len(swing_highs) < 2 or len(swing_lows) < 2:
        return "MIXED"
    h_prev, h_last = swing_highs[-2].price, swing_highs[-1].price
    l_prev, l_last = swing_lows[-2].price, swing_lows[-1].price
    eps = 0.1 * atr if (atr is not None and atr > 0) else 0.0
    if h_last > h_prev + eps and l_last >= l_prev - eps:
        return "HH_HL"
    if h_last < h_prev - eps and l_last <= l_prev + eps:
        return "LH_LL"
    return "MIXED"


def _count_center_crosses(
    closes: NDArray[np.float64],
    center: float,
    *,
    start_idx: int,
    end_idx: int,
) -> int:
    """统计自 ``start_idx`` 至 ``end_idx`` 收盘价有效穿越价位中心的次数。"""
    if start_idx >= end_idx or start_idx < 0 or end_idx >= closes.shape[0]:
        return 0
    crosses = 0
    prev_sign = 0
    for i in range(start_idx, end_idx + 1):
        val = float(closes[i])
        if not np.isfinite(val):
            continue
        diff = val - center
        if abs(diff) <= _EPS:
            continue
        sign = 1 if diff > 0 else -1
        if prev_sign != 0 and sign != prev_sign:
            crosses += 1
        prev_sign = sign
    return crosses


def _cluster_zones(
    swing_highs: Sequence[SwingPoint],
    swing_lows: Sequence[SwingPoint],
    *,
    close: float,
    atr: float | None,
    closes: NDArray[np.float64] | None = None,
    up_to_index: int | None = None,
    max_age_bars: int = 96,
    max_crosses: int = 3,
) -> tuple[list[PriceZone], list[PriceZone]]:
    """将近期有效的已确认摆动点按 ``0.5 × ATR`` 聚类为支撑区与阻力区。

    当提供 ``closes`` 与 ``up_to_index`` 时，严格零未来函数地剔除两类失真价位带：
    1. 超过 ``max_age_bars`` 根 K 线的陈旧摆动点；
    2. 在 ``last_index`` 之后被收盘价反复双向穿透 >= ``max_crosses`` 次的失效横盘簇。
    """
    if atr is None or atr <= _EPS:
        return [], []
    radius = 0.5 * atr
    raw_points = [*swing_highs, *swing_lows]
    if up_to_index is not None and max_age_bars > 0:
        raw_points = [pt for pt in raw_points if (up_to_index - pt.index) <= max_age_bars]
    points = sorted(raw_points, key=lambda p: p.price)
    if not points:
        return [], []

    clusters: list[list[SwingPoint]] = [[points[0]]]
    for pt in points[1:]:
        cluster_center = sum(item.price for item in clusters[-1]) / len(clusters[-1])
        if abs(pt.price - cluster_center) <= radius:
            clusters[-1].append(pt)
        else:
            clusters.append([pt])

    supports: list[PriceZone] = []
    resistances: list[PriceZone] = []
    for grp in clusters:
        prices = [item.price for item in grp]
        center = sum(prices) / len(prices)
        band_low = min(prices)
        band_high = max(prices)
        last_idx = max(item.index for item in grp)
        if (
            closes is not None
            and up_to_index is not None
            and max_crosses > 0
            and _count_center_crosses(closes, center, start_idx=last_idx, end_idx=up_to_index)
            >= max_crosses
        ):
            continue
        has_high = any(item.kind == "high" for item in grp)
        has_low = any(item.kind == "low" for item in grp)
        if center < close:
            supports.append(
                PriceZone(
                    center=center,
                    band_low=band_low,
                    band_high=band_high,
                    touches=len(grp),
                    last_index=last_idx,
                    role_flipped=has_high,
                )
            )
        elif center > close:
            resistances.append(
                PriceZone(
                    center=center,
                    band_low=band_low,
                    band_high=band_high,
                    touches=len(grp),
                    last_index=last_idx,
                    role_flipped=has_low,
                )
            )

    supports.sort(key=lambda z: z.center, reverse=True)
    resistances.sort(key=lambda z: z.center)
    return supports, resistances


def _impulse_pullback_fib(
    frame: BarFrame,
    swing_highs: Sequence[SwingPoint],
    swing_lows: Sequence[SwingPoint],
    *,
    up_to_index: int,
    atr: float | None,
) -> tuple[float | None, float | None]:
    """计算最近多头/空头推动浪的回撤比例（无有效推动浪返回 None）。"""
    if atr is None or atr <= _EPS:
        return None, None

    bull_fib: float | None = None
    if swing_highs:
        peak = swing_highs[-1]
        prior_lows = [pt for pt in swing_lows if pt.index < peak.index]
        if prior_lows:
            anchor = prior_lows[-1]
            leg = peak.price - anchor.price
            if leg >= 2.0 * atr and peak.index < up_to_index:
                low_since = float(np.min(frame.low[peak.index + 1 : up_to_index + 1]))
                bull_fib = (peak.price - low_since) / leg

    bear_fib: float | None = None
    if swing_lows:
        trough = swing_lows[-1]
        prior_highs = [pt for pt in swing_highs if pt.index < trough.index]
        if prior_highs:
            anchor = prior_highs[-1]
            leg = anchor.price - trough.price
            if leg >= 2.0 * atr and trough.index < up_to_index:
                high_since = float(np.max(frame.high[trough.index + 1 : up_to_index + 1]))
                bear_fib = (high_since - trough.price) / leg

    return bull_fib, bear_fib


def _rsi_divergences(
    frame: BarFrame,
    rsi: NDArray[np.float64],
    swing_highs: Sequence[SwingPoint],
    swing_lows: Sequence[SwingPoint],
    *,
    up_to_index: int,
) -> tuple[bool, bool]:
    """检测零未来函数的底背离（bull）与顶背离（bear）。"""
    if up_to_index < 6 or not np.isfinite(rsi[up_to_index]):
        return False, False
    cur_rsi = float(rsi[up_to_index])
    win_start = max(0, up_to_index - 2)

    bull_div = False
    if swing_lows:
        ref = swing_lows[-1]
        dist = up_to_index - ref.index
        if 5 <= dist <= 40 and ref.rsi is not None and ref.rsi <= 42.0:
            recent_low = float(np.min(frame.low[win_start : up_to_index + 1]))
            if (
                recent_low <= ref.price * 1.003
                and cur_rsi >= ref.rsi + 3.0
                and frame.close[up_to_index] > frame.close[up_to_index - 1]
            ):
                bull_div = True

    bear_div = False
    if swing_highs:
        ref = swing_highs[-1]
        dist = up_to_index - ref.index
        if 5 <= dist <= 40 and ref.rsi is not None and ref.rsi >= 58.0:
            recent_high = float(np.max(frame.high[win_start : up_to_index + 1]))
            if (
                recent_high >= ref.price * 0.997
                and cur_rsi <= ref.rsi - 3.0
                and frame.close[up_to_index] < frame.close[up_to_index - 1]
            ):
                bear_div = True

    return bull_div, bear_div


def _snapshot_at(
    frame: BarFrame,
    atr_arr: NDArray[np.float64],
    rsi_arr: NDArray[np.float64],
    idx: int,
    *,
    swings: tuple[list[SwingPoint], list[SwingPoint]] | None = None,
) -> dict[str, Any]:
    """计算单周期在 ``idx`` 时刻（仅看 ``<= idx``）的完整结构快照。"""
    atr_val = float(atr_arr[idx]) if np.isfinite(atr_arr[idx]) else None
    close_val = float(frame.close[idx])
    if swings is None:
        swing_highs, swing_lows = find_confirmed_swings(frame, rsi_arr, up_to_index=idx)
    else:
        swing_highs, swing_lows = swings
    state = _classify_structure(swing_highs, swing_lows, atr_val)
    supports, resistances = _cluster_zones(
        swing_highs,
        swing_lows,
        close=close_val,
        atr=atr_val,
        closes=frame.close,
        up_to_index=idx,
    )
    bull_fib, bear_fib = _impulse_pullback_fib(
        frame, swing_highs, swing_lows, up_to_index=idx, atr=atr_val
    )
    bull_div, bear_div = _rsi_divergences(frame, rsi_arr, swing_highs, swing_lows, up_to_index=idx)

    # 距离口径只取顺向侧（支撑在现价下方/带内，阻力在现价上方/带内），避免刺穿时出现负距离。
    if supports and atr_val is not None and atr_val > _EPS:
        sup_below = [z for z in supports if z.band_high <= close_val]
        if sup_below:
            dist_sup = (close_val - sup_below[0].band_high) / atr_val
        elif any(z.band_low <= close_val <= z.band_high for z in supports):
            dist_sup = 0.0
        else:
            dist_sup = None
    else:
        dist_sup = None
    if resistances and atr_val is not None and atr_val > _EPS:
        res_above = [z for z in resistances if z.band_low >= close_val]
        if res_above:
            dist_res = (res_above[0].band_low - close_val) / atr_val
        elif any(z.band_low <= close_val <= z.band_high for z in resistances):
            dist_res = 0.0
        else:
            dist_res = None
    else:
        dist_res = None
    last_sh = swing_highs[-1].price if swing_highs else None
    last_sl = swing_lows[-1].price if swing_lows else None

    return {
        "state": state,
        "swing_highs": swing_highs[-6:],
        "swing_lows": swing_lows[-6:],
        "last_swing_high": last_sh,
        "last_swing_low": last_sl,
        "supports": supports[:4],
        "resistances": resistances[:4],
        "dist_to_support_atr": dist_sup,
        "dist_to_resistance_atr": dist_res,
        "bull_pullback_fib": bull_fib,
        "bear_pullback_fib": bear_fib,
        "rsi_bull_div": bull_div,
        "rsi_bear_div": bear_div,
    }


_DIGEST_FIELDS = frozenset(
    {
        "state",
        "last_swing_high",
        "last_swing_low",
        "dist_to_support_atr",
        "dist_to_resistance_atr",
        "bull_pullback_fib",
        "bear_pullback_fib",
        "rsi_bull_div",
        "rsi_bear_div",
    }
)


class StructureFeatureProvider:
    """市场结构、分形摆动点、支撑阻力聚类与 RSI 背离插件。"""

    namespace: str = "structure"
    version: str = "1.1.0"

    def specs(self, timeframes: Sequence[str]) -> list[FeatureSpec]:
        """声明本插件在各周期输出的结构特征规格。"""
        items: list[tuple[str, str, int, str]] = [
            ("state", "str", 15, "摆动结构标签（HH_HL / LH_LL / MIXED）"),
            ("swing_highs", "object", 7, "最近已确认摆动高点列表"),
            ("swing_lows", "object", 7, "最近已确认摆动低点列表"),
            ("last_swing_high", "float", 7, "最近已确认摆动高点价格"),
            ("last_swing_low", "float", 7, "最近已确认摆动低点价格"),
            ("supports", "object", 15, "ATR 聚类支撑带列表"),
            ("resistances", "object", 15, "ATR 聚类阻力带列表"),
            ("dist_to_support_atr", "float", 15, "距最近支撑带的 ATR 距离"),
            ("dist_to_resistance_atr", "float", 15, "距最近阻力带的 ATR 距离"),
            ("bull_pullback_fib", "float", 15, "最近多头推动浪回撤比"),
            ("bear_pullback_fib", "float", 15, "最近空头推动浪反弹比"),
            ("rsi_bull_div", "bool", 20, "RSI 底背离信号"),
            ("rsi_bear_div", "bool", 20, "RSI 顶背离信号"),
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
        """计算截面最新已收盘 K 线的全部结构特征。"""
        out: dict[str, Any] = {}
        for raw_tf, frame in bundle.bars.items():
            tf = normalize_timeframe(raw_tf)
            if frame.is_empty:
                continue
            atr_arr = np.asarray(
                talib.ATR(frame.high, frame.low, frame.close, timeperiod=14), dtype=np.float64
            )
            rsi_arr = np.asarray(talib.RSI(frame.close, timeperiod=14), dtype=np.float64)
            snap = _snapshot_at(frame, atr_arr, rsi_arr, len(frame) - 1)
            for name, value in snap.items():
                out[f"{tf}.{self.namespace}.{name}"] = value
        return out

    def compute_series(
        self, bundle: DataBundle, base_timeframe: str = "1h"
    ) -> dict[str, NDArray[np.float64]]:
        """逐根无泄露计算数值型结构序列并对齐到 ``base_timeframe``。"""
        base = bundle.frame(base_timeframe)
        if base is None or base.is_empty:
            return {}
        out: dict[str, NDArray[np.float64]] = {}
        numeric_keys = (
            "last_swing_high",
            "last_swing_low",
            "dist_to_support_atr",
            "dist_to_resistance_atr",
            "bull_pullback_fib",
            "bear_pullback_fib",
            "rsi_bull_div",
            "rsi_bear_div",
        )
        for raw_tf, frame in bundle.bars.items():
            tf = normalize_timeframe(raw_tf)
            n = len(frame)
            if n == 0:
                continue
            atr_arr = np.asarray(
                talib.ATR(frame.high, frame.low, frame.close, timeperiod=14), dtype=np.float64
            )
            rsi_arr = np.asarray(talib.RSI(frame.close, timeperiod=14), dtype=np.float64)
            # 预计算全序列分形摆动点，通过双指针严格按 i - _FRACTAL_N 截断（零未来函数，O(N) 加速）。
            all_highs, all_lows = find_confirmed_swings(frame, rsi_arr, up_to_index=n - 1)
            h_ptr = 0
            l_ptr = 0
            n_highs = len(all_highs)
            n_lows = len(all_lows)
            bufs = {k: np.full(n, np.nan, dtype=np.float64) for k in numeric_keys}
            for i in range(n):
                cutoff = i - _FRACTAL_N
                while h_ptr < n_highs and all_highs[h_ptr].index <= cutoff:
                    h_ptr += 1
                while l_ptr < n_lows and all_lows[l_ptr].index <= cutoff:
                    l_ptr += 1
                snap = _snapshot_at(
                    frame,
                    atr_arr,
                    rsi_arr,
                    i,
                    swings=(all_highs[:h_ptr], all_lows[:l_ptr]),
                )
                for k in numeric_keys:
                    val = snap[k]
                    if isinstance(val, bool):
                        bufs[k][i] = 1.0 if val else 0.0
                    elif val is not None:
                        bufs[k][i] = float(val)
            for k, arr in bufs.items():
                out[f"{tf}.{self.namespace}.{k}"] = align_series_to_base(frame, arr, base)
        return out


def compute_structure_snapshots(
    bundle: DataBundle,
    base_timeframe: str = "1h",
) -> dict[str, list[dict[str, Any] | None]]:
    """预计算各周期完整结构快照（含非数值字段）并因果对齐到 ``base_timeframe``。

    严格遵守 ``src_close_ms <= base_close_ms`` 与 ``cutoff = i - _FRACTAL_N`` 延迟确认，
    供离线回测在 O(N) 时间内获取 ``state / swing_highs / swing_lows / supports / resistances``。
    """
    base = bundle.frame(base_timeframe)
    if base is None or base.is_empty:
        return {}
    base_step = timeframe_ms(base.timeframe) or 0
    base_close_ms = base.open_time_ms + base_step
    n_base = len(base)
    aligned: dict[str, list[dict[str, Any] | None]] = {}

    for raw_tf, frame in bundle.bars.items():
        tf = normalize_timeframe(raw_tf)
        n = len(frame)
        if n == 0:
            aligned[tf] = [None] * n_base
            continue
        atr_arr = np.asarray(
            talib.ATR(frame.high, frame.low, frame.close, timeperiod=14), dtype=np.float64
        )
        rsi_arr = np.asarray(talib.RSI(frame.close, timeperiod=14), dtype=np.float64)
        all_highs, all_lows = find_confirmed_swings(frame, rsi_arr, up_to_index=n - 1)
        h_ptr = 0
        l_ptr = 0
        n_highs = len(all_highs)
        n_lows = len(all_lows)
        raw_snaps: list[dict[str, Any]] = []
        for i in range(n):
            cutoff = i - _FRACTAL_N
            while h_ptr < n_highs and all_highs[h_ptr].index <= cutoff:
                h_ptr += 1
            while l_ptr < n_lows and all_lows[l_ptr].index <= cutoff:
                l_ptr += 1
            raw_snaps.append(
                _snapshot_at(
                    frame,
                    atr_arr,
                    rsi_arr,
                    i,
                    swings=(all_highs[:h_ptr], all_lows[:l_ptr]),
                )
            )
        if tf == base.timeframe and np.array_equal(frame.open_time_ms, base.open_time_ms):
            aligned[tf] = list(raw_snaps)
        else:
            src_step = timeframe_ms(frame.timeframe) or 0
            src_close_ms = frame.open_time_ms + src_step
            idx_map = np.searchsorted(src_close_ms, base_close_ms, side="right") - 1
            aligned[tf] = [raw_snaps[int(j)] if j >= 0 else None for j in idx_map]
    return aligned


__all__ = [
    "PriceZone",
    "StructureFeatureProvider",
    "SwingPoint",
    "compute_structure_snapshots",
    "find_confirmed_swings",
]
