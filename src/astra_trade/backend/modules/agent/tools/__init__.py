"""Tool center package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.tools.builtin import (
        ChatToolDeps as ChatToolDeps,
    )
    from astra_trade.backend.modules.agent.tools.builtin import (
        build_tool_registry as build_tool_registry,
    )

_EXPORT_MODULES: dict[str, str] = {
    "ChatToolDeps": "astra_trade.backend.modules.agent.tools.builtin",
    "build_tool_registry": "astra_trade.backend.modules.agent.tools.builtin",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ChatToolDeps",
    "build_tool_registry",
]
