"""Module entity exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.models.entity.risk import (
        RiskConfigRow as RiskConfigRow,
    )
    from astra_trade.backend.modules.trading.models.entity.risk import RiskRecord as RiskRecord
    from astra_trade.backend.modules.trading.models.entity.risk import (
        RiskSymbolOverride as RiskSymbolOverride,
    )
    from astra_trade.backend.modules.trading.models.entity.risk import (
        TradingProfileRow as TradingProfileRow,
    )
    from astra_trade.backend.modules.trading.models.entity.strategy import (
        StrategyDirectConfig as StrategyDirectConfig,
    )
    from astra_trade.backend.modules.trading.models.entity.strategy import (
        StrategyExecution as StrategyExecution,
    )
    from astra_trade.backend.modules.trading.models.entity.strategy import (
        StrategyGridConfig as StrategyGridConfig,
    )
    from astra_trade.backend.modules.trading.models.entity.strategy import (
        StrategyInfo as StrategyInfo,
    )
    from astra_trade.backend.modules.trading.models.entity.trading import (
        TradeAccountSnapshot as TradeAccountSnapshot,
    )
    from astra_trade.backend.modules.trading.models.entity.trading import TradeEvent as TradeEvent
    from astra_trade.backend.modules.trading.models.entity.trading import TradeFill as TradeFill
    from astra_trade.backend.modules.trading.models.entity.trading import TradeOrder as TradeOrder
    from astra_trade.backend.modules.trading.models.entity.trading import (
        TradePosition as TradePosition,
    )

_EXPORT_MODULES: dict[str, str] = {
    "RiskConfigRow": "astra_trade.backend.modules.trading.models.entity.risk",
    "RiskRecord": "astra_trade.backend.modules.trading.models.entity.risk",
    "RiskSymbolOverride": "astra_trade.backend.modules.trading.models.entity.risk",
    "TradingProfileRow": "astra_trade.backend.modules.trading.models.entity.risk",
    "StrategyDirectConfig": "astra_trade.backend.modules.trading.models.entity.strategy",
    "StrategyExecution": "astra_trade.backend.modules.trading.models.entity.strategy",
    "StrategyGridConfig": "astra_trade.backend.modules.trading.models.entity.strategy",
    "StrategyInfo": "astra_trade.backend.modules.trading.models.entity.strategy",
    "TradeAccountSnapshot": "astra_trade.backend.modules.trading.models.entity.trading",
    "TradeEvent": "astra_trade.backend.modules.trading.models.entity.trading",
    "TradeFill": "astra_trade.backend.modules.trading.models.entity.trading",
    "TradeOrder": "astra_trade.backend.modules.trading.models.entity.trading",
    "TradePosition": "astra_trade.backend.modules.trading.models.entity.trading",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "RiskConfigRow",
    "RiskRecord",
    "RiskSymbolOverride",
    "TradingProfileRow",
    "StrategyDirectConfig",
    "StrategyExecution",
    "StrategyGridConfig",
    "StrategyInfo",
    "TradeAccountSnapshot",
    "TradeEvent",
    "TradeFill",
    "TradeOrder",
    "TradePosition",
]
