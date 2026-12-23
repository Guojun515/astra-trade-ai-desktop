"""交易模块 API 门面：导出各资源路由工厂。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.api.dashboard import (
        build_dashboard_router as build_dashboard_router,
    )
    from astra_trade.backend.modules.trading.api.orders import (
        build_orders_router as build_orders_router,
    )
    from astra_trade.backend.modules.trading.api.risk import (
        build_risk_router as build_risk_router,
    )
    from astra_trade.backend.modules.trading.api.strategies import (
        build_strategies_router as build_strategies_router,
    )

_EXPORT_MODULES: dict[str, str] = {
    "build_dashboard_router": "astra_trade.backend.modules.trading.api.dashboard",
    "build_orders_router": "astra_trade.backend.modules.trading.api.orders",
    "build_risk_router": "astra_trade.backend.modules.trading.api.risk",
    "build_strategies_router": "astra_trade.backend.modules.trading.api.strategies",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "build_dashboard_router",
    "build_orders_router",
    "build_risk_router",
    "build_strategies_router",
]
