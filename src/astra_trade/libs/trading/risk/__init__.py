"""风控模块：配置、检查链、强制止损与全局停止。"""

from astra_trade.libs.domain.risk import (
    ProtectionSource,
    ProtectionStatus,
    RiskConfig,
    RiskConfigError,
    RiskDecision,
    RiskRecordType,
    StopProtection,
    TakeProfitMode,
)
from astra_trade.libs.trading.risk.helpers import stop_distance_for_config
from astra_trade.libs.trading.risk.manager import RiskManager
from astra_trade.libs.trading.risk.ports import PriceProvider
from astra_trade.libs.trading.risk.stop_loss_monitor import StopLossMonitor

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
