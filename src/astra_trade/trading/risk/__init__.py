"""风控模块：配置、检查链、强制止损与全局停止。"""

from astra_trade.trading.risk.config import (
    ProtectionSource,
    ProtectionStatus,
    RiskConfig,
    RiskConfigError,
    RiskDecision,
    RiskRecordType,
    StopProtection,
    TakeProfitMode,
)
from astra_trade.trading.risk.manager import (
    PriceProvider,
    RiskManager,
    StopLossMonitor,
    stop_distance_for_config,
)

__all__ = [
    "PriceProvider",
    "ProtectionSource",
    "ProtectionStatus",
    "RiskConfig",
    "RiskConfigError",
    "RiskDecision",
    "RiskManager",
    "RiskRecordType",
    "StopLossMonitor",
    "StopProtection",
    "TakeProfitMode",
    "stop_distance_for_config",
]
