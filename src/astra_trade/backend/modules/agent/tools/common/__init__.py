"""跨进程共享的工具定义与注册表包。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.tools.common.definition import (
        ToolDefinition as ToolDefinition,
    )
    from astra_trade.backend.modules.agent.tools.common.definition import ToolError as ToolError
    from astra_trade.backend.modules.agent.tools.common.definition import ToolHandler as ToolHandler
    from astra_trade.backend.modules.agent.tools.common.registry import ToolRegistry as ToolRegistry

_EXPORT_MODULES: dict[str, str] = {
    "ToolDefinition": "astra_trade.backend.modules.agent.tools.common.definition",
    "ToolError": "astra_trade.backend.modules.agent.tools.common.definition",
    "ToolHandler": "astra_trade.backend.modules.agent.tools.common.definition",
    "ToolRegistry": "astra_trade.backend.modules.agent.tools.common.registry",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ToolDefinition",
    "ToolError",
    "ToolHandler",
    "ToolRegistry",
]
