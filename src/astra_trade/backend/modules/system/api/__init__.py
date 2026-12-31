"""系统模块 API 门面：导出各资源网关路由工厂。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.system.api.health import (
        router as health_router,
    )
    from astra_trade.backend.modules.system.api.lifecycle import (
        router as lifecycle_router,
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

_EXPORT_MODULES: dict[str, tuple[str, str]] = {
    "health_router": ("astra_trade.backend.modules.system.api.health", "router"),
    "lifecycle_router": ("astra_trade.backend.modules.system.api.lifecycle", "router"),
    "build_settings_router": (
        "astra_trade.backend.modules.system.api.settings",
        "build_settings_router",
    ),
    "build_system_router": (
        "astra_trade.backend.modules.system.api.system",
        "build_system_router",
    ),
    "build_status_ws_router": (
        "astra_trade.backend.modules.system.api.websocket",
        "build_status_ws_router",
    ),
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    entry = _EXPORT_MODULES.get(name)
    if entry is None:
        raise AttributeError(name)
    module_name, attr_name = entry
    return getattr(importlib.import_module(module_name), attr_name)


__all__ = [
    "build_settings_router",
    "build_status_ws_router",
    "build_system_router",
    "health_router",
    "lifecycle_router",
]
