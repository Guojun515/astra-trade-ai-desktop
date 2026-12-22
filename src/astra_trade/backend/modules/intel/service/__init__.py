"""舆情服务包。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.intel.service.intel_service import IntelRuntime as IntelRuntime
    from astra_trade.backend.modules.intel.service.sentiment_source_service import (
        list_sentiment_sources as list_sentiment_sources,
    )
    from astra_trade.backend.modules.intel.service.sentiment_source_service import (
        save_sentiment_source as save_sentiment_source,
    )

_EXPORT_MODULES: dict[str, str] = {
    "IntelRuntime": "astra_trade.backend.modules.intel.service.intel_service",
    "list_sentiment_sources": (
        "astra_trade.backend.modules.intel.service.sentiment_source_service"
    ),
    "save_sentiment_source": ("astra_trade.backend.modules.intel.service.sentiment_source_service"),
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "IntelRuntime",
    "list_sentiment_sources",
    "save_sentiment_source",
]
