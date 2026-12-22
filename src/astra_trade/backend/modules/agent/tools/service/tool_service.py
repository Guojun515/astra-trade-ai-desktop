"""进程内工具服务：汇总工具规格、调用与写操作白名单校验。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from astra_trade.backend.modules.agent.common import is_allowed_write_execution
from astra_trade.backend.modules.agent.tools.common import ToolDefinition, ToolError, ToolRegistry


class ToolService:
    """对 :class:`ToolRegistry` 的统一封装，供 Agent 与后续对话模式复用。"""

    def __init__(self, registry: ToolRegistry) -> None:
        """绑定工具注册表。"""
        self._registry = registry

    @property
    def registry(self) -> ToolRegistry:
        """返回底层工具注册表。"""
        return self._registry

    def specs(self, *, write: bool | None = None) -> list[dict[str, Any]]:
        """列出模型可读的工具规格。"""
        return self._registry.specs(write=write)

    def descriptors(self, *, write: bool | None = None) -> list[dict[str, Any]]:
        """列出完整工具描述元数据。"""
        return self._registry.descriptors(write=write)

    def get(self, name: str) -> ToolDefinition:
        """按名称返回工具定义。"""
        return self._registry.get(name)

    async def call(self, name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """调用工具，并在执行前强制执行本地写操作白名单校验。"""
        tool = self._registry.get(name)
        if tool.write and not is_allowed_write_execution(name):
            raise ToolError(f"工具 {name} 未列入 Agent 本地写操作白名单，拒绝执行")
        return await self._registry.call(name, arguments)


__all__ = ["ToolService"]
