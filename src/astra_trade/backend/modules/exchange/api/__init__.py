"""交易所模块 API 门面：导出各资源网关路由工厂。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.api.accounts import (
        build_accounts_router as build_accounts_router,
    )
    from astra_trade.backend.modules.exchange.api.exchanges import (
        build_exchanges_router as build_exchanges_router,
    )
    from astra_trade.backend.modules.exchange.api.leverage import (
        build_leverage_router as build_leverage_router,
    )

_EXPORT_MODULES: dict[str, str] = {
    "build_accounts_router": "astra_trade.backend.modules.exchange.api.accounts",
    "build_exchanges_router": "astra_trade.backend.modules.exchange.api.exchanges",
    "build_leverage_router": "astra_trade.backend.modules.exchange.api.leverage",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "build_accounts_router",
    "build_exchanges_router",
    "build_leverage_router",
]
