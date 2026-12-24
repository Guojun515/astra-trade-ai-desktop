"""Agent 模块 API 门面：导出各网关路由工厂。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.api.auto import (
        build_auto_gateway_router as build_auto_gateway_router,
    )
    from astra_trade.backend.modules.agent.api.chat import build_chat_router as build_chat_router
    from astra_trade.backend.modules.agent.api.prompts import (
        build_prompts_router as build_prompts_router,
    )
    from astra_trade.backend.modules.agent.api.tools import build_tools_router as build_tools_router

_EXPORT_MODULES: dict[str, str] = {
    "build_auto_gateway_router": "astra_trade.backend.modules.agent.api.auto",
    "build_chat_router": "astra_trade.backend.modules.agent.api.chat",
    "build_prompts_router": "astra_trade.backend.modules.agent.api.prompts",
    "build_tools_router": "astra_trade.backend.modules.agent.api.tools",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "build_auto_gateway_router",
    "build_chat_router",
    "build_prompts_router",
    "build_tools_router",
]
