"""可插拔行情特征与开源因子库引擎。"""

from astra_trade.backend.modules.market.engine.features.bundle import (
    BarFrame,
    DataBundle,
    align_series_to_base,
    normalize_timeframe,
    timeframe_ms,
)
from astra_trade.backend.modules.market.engine.features.profile import (
    DEFAULT_SCAN_PROFILE,
    SCAN_PROFILES,
    ScanProfile,
    ScanProfileName,
    resolve_scan_profile,
)
from astra_trade.backend.modules.market.engine.features.providers import (
    RANGE_LOOKBACK_BY_TF,
    BenchmarkFeatureProvider,
    CryptoDerivativeProvider,
    PriceZone,
    StructureFeatureProvider,
    SwingPoint,
    TaLibFeatureProvider,
    compute_structure_snapshots,
)
from astra_trade.backend.modules.market.engine.features.regime import MarketRegime, classify_regime
from astra_trade.backend.modules.market.engine.features.registry import (
    FeatureProvider,
    FeatureRegistry,
)
from astra_trade.backend.modules.market.engine.features.vector import (
    FeatureDType,
    FeatureSpec,
    FeatureVector,
)


def build_default_feature_registry(*, load_optional: bool = True) -> FeatureRegistry:
    """构建默认特征注册中心（内置 TA-Lib、结构、加密衍生品与大盘基准插件，可选加载扩展因子库）。"""
    registry = FeatureRegistry(
        providers=[
            TaLibFeatureProvider(),
            StructureFeatureProvider(),
            CryptoDerivativeProvider(),
            BenchmarkFeatureProvider(),
        ]
    )
    if load_optional:
        registry.load_optional_providers()
    return registry


__all__ = [
    "DEFAULT_SCAN_PROFILE",
    "RANGE_LOOKBACK_BY_TF",
    "SCAN_PROFILES",
    "BarFrame",
    "BenchmarkFeatureProvider",
    "CryptoDerivativeProvider",
    "DataBundle",
    "FeatureDType",
    "FeatureProvider",
    "FeatureRegistry",
    "FeatureSpec",
    "FeatureVector",
    "MarketRegime",
    "PriceZone",
    "ScanProfile",
    "ScanProfileName",
    "StructureFeatureProvider",
    "SwingPoint",
    "TaLibFeatureProvider",
    "align_series_to_base",
    "build_default_feature_registry",
    "classify_regime",
    "compute_structure_snapshots",
    "normalize_timeframe",
    "resolve_scan_profile",
    "timeframe_ms",
]
