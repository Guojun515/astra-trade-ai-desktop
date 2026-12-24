"""Module DTO package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.models.dto.exchange import DepthLevel as DepthLevel
    from astra_trade.backend.modules.exchange.models.dto.exchange import Kline as Kline
    from astra_trade.backend.modules.exchange.models.dto.exchange import MarketDepth as MarketDepth
    from astra_trade.backend.modules.exchange.models.dto.exchange import MarketTrade as MarketTrade
    from astra_trade.backend.modules.exchange.models.dto.exchange import SymbolInfo as SymbolInfo
    from astra_trade.backend.modules.exchange.models.dto.exchange import Ticker as Ticker

_EXPORT_MODULES: dict[str, str] = {
    "DepthLevel": "astra_trade.backend.modules.exchange.models.dto.exchange",
    "Kline": "astra_trade.backend.modules.exchange.models.dto.exchange",
    "MarketDepth": "astra_trade.backend.modules.exchange.models.dto.exchange",
    "MarketTrade": "astra_trade.backend.modules.exchange.models.dto.exchange",
    "SymbolInfo": "astra_trade.backend.modules.exchange.models.dto.exchange",
    "Ticker": "astra_trade.backend.modules.exchange.models.dto.exchange",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "DepthLevel",
    "Kline",
    "MarketDepth",
    "MarketTrade",
    "SymbolInfo",
    "Ticker",
]
