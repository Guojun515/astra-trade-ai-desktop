"""模型服务模块 API 门面：导出各资源网关路由工厂。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.llm.api.config import (
        build_config_router as build_config_router,
    )
    from astra_trade.backend.modules.llm.api.logs import (
        build_logs_router as build_logs_router,
    )
    from astra_trade.backend.modules.llm.api.models import (
        build_models_router as build_models_router,
    )
    from astra_trade.backend.modules.llm.api.providers import (
        build_providers_router as build_providers_router,
    )
    from astra_trade.backend.modules.llm.api.tasks import (
        build_tasks_router as build_tasks_router,
    )

_EXPORT_MODULES: dict[str, str] = {
    "build_config_router": "astra_trade.backend.modules.llm.api.config",
    "build_logs_router": "astra_trade.backend.modules.llm.api.logs",
    "build_models_router": "astra_trade.backend.modules.llm.api.models",
    "build_providers_router": "astra_trade.backend.modules.llm.api.providers",
    "build_tasks_router": "astra_trade.backend.modules.llm.api.tasks",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "build_config_router",
    "build_logs_router",
    "build_models_router",
    "build_providers_router",
    "build_tasks_router",
]
