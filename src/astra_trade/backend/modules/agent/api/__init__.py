"""Agent 模块 API 门面：导出标准静态路由。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.api.auto import router as auto_router
    from astra_trade.backend.modules.agent.api.chat import router as chat_router
    from astra_trade.backend.modules.agent.api.gates import router as gates_router
    from astra_trade.backend.modules.agent.api.prompts import router as prompts_router
    from astra_trade.backend.modules.agent.api.reports import router as reports_router
    from astra_trade.backend.modules.agent.api.tools import router as tools_router

_EXPORT_MODULES: dict[str, tuple[str, str]] = {
    "auto_router": ("astra_trade.backend.modules.agent.api.auto", "router"),
    "chat_router": ("astra_trade.backend.modules.agent.api.chat", "router"),
    "gates_router": ("astra_trade.backend.modules.agent.api.gates", "router"),
    "prompts_router": ("astra_trade.backend.modules.agent.api.prompts", "router"),
    "reports_router": ("astra_trade.backend.modules.agent.api.reports", "router"),
    "tools_router": ("astra_trade.backend.modules.agent.api.tools", "router"),
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    entry = _EXPORT_MODULES.get(name)
    if entry is None:
        raise AttributeError(name)
    module_name, attr_name = entry
    return getattr(importlib.import_module(module_name), attr_name)


__all__ = [
    "auto_router",
    "chat_router",
    "gates_router",
    "prompts_router",
    "reports_router",
    "tools_router",
]
