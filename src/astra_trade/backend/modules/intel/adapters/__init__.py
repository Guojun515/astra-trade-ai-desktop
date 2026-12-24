"""舆情外部数据源适配器包。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.intel.adapters.base import (
        BudgetExhaustedError as BudgetExhaustedError,
    )
    from astra_trade.backend.modules.intel.adapters.base import FetchResult as FetchResult
    from astra_trade.backend.modules.intel.adapters.base import RawMetricPoint as RawMetricPoint
    from astra_trade.backend.modules.intel.adapters.base import RawNewsItem as RawNewsItem
    from astra_trade.backend.modules.intel.adapters.base import (
        SearchUsageStore as SearchUsageStore,
    )
    from astra_trade.backend.modules.intel.adapters.base import (
        SentimentProvider as SentimentProvider,
    )
    from astra_trade.backend.modules.intel.adapters.fear_greed import (
        AlternativeFngProvider as AlternativeFngProvider,
    )
    from astra_trade.backend.modules.intel.adapters.fear_greed import (
        CmcFngProvider as CmcFngProvider,
    )
    from astra_trade.backend.modules.intel.adapters.rss import RssFeedProvider as RssFeedProvider
    from astra_trade.backend.modules.intel.adapters.rss import parse_feed_xml as parse_feed_xml
    from astra_trade.backend.modules.intel.adapters.search import (
        FreeSearchService as FreeSearchService,
    )

_EXPORT_MODULES: dict[str, str] = {
    "AlternativeFngProvider": "astra_trade.backend.modules.intel.adapters.fear_greed",
    "BudgetExhaustedError": "astra_trade.backend.modules.intel.adapters.base",
    "CmcFngProvider": "astra_trade.backend.modules.intel.adapters.fear_greed",
    "FetchResult": "astra_trade.backend.modules.intel.adapters.base",
    "FreeSearchService": "astra_trade.backend.modules.intel.adapters.search",
    "RawMetricPoint": "astra_trade.backend.modules.intel.adapters.base",
    "RawNewsItem": "astra_trade.backend.modules.intel.adapters.base",
    "RssFeedProvider": "astra_trade.backend.modules.intel.adapters.rss",
    "SearchUsageStore": "astra_trade.backend.modules.intel.adapters.base",
    "SentimentProvider": "astra_trade.backend.modules.intel.adapters.base",
    "parse_feed_xml": "astra_trade.backend.modules.intel.adapters.rss",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AlternativeFngProvider",
    "BudgetExhaustedError",
    "CmcFngProvider",
    "FetchResult",
    "FreeSearchService",
    "RawMetricPoint",
    "RawNewsItem",
    "RssFeedProvider",
    "SearchUsageStore",
    "SentimentProvider",
    "parse_feed_xml",
]
