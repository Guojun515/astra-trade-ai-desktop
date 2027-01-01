"""行情模块 API 门面：导出标准静态路由。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.market.api.derivatives import router as derivatives_router
    from astra_trade.backend.modules.market.api.quotes import router as quotes_router
    from astra_trade.backend.modules.market.api.tickers import router as tickers_router
    from astra_trade.backend.modules.market.api.websocket import router as market_ws_router

_EXPORT_MODULES: dict[str, tuple[str, str]] = {
    "derivatives_router": ("astra_trade.backend.modules.market.api.derivatives", "router"),
    "market_ws_router": ("astra_trade.backend.modules.market.api.websocket", "router"),
    "quotes_router": ("astra_trade.backend.modules.market.api.quotes", "router"),
    "tickers_router": ("astra_trade.backend.modules.market.api.tickers", "router"),
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    entry = _EXPORT_MODULES.get(name)
    if entry is None:
        raise AttributeError(name)
    module_name, attr_name = entry
    return getattr(importlib.import_module(module_name), attr_name)


__all__ = [
    "derivatives_router",
    "market_ws_router",
    "quotes_router",
    "tickers_router",
]
