"""通用进程内工具注册表。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from astra_trade.backend.modules.agent.tools.common.definition import ToolDefinition, ToolError


class ToolRegistry:
    """注册并调用进程内工具。"""

    def __init__(self) -> None:
        """初始化空注册表。"""
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        """注册工具；重复注册会被拒绝。"""
        if tool.name in self._tools:
            raise ToolError(f"Tool duplicate registration: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition:
        """获取工具定义。"""
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolError(f"Unknown tool: {name}") from exc

    def definitions(self) -> list[ToolDefinition]:
        """返回已注册的全部工具定义。"""
        return list(self._tools.values())

    def specs(self, *, write: bool | None = None) -> list[dict[str, Any]]:
        """列出模型可读的工具规格。"""
        return [
            tool.spec() for tool in self._tools.values() if write is None or tool.write is write
        ]

    def descriptors(self, *, write: bool | None = None) -> list[dict[str, Any]]:
        """列出包含 ``write`` / ``requires_strategy`` 的完整工具描述。"""
        return [
            tool.descriptor()
            for tool in self._tools.values()
            if write is None or tool.write is write
        ]

    async def call(self, name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """调用工具并返回 JSON 字典。"""
        tool = self.get(name)
        args = dict(arguments or {})
        if tool.requires_strategy and not str(args.get("strategy_id") or "").strip():
            raise ToolError(f"Tool {name} requires strategy_id")
        try:
            return await tool.handler(args)
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"Tool {name} execution failed: {exc}") from exc


__all__ = ["ToolRegistry"]
