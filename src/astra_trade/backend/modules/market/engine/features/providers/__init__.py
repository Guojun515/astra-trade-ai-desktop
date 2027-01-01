"""内置因子插件包。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.market.engine.features.providers.benchmark import (
        BenchmarkFeatureProvider as BenchmarkFeatureProvider,
    )
    from astra_trade.backend.modules.market.engine.features.providers.crypto import (
        CryptoDerivativeProvider as CryptoDerivativeProvider,
    )
    from astra_trade.backend.modules.market.engine.features.providers.structure import (
        PriceZone as PriceZone,
    )
    from astra_trade.backend.modules.market.engine.features.providers.structure import (
        StructureFeatureProvider as StructureFeatureProvider,
    )
    from astra_trade.backend.modules.market.engine.features.providers.structure import (
        SwingPoint as SwingPoint,
    )
    from astra_trade.backend.modules.market.engine.features.providers.structure import (
        compute_structure_snapshots as compute_structure_snapshots,
    )
    from astra_trade.backend.modules.market.engine.features.providers.structure import (
        find_confirmed_swings as find_confirmed_swings,
    )
    from astra_trade.backend.modules.market.engine.features.providers.talib_provider import (
        RANGE_LOOKBACK_BY_TF as RANGE_LOOKBACK_BY_TF,
    )
    from astra_trade.backend.modules.market.engine.features.providers.talib_provider import (
        TaLibFeatureProvider as TaLibFeatureProvider,
    )

_EXPORT_MODULES: dict[str, str] = {
    "BenchmarkFeatureProvider": "astra_trade.backend.modules.market.engine.features.providers.benchmark",
    "CryptoDerivativeProvider": "astra_trade.backend.modules.market.engine.features.providers.crypto",
    "PriceZone": "astra_trade.backend.modules.market.engine.features.providers.structure",
    "RANGE_LOOKBACK_BY_TF": "astra_trade.backend.modules.market.engine.features.providers.talib_provider",
    "StructureFeatureProvider": "astra_trade.backend.modules.market.engine.features.providers.structure",
    "SwingPoint": "astra_trade.backend.modules.market.engine.features.providers.structure",
    "TaLibFeatureProvider": "astra_trade.backend.modules.market.engine.features.providers.talib_provider",
    "compute_structure_snapshots": "astra_trade.backend.modules.market.engine.features.providers.structure",
    "find_confirmed_swings": "astra_trade.backend.modules.market.engine.features.providers.structure",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "RANGE_LOOKBACK_BY_TF",
    "BenchmarkFeatureProvider",
    "CryptoDerivativeProvider",
    "PriceZone",
    "StructureFeatureProvider",
    "SwingPoint",
    "TaLibFeatureProvider",
    "compute_structure_snapshots",
    "find_confirmed_swings",
]
