"""交易模块 API 门面：导出标准静态路由。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.api.dashboard import router as dashboard_router
    from astra_trade.backend.modules.trading.api.orders import router as orders_router
    from astra_trade.backend.modules.trading.api.risk import router as risk_router
    from astra_trade.backend.modules.trading.api.strategies import router as strategies_router

_EXPORT_MODULES: dict[str, tuple[str, str]] = {
    "dashboard_router": ("astra_trade.backend.modules.trading.api.dashboard", "router"),
    "orders_router": ("astra_trade.backend.modules.trading.api.orders", "router"),
    "risk_router": ("astra_trade.backend.modules.trading.api.risk", "router"),
    "strategies_router": ("astra_trade.backend.modules.trading.api.strategies", "router"),
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    entry = _EXPORT_MODULES.get(name)
    if entry is None:
        raise AttributeError(name)
    module_name, attr_name = entry
    return getattr(importlib.import_module(module_name), attr_name)


__all__ = [
    "dashboard_router",
    "orders_router",
    "risk_router",
    "strategies_router",
]
