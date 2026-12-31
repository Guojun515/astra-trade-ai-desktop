"""大盘基准（BTC）相对强弱与趋势方向正交因子插件。"""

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
    timeframe_ms,
)
from astra_trade.backend.modules.market.engine.features.vector import FeatureSpec

_EPS = 1e-12


def _pct_return_series(close: NDArray[np.float64], bars_back: int) -> NDArray[np.float64]:
    """逐根无泄露计算 ``bars_back`` 根收益率百分比。"""
    n = close.shape[0]
    out = np.full(n, np.nan, dtype=np.float64)
    if n <= bars_back or bars_back <= 0:
        return out
    prev = close[:-bars_back]
    valid = np.isfinite(prev) & np.isfinite(close[bars_back:]) & (prev > _EPS)
    out[bars_back:] = np.where(
        valid,
        (close[bars_back:] - prev) / np.where(valid, prev, 1.0) * 100.0,
        np.nan,
    )
    return out


def _trend_dir_series(frame: BarFrame) -> NDArray[np.float64]:
    """大盘均线方向编码：1=多头排列, -1=空头排列, 0=震荡/不足。"""
    n = len(frame)
    if n == 0:
        return np.empty(0, dtype=np.float64)
    c = frame.close
    ema20 = np.asarray(talib.EMA(c, timeperiod=20), dtype=np.float64)
    ema50 = np.asarray(talib.EMA(c, timeperiod=50), dtype=np.float64)
    out = np.zeros(n, dtype=np.float64)
    bull = np.isfinite(ema20) & np.isfinite(ema50) & (c > ema50) & (ema20 > ema50)
    bear = np.isfinite(ema20) & np.isfinite(ema50) & (c < ema50) & (ema20 < ema50)
    out[bull] = 1.0
    out[bear] = -1.0
    return out


def _pick_ref_pair(
    bundle: DataBundle,
    *,
    preferred_tf: str | None = None,
) -> tuple[BarFrame | None, BarFrame | None]:
    candidates = (preferred_tf, "1h", "15m", "4h") if preferred_tf else ("1h", "15m", "4h")
    for tf in candidates:
        if not tf:
            continue
        sym_f = bundle.frame(tf)
        bench_f = bundle.benchmark_bars.get(normalize_timeframe(tf))
        if (
            sym_f is not None
            and not sym_f.is_empty
            and bench_f is not None
            and not bench_f.is_empty
        ):
            return sym_f, bench_f
    return None, None


