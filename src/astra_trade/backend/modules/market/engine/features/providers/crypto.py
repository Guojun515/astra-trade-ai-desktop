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
    """基于 ``DerivativeRepository.summarize_symbol`` 的加密衍生品情绪因子插件。"""

    namespace: str = "crypto"
    version: str = "1.0.0"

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

    def compute(self, bundle: DataBundle) -> dict[str, Any]:
        """从 ``bundle.derivatives`` 提取规范化衍生品因子。"""
        deriv = bundle.derivatives
        if not isinstance(deriv, Mapping) or not deriv:
            return {
                f"sym.{self.namespace}.funding_rate": None,
                f"sym.{self.namespace}.funding_pctl_30d": None,
                f"sym.{self.namespace}.open_interest": None,
                f"sym.{self.namespace}.oi_change_24h_pct": None,
                f"sym.{self.namespace}.oi_pctl_30d": None,
                f"sym.{self.namespace}.elite_account_ls": None,
                f"sym.{self.namespace}.elite_position_ls": None,
            }

        pctls = deriv.get("percentiles_30d")
        pctl_map = pctls if isinstance(pctls, Mapping) else {}
        changes = deriv.get("changes_24h")
        chg_map = changes if isinstance(changes, Mapping) else {}

        oi = _parse_float(deriv.get("open_interest"))
        oi_delta = _parse_float(chg_map.get("open_interest"))
        oi_change_pct: float | None = None
        if oi is not None and oi_delta is not None:
            prev_oi = oi - oi_delta
            if abs(prev_oi) > 1e-12:
                oi_change_pct = (oi_delta / prev_oi) * 100.0

        return {
            f"sym.{self.namespace}.funding_rate": _parse_float(deriv.get("funding_rate")),
            f"sym.{self.namespace}.funding_pctl_30d": _parse_float(pctl_map.get("funding_rate")),
            f"sym.{self.namespace}.open_interest": oi,
            f"sym.{self.namespace}.oi_change_24h_pct": oi_change_pct,
            f"sym.{self.namespace}.oi_pctl_30d": _parse_float(pctl_map.get("open_interest")),
            f"sym.{self.namespace}.elite_account_ls": _parse_float(deriv.get("elite_account_ls")),
            f"sym.{self.namespace}.elite_position_ls": _parse_float(deriv.get("elite_position_ls")),
        }

    def compute_series(
        self, bundle: DataBundle, base_timeframe: str = "1h"
    ) -> dict[str, NDArray[np.float64]]:
        """在无历史衍生品序列时返回常量/NaN 对齐数组，保持接口统一。"""
        base = bundle.frame(base_timeframe)
        if base is None or base.is_empty:
            return {}
        n = len(base)
        current = self.compute(bundle)
        out: dict[str, NDArray[np.float64]] = {}
        for key, val in current.items():
            fill = float(val) if val is not None else np.nan
            out[key] = np.full(n, fill, dtype=np.float64)
        return out


__all__ = ["CryptoDerivativeProvider"]
