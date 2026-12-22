"""舆情模块 API 门面：导出各资源网关路由工厂。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.intel.api.news import (
        build_news_router as build_news_router,
    )
    from astra_trade.backend.modules.intel.api.sentiment import (
        build_sentiment_router as build_sentiment_router,
    )
    from astra_trade.backend.modules.intel.api.sources import (
        build_sources_router as build_sources_router,
    )

_EXPORT_MODULES: dict[str, str] = {
    "build_news_router": "astra_trade.backend.modules.intel.api.news",
    "build_sentiment_router": "astra_trade.backend.modules.intel.api.sentiment",
    "build_sources_router": "astra_trade.backend.modules.intel.api.sources",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "build_news_router",
    "build_sentiment_router",
    "build_sources_router",
]
