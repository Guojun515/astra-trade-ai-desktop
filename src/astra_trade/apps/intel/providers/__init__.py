"""舆情外部数据源适配器包。"""

from __future__ import annotations

from astra_trade.apps.intel.providers.base import (
    BudgetExhaustedError,
    FetchResult,
    RawMetricPoint,
    RawNewsItem,
    SentimentProvider,
)
from astra_trade.apps.intel.providers.fear_greed import AlternativeFngProvider, CmcFngProvider
from astra_trade.apps.intel.providers.rss import RssFeedProvider, parse_feed_xml
from astra_trade.apps.intel.providers.search import FreeSearchService

__all__ = [
    "AlternativeFngProvider",
    "BudgetExhaustedError",
    "CmcFngProvider",
    "FetchResult",
    "FreeSearchService",
    "RawMetricPoint",
    "RawNewsItem",
    "RssFeedProvider",
    "SentimentProvider",
    "parse_feed_xml",
]
