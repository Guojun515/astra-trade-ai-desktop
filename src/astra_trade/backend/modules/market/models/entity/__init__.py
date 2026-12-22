"""Module entity exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.market.models.entity.market import (
        MarketDerivativeMetric as MarketDerivativeMetric,
    )
    from astra_trade.backend.modules.market.models.entity.market import MarketKline as MarketKline

_EXPORT_MODULES: dict[str, str] = {
    "MarketDerivativeMetric": "astra_trade.backend.modules.market.models.entity.market",
    "MarketKline": "astra_trade.backend.modules.market.models.entity.market",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "MarketDerivativeMetric",
    "MarketKline",
]
