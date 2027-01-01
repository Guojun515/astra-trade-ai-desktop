"""模型服务模块 API 门面：导出标准静态路由。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.llm.api.config import router as config_router
    from astra_trade.backend.modules.llm.api.logs import router as logs_router
    from astra_trade.backend.modules.llm.api.models import router as models_router
    from astra_trade.backend.modules.llm.api.providers import router as providers_router
    from astra_trade.backend.modules.llm.api.tasks import router as tasks_router

_EXPORT_MODULES: dict[str, tuple[str, str]] = {
    "config_router": ("astra_trade.backend.modules.llm.api.config", "router"),
    "logs_router": ("astra_trade.backend.modules.llm.api.logs", "router"),
    "models_router": ("astra_trade.backend.modules.llm.api.models", "router"),
    "providers_router": ("astra_trade.backend.modules.llm.api.providers", "router"),
    "tasks_router": ("astra_trade.backend.modules.llm.api.tasks", "router"),
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    entry = _EXPORT_MODULES.get(name)
    if entry is None:
        raise AttributeError(name)
    module_name, attr_name = entry
    return getattr(importlib.import_module(module_name), attr_name)


__all__ = [
    "config_router",
    "logs_router",
    "models_router",
    "providers_router",
    "tasks_router",
]
