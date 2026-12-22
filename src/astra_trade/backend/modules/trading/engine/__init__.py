"""策略调度引擎。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.engine.dispatcher import (
        StrategyEngine as StrategyEngine,
    )
    from astra_trade.backend.modules.trading.engine.engine import TradingEngine as TradingEngine
    from astra_trade.backend.modules.trading.engine.protocols import MarketData as MarketData

_EXPORT_MODULES: dict[str, str] = {
    "MarketData": "astra_trade.backend.modules.trading.engine.protocols",
    "StrategyEngine": "astra_trade.backend.modules.trading.engine.dispatcher",
    "TradingEngine": "astra_trade.backend.modules.trading.engine.engine",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "MarketData",
    "StrategyEngine",
    "TradingEngine",
]
