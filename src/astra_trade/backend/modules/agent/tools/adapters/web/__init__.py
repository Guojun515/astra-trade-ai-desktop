"""外部网页读取适配器导出门面。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.tools.adapters.web.fetcher import (
        fetch_web_page as fetch_web_page,
    )

_EXPORT_MODULES: dict[str, str] = {
    "fetch_web_page": "astra_trade.backend.modules.agent.tools.adapters.web.fetcher",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = ["fetch_web_page"]
