"""交易所模块 API 门面：导出标准静态路由。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.api.accounts import router as accounts_router
    from astra_trade.backend.modules.exchange.api.exchanges import router as exchanges_router
    from astra_trade.backend.modules.exchange.api.leverage import router as leverage_router

_EXPORT_MODULES: dict[str, tuple[str, str]] = {
    "accounts_router": ("astra_trade.backend.modules.exchange.api.accounts", "router"),
    "exchanges_router": ("astra_trade.backend.modules.exchange.api.exchanges", "router"),
    "leverage_router": ("astra_trade.backend.modules.exchange.api.leverage", "router"),
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    entry = _EXPORT_MODULES.get(name)
    if entry is None:
        raise AttributeError(name)
    module_name, attr_name = entry
    return getattr(importlib.import_module(module_name), attr_name)


__all__ = [
    "accounts_router",
    "exchanges_router",
    "leverage_router",
]
