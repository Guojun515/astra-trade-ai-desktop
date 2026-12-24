"""行情模块 API 门面：导出各资源网关路由工厂。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.market.api.derivatives import (
        build_derivatives_router as build_derivatives_router,
    )
    from astra_trade.backend.modules.market.api.quotes import (
        build_quotes_router as build_quotes_router,
    )
    from astra_trade.backend.modules.market.api.tickers import (
        build_tickers_router as build_tickers_router,
    )
    from astra_trade.backend.modules.market.api.websocket import (
        build_market_ws_router as build_market_ws_router,
    )

_EXPORT_MODULES: dict[str, str] = {
    "build_derivatives_router": "astra_trade.backend.modules.market.api.derivatives",
    "build_market_ws_router": "astra_trade.backend.modules.market.api.websocket",
    "build_quotes_router": "astra_trade.backend.modules.market.api.quotes",
    "build_tickers_router": "astra_trade.backend.modules.market.api.tickers",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "build_derivatives_router",
    "build_market_ws_router",
    "build_quotes_router",
    "build_tickers_router",
]
