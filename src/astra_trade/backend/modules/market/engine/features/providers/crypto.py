"""加密永续合约衍生品因子插件（资金费率分位、OI 变化与精英多空比）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

import numpy as np
from numpy.typing import NDArray

from astra_trade.backend.modules.market.engine.features.bundle import DataBundle
from astra_trade.backend.modules.market.engine.features.vector import FeatureSpec


def _parse_float(value: Any) -> float | None:
    """将字符串或 Decimal 安全转换为 float。"""
    if value is None:
        return None
    try:
        num = float(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return num if np.isfinite(num) else None


class CryptoDerivativeProvider:
    """基于 ``DerivativeRepository.summarize_symbol`` 与历史衍生品序列的加密原生因子插件。"""

    namespace: str = "crypto"
    version: str = "1.1.0"

    def specs(self, timeframes: Sequence[str]) -> list[FeatureSpec]:
        """声明品种级衍生品因子规格（与 K 线周期无关）。"""
        _ = timeframes
        return [
            FeatureSpec(
                key=f"sym.{self.namespace}.funding_rate",
                dtype="float",
                min_bars=0,
                description="当前永续资金费率",
                digest_default=True,
            ),
            FeatureSpec(
                key=f"sym.{self.namespace}.funding_pctl_30d",
                dtype="float",
                min_bars=0,
                description="资金费率 30 天历史分位数 0..1",
                digest_default=True,
            ),
            FeatureSpec(
                key=f"sym.{self.namespace}.open_interest",
                dtype="float",
                min_bars=0,
                description="当前合约未平仓量",
                digest_default=False,
            ),
            FeatureSpec(
                key=f"sym.{self.namespace}.oi_change_1h_pct",
                dtype="float",
                min_bars=0,
                description="未平仓量 1 小时变化百分比",
                digest_default=True,
            ),
            FeatureSpec(
                key=f"sym.{self.namespace}.oi_change_4h_pct",
                dtype="float",
                min_bars=0,
                description="未平仓量 4 小时变化百分比",
                digest_default=True,
            ),
            FeatureSpec(
                key=f"sym.{self.namespace}.oi_change_24h_pct",
                dtype="float",
                min_bars=0,
                description="未平仓量 24 小时变化百分比",
                digest_default=True,
            ),
            FeatureSpec(
                key=f"sym.{self.namespace}.oi_pctl_30d",
                dtype="float",
                min_bars=0,
                description="未平仓量 30 天历史分位数 0..1",
                digest_default=False,
            ),
            FeatureSpec(
                key=f"sym.{self.namespace}.oi_price_regime",
                dtype="str",
                min_bars=0,
                description="价仓四象限状态（long_build/short_cover/short_build/long_unwind/neutral）",
                digest_default=True,
            ),
            FeatureSpec(
                key=f"sym.{self.namespace}.elite_account_ls",
                dtype="float",
                min_bars=0,
                description="精英账户多空比",
                digest_default=False,
            ),
            FeatureSpec(
                key=f"sym.{self.namespace}.elite_position_ls",
                dtype="float",
                min_bars=0,
                description="精英持仓多空比",
                digest_default=True,
            ),
        ]

    @staticmethod
    def _oi_pct_change(
        oi_ts: NDArray[np.int64],
        oi_vals: NDArray[np.float64],
        ref_ms: int,
        lookback_ms: int,
    ) -> float | None:
        if oi_ts.shape[0] < 2:
            return None
        cur_idx = int(np.searchsorted(oi_ts, ref_ms, side="right")) - 1
        prev_idx = int(np.searchsorted(oi_ts, ref_ms - lookback_ms, side="right")) - 1
        if cur_idx < 0 or prev_idx < 0:
            return None
        cur_v = float(oi_vals[cur_idx])
        prev_v = float(oi_vals[prev_idx])
        if not (np.isfinite(cur_v) and np.isfinite(prev_v)) or abs(prev_v) <= 1e-12:
            return None
        return (cur_v - prev_v) / prev_v * 100.0

    @staticmethod
    def _classify_oi_price(price_chg: float | None, oi_chg: float | None) -> str:
        if price_chg is None or oi_chg is None:
            return "neutral"
        if abs(price_chg) < 0.001 or abs(oi_chg) < 0.05:
            return "neutral"
        if price_chg > 0 and oi_chg > 0:
            return "long_build"
        if price_chg > 0 and oi_chg < 0:
            return "short_cover"
        if price_chg < 0 and oi_chg > 0:
            return "short_build"
        return "long_unwind"

    def compute(self, bundle: DataBundle) -> dict[str, Any]:
        """从 ``bundle.derivatives`` 与可选历史序列提取规范化衍生品因子。"""
        deriv = bundle.derivatives
        if not isinstance(deriv, Mapping) or not deriv:
            return {
                f"sym.{self.namespace}.funding_rate": None,
                f"sym.{self.namespace}.funding_pctl_30d": None,
                f"sym.{self.namespace}.open_interest": None,
                f"sym.{self.namespace}.oi_change_1h_pct": None,
                f"sym.{self.namespace}.oi_change_4h_pct": None,
                f"sym.{self.namespace}.oi_change_24h_pct": None,
                f"sym.{self.namespace}.oi_pctl_30d": None,
                f"sym.{self.namespace}.oi_price_regime": "neutral",
                f"sym.{self.namespace}.elite_account_ls": None,
                f"sym.{self.namespace}.elite_position_ls": None,
            }

        pctls = deriv.get("percentiles_30d")
        pctl_map = pctls if isinstance(pctls, Mapping) else {}
        changes = deriv.get("changes_24h")
        chg_map = changes if isinstance(changes, Mapping) else {}
        changes_1h = deriv.get("changes_1h")
        chg_1h_map = changes_1h if isinstance(changes_1h, Mapping) else {}
        changes_4h = deriv.get("changes_4h")
        chg_4h_map = changes_4h if isinstance(changes_4h, Mapping) else {}

        oi = _parse_float(deriv.get("open_interest"))
        oi_delta = _parse_float(chg_map.get("open_interest"))
        oi_change_pct: float | None = None
        if oi is not None and oi_delta is not None:
            prev_oi = oi - oi_delta
            if abs(prev_oi) > 1e-12:
                oi_change_pct = (oi_delta / prev_oi) * 100.0

        oi_chg_1h = _parse_float(chg_1h_map.get("open_interest_pct"))
        oi_chg_4h = _parse_float(chg_4h_map.get("open_interest_pct"))
        oi_hist = bundle.derivative_series.get("open_interest")
        if oi_hist is not None and bundle.as_of_ms > 0:
            ts_arr, val_arr = oi_hist
            if oi_chg_1h is None:
                oi_chg_1h = self._oi_pct_change(ts_arr, val_arr, bundle.as_of_ms, 3_600_000)
            if oi_chg_4h is None:
                oi_chg_4h = self._oi_pct_change(ts_arr, val_arr, bundle.as_of_ms, 4 * 3_600_000)

        # 用 1h（或 4h）价格变化结合 OI 变化识别真突破 vs 踩踏假突破。
        price_chg: float | None = None
        ref_frame = bundle.frame("1h") or bundle.frame("15m") or bundle.frame("4h")
        if ref_frame is not None and len(ref_frame) >= 2:
            prev_c = float(ref_frame.close[-2])
            if prev_c > 1e-12:
                price_chg = (float(ref_frame.close[-1]) - prev_c) / prev_c

        return {
            f"sym.{self.namespace}.funding_rate": _parse_float(deriv.get("funding_rate")),
            f"sym.{self.namespace}.funding_pctl_30d": _parse_float(pctl_map.get("funding_rate")),
            f"sym.{self.namespace}.open_interest": oi,
            f"sym.{self.namespace}.oi_change_1h_pct": oi_chg_1h,
            f"sym.{self.namespace}.oi_change_4h_pct": oi_chg_4h,
            f"sym.{self.namespace}.oi_change_24h_pct": oi_change_pct,
            f"sym.{self.namespace}.oi_pctl_30d": _parse_float(pctl_map.get("open_interest")),
            f"sym.{self.namespace}.oi_price_regime": self._classify_oi_price(
                price_chg, oi_chg_1h if oi_chg_1h is not None else oi_chg_4h
            ),
            f"sym.{self.namespace}.elite_account_ls": _parse_float(deriv.get("elite_account_ls")),
            f"sym.{self.namespace}.elite_position_ls": _parse_float(deriv.get("elite_position_ls")),
        }

    def compute_series(
        self, bundle: DataBundle, base_timeframe: str = "1h"
    ) -> dict[str, NDArray[np.float64]]:
        """严格按时间戳将 ``bundle.derivative_series`` 因果对齐到 ``base_timeframe``。

        禁止回退到最新截面 ``self.compute(bundle)`` 广播覆盖历史序列，避免未来函数泄露。
        """
        base = bundle.frame(base_timeframe)
        if base is None or base.is_empty:
            return {}
        from astra_trade.backend.modules.market.engine.features.bundle import timeframe_ms

        n = len(base)
        step = timeframe_ms(base.timeframe) or 3_600_000
        base_close_ms = base.open_time_ms + step
        out: dict[str, NDArray[np.float64]] = {}
        series_fields = (
            "funding_rate",
            "funding_pctl_30d",
            "open_interest",
            "oi_change_1h_pct",
            "oi_change_4h_pct",
            "oi_change_24h_pct",
            "oi_pctl_30d",
            "elite_account_ls",
            "elite_position_ls",
        )
        oi_hist = bundle.derivative_series.get("open_interest")

        for short in series_fields:
            key = f"sym.{self.namespace}.{short}"
            hist = bundle.derivative_series.get(short)
            if hist is not None and hist[0].shape[0] > 0:
                ts_arr, val_arr = hist
                idx = np.searchsorted(ts_arr, base_close_ms, side="right") - 1
                arr = np.full(n, np.nan, dtype=np.float64)
                valid = idx >= 0
                arr[valid] = val_arr[idx[valid]]
                out[key] = arr
            elif short in {"oi_change_1h_pct", "oi_change_4h_pct", "oi_change_24h_pct"}:
                if oi_hist is not None and oi_hist[0].shape[0] >= 2:
                    lookback_ms = (
                        3_600_000
                        if short == "oi_change_1h_pct"
                        else 4 * 3_600_000
                        if short == "oi_change_4h_pct"
                        else 24 * 3_600_000
                    )
                    ts_arr, val_arr = oi_hist
                    cur_idx = np.searchsorted(ts_arr, base_close_ms, side="right") - 1
                    prev_idx = (
                        np.searchsorted(ts_arr, base_close_ms - lookback_ms, side="right") - 1
                    )
                    arr = np.full(n, np.nan, dtype=np.float64)
                    valid = (cur_idx >= 0) & (prev_idx >= 0)
                    prev_v = np.where(valid, val_arr[np.maximum(prev_idx, 0)], np.nan)
                    cur_v = np.where(valid, val_arr[np.maximum(cur_idx, 0)], np.nan)
                    ok = valid & np.isfinite(prev_v) & np.isfinite(cur_v) & (np.abs(prev_v) > 1e-12)
                    arr[ok] = (cur_v[ok] - prev_v[ok]) / prev_v[ok] * 100.0
                    out[key] = arr
                else:
                    out[key] = np.full(n, np.nan, dtype=np.float64)
            else:
                out[key] = np.full(n, np.nan, dtype=np.float64)

        # 因果价仓四象限数值编码：1=long_build, 2=short_cover, -1=short_build, -2=long_unwind, 0=neutral。
        regime_arr = np.full(n, np.nan, dtype=np.float64)
        oi_1h = out[f"sym.{self.namespace}.oi_change_1h_pct"]
        oi_4h = out[f"sym.{self.namespace}.oi_change_4h_pct"]
        if n >= 2 and (np.any(np.isfinite(oi_1h)) or np.any(np.isfinite(oi_4h))):
            price_chg = np.full(n, np.nan, dtype=np.float64)
            prev_c = base.close[:-1]
            valid_p = np.isfinite(prev_c) & np.isfinite(base.close[1:]) & (prev_c > 1e-12)
            price_chg[1:] = np.where(
                valid_p, (base.close[1:] - prev_c) / np.where(valid_p, prev_c, 1.0), np.nan
            )
            regime_map = {
                "neutral": 0.0,
                "long_build": 1.0,
                "short_cover": 2.0,
                "short_build": -1.0,
                "long_unwind": -2.0,
            }
            for i in range(n):
                oi_val = (
                    float(oi_1h[i])
                    if np.isfinite(oi_1h[i])
                    else (float(oi_4h[i]) if np.isfinite(oi_4h[i]) else None)
                )
                p_val = float(price_chg[i]) if np.isfinite(price_chg[i]) else None
                if p_val is not None and oi_val is not None:
                    regime_arr[i] = regime_map[self._classify_oi_price(p_val, oi_val)]
        out[f"sym.{self.namespace}.oi_price_regime"] = regime_arr
        return out


__all__ = ["CryptoDerivativeProvider"]
