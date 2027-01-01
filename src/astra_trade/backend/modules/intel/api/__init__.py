"""舆情模块 API 门面：导出标准静态路由。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.intel.api.news import router as news_router
    from astra_trade.backend.modules.intel.api.sentiment import router as sentiment_router
    from astra_trade.backend.modules.intel.api.sources import router as sources_router

_EXPORT_MODULES: dict[str, tuple[str, str]] = {
    "news_router": ("astra_trade.backend.modules.intel.api.news", "router"),
    "sentiment_router": ("astra_trade.backend.modules.intel.api.sentiment", "router"),
    "sources_router": ("astra_trade.backend.modules.intel.api.sources", "router"),
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    entry = _EXPORT_MODULES.get(name)
    if entry is None:
        raise AttributeError(name)
    module_name, attr_name = entry
    return getattr(importlib.import_module(module_name), attr_name)


__all__ = [
    "news_router",
    "sentiment_router",
    "sources_router",
]
