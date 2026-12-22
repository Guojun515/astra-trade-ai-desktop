"""系统模块 API 门面：导出各资源网关路由工厂。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.system.api.health import (
        build_health_router as build_health_router,
    )
    from astra_trade.backend.modules.system.api.processes import (
        build_processes_router as build_processes_router,
    )
    from astra_trade.backend.modules.system.api.settings import (
        build_settings_router as build_settings_router,
    )
    from astra_trade.backend.modules.system.api.system import (
        build_system_router as build_system_router,
    )
    from astra_trade.backend.modules.system.api.websocket import (
        build_status_ws_router as build_status_ws_router,
    )

_EXPORT_MODULES: dict[str, str] = {
    "build_health_router": "astra_trade.backend.modules.system.api.health",
    "build_processes_router": "astra_trade.backend.modules.system.api.processes",
    "build_settings_router": "astra_trade.backend.modules.system.api.settings",
    "build_system_router": "astra_trade.backend.modules.system.api.system",
    "build_status_ws_router": "astra_trade.backend.modules.system.api.websocket",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "build_health_router",
    "build_processes_router",
    "build_settings_router",
    "build_status_ws_router",
    "build_system_router",
]
