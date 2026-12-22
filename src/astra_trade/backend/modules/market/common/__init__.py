"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.market.common.cache import TTLCache as TTLCache
    from astra_trade.backend.modules.market.common.freshness import (
        MarketFreshnessGuard as MarketFreshnessGuard,
    )
    from astra_trade.backend.modules.market.common.periods import PERIOD_MS as PERIOD_MS
    from astra_trade.backend.modules.market.common.periods import period_ms as period_ms
    from astra_trade.backend.modules.market.common.store import KlineStore as KlineStore

_EXPORT_MODULES: dict[str, str] = {
    "KlineStore": "astra_trade.backend.modules.market.common.store",
    "MarketFreshnessGuard": "astra_trade.backend.modules.market.common.freshness",
    "PERIOD_MS": "astra_trade.backend.modules.market.common.periods",
    "TTLCache": "astra_trade.backend.modules.market.common.cache",
    "period_ms": "astra_trade.backend.modules.market.common.periods",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "PERIOD_MS",
    "KlineStore",
    "MarketFreshnessGuard",
    "TTLCache",
    "period_ms",
]
