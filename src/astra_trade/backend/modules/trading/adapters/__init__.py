"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.adapters.base import TradingAdapter as TradingAdapter
    from astra_trade.backend.modules.trading.adapters.ports import PriceProvider as PriceProvider

_EXPORT_MODULES: dict[str, str] = {
    "PriceProvider": "astra_trade.backend.modules.trading.adapters.ports",
    "TradingAdapter": "astra_trade.backend.modules.trading.adapters.base",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "PriceProvider",
    "TradingAdapter",
]
