"""MCP 外部工具适配器导出门面。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.tools.adapters.mcp.client import (
        McpSourceConfig as McpSourceConfig,
    )
    from astra_trade.backend.modules.agent.tools.adapters.mcp.client import (
        McpToolAdapter as McpToolAdapter,
    )
    from astra_trade.backend.modules.agent.tools.adapters.mcp.client import (
        should_reset_grant_policy as should_reset_grant_policy,
    )

_EXPORT_MODULES: dict[str, str] = {
    "McpSourceConfig": "astra_trade.backend.modules.agent.tools.adapters.mcp.client",
    "McpToolAdapter": "astra_trade.backend.modules.agent.tools.adapters.mcp.client",
    "should_reset_grant_policy": "astra_trade.backend.modules.agent.tools.adapters.mcp.client",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = ["McpSourceConfig", "McpToolAdapter", "should_reset_grant_policy"]