class BenchmarkFeatureProvider:
    """计算目标币种相对 BTC 的超额强弱（RS）与大盘方向对齐状态。"""

    namespace: str = "bench"
    version: str = "1.0.0"

    def specs(self, timeframes: Sequence[str]) -> list[FeatureSpec]:
        """声明品种级相对强弱与大盘方向因子规格。"""
        _ = timeframes
        return [
            FeatureSpec(
                key=f"sym.{self.namespace}.rs_vs_btc_4h",
                dtype="float",
                min_bars=0,
                description="目标币相对 BTC 的 4h 超额收益率（%）",
                digest_default=True,
            ),
            FeatureSpec(
                key=f"sym.{self.namespace}.rs_vs_btc_24h",
                dtype="float",
                min_bars=0,
                description="目标币相对 BTC 的 24h 超额收益率（%）",
                digest_default=True,
            ),
            FeatureSpec(
                key=f"sym.{self.namespace}.btc_trend_dir",
                dtype="float",
                min_bars=0,
                description="BTC 趋势方向编码（1 多 / 0 震荡 / -1 空）",
                digest_default=True,
            ),
        ]

    def compute(self, bundle: DataBundle, *, base_timeframe: str | None = None) -> dict[str, Any]:
        """计算截面最新已收盘 K 线的相对 BTC 强弱指标。"""
        if bundle.symbol.upper().startswith("BTC-"):
            candidates = (
                (base_timeframe, "1h", "15m", "4h") if base_timeframe else ("1h", "15m", "4h")
            )
            sym_f: BarFrame | None = None
            for tf in candidates:
                if not tf:
                    continue
                cand = bundle.frame(tf)
                if cand is not None and not cand.is_empty:
                    sym_f = cand
                    break
            btc_dir = (
                float(_trend_dir_series(sym_f)[-1]) if sym_f is not None and len(sym_f) else 0.0
            )
            return {
                f"sym.{self.namespace}.rs_vs_btc_4h": 0.0,
                f"sym.{self.namespace}.rs_vs_btc_24h": 0.0,
                f"sym.{self.namespace}.btc_trend_dir": btc_dir,
            }

        sym_f, bench_f = _pick_ref_pair(bundle, preferred_tf=base_timeframe)
        if sym_f is None or bench_f is None:
            return {
                f"sym.{self.namespace}.rs_vs_btc_4h": None,
                f"sym.{self.namespace}.rs_vs_btc_24h": None,
                f"sym.{self.namespace}.btc_trend_dir": None,
            }

        step = timeframe_ms(sym_f.timeframe) or 3_600_000
        bars_4h = max(1, round((4 * 3_600_000) / step))
        bars_24h = max(1, round((24 * 3_600_000) / step))
        sym_r4 = _pct_return_series(sym_f.close, bars_4h)[-1]
        sym_r24 = _pct_return_series(sym_f.close, bars_24h)[-1]
        btc_r4 = align_series_to_base(bench_f, _pct_return_series(bench_f.close, bars_4h), sym_f)[
            -1
        ]
        btc_r24 = align_series_to_base(bench_f, _pct_return_series(bench_f.close, bars_24h), sym_f)[
            -1
        ]
        btc_dir = float(align_series_to_base(bench_f, _trend_dir_series(bench_f), sym_f)[-1])

        return {
            f"sym.{self.namespace}.rs_vs_btc_4h": (
                float(sym_r4 - btc_r4) if np.isfinite(sym_r4) and np.isfinite(btc_r4) else None
            ),
            f"sym.{self.namespace}.rs_vs_btc_24h": (
                float(sym_r24 - btc_r24) if np.isfinite(sym_r24) and np.isfinite(btc_r24) else None
            ),
            f"sym.{self.namespace}.btc_trend_dir": btc_dir,
        }

    def compute_series(
        self, bundle: DataBundle, base_timeframe: str = "1h"
    ) -> dict[str, NDArray[np.float64]]:
        """对齐到 ``base_timeframe`` 的相对强弱历史序列（零未来函数）。"""
        base = bundle.frame(base_timeframe)
        if base is None or base.is_empty:
            return {}
        n = len(base)
        if bundle.symbol.upper().startswith("BTC-"):
            return {
                f"sym.{self.namespace}.rs_vs_btc_4h": np.zeros(n, dtype=np.float64),
                f"sym.{self.namespace}.rs_vs_btc_24h": np.zeros(n, dtype=np.float64),
                f"sym.{self.namespace}.btc_trend_dir": _trend_dir_series(base),
            }

        sym_f, bench_f = _pick_ref_pair(bundle, preferred_tf=base_timeframe)
        if sym_f is None or bench_f is None:
            return {
                f"sym.{self.namespace}.rs_vs_btc_4h": np.full(n, np.nan, dtype=np.float64),
                f"sym.{self.namespace}.rs_vs_btc_24h": np.full(n, np.nan, dtype=np.float64),
                f"sym.{self.namespace}.btc_trend_dir": np.full(n, np.nan, dtype=np.float64),
            }
        step = timeframe_ms(sym_f.timeframe) or 3_600_000
        bars_4h = max(1, round((4 * 3_600_000) / step))
        bars_24h = max(1, round((24 * 3_600_000) / step))
        sym_r4 = align_series_to_base(sym_f, _pct_return_series(sym_f.close, bars_4h), base)
        sym_r24 = align_series_to_base(sym_f, _pct_return_series(sym_f.close, bars_24h), base)
        btc_r4 = align_series_to_base(bench_f, _pct_return_series(bench_f.close, bars_4h), base)
        btc_r24 = align_series_to_base(bench_f, _pct_return_series(bench_f.close, bars_24h), base)
        btc_dir = align_series_to_base(bench_f, _trend_dir_series(bench_f), base)
        return {
            f"sym.{self.namespace}.rs_vs_btc_4h": sym_r4 - btc_r4,
            f"sym.{self.namespace}.rs_vs_btc_24h": sym_r24 - btc_r24,
            f"sym.{self.namespace}.btc_trend_dir": btc_dir,
        }


__all__ = ["BenchmarkFeatureProvider"]
