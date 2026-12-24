"""外部工具适配器工厂注册表（P2 一等支持 MCP，P3 按需扩展 HTTP）。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from astra_trade.backend.modules.agent.tools.adapters.base import ToolSourceAdapter

AdapterFactory = Callable[[dict[str, Any]], ToolSourceAdapter]


class ToolAdapterRegistry:
    """按 ``kind``（如 ``mcp`` / ``http``）注册并构建工具源适配器。"""

    def __init__(self) -> None:
        """创建空注册表。"""
        self._factories: dict[str, AdapterFactory] = {}

    def register(self, kind: str, factory: AdapterFactory) -> None:
        """注册指定类型的适配器工厂。"""
        self._factories[kind.strip().lower()] = factory

    def supported_kinds(self) -> list[str]:
        """返回已支持的外部工具源类型列表。"""
        return sorted(self._factories.keys())

    def create(self, kind: str, config: dict[str, Any]) -> ToolSourceAdapter:
        """实例化适配器。"""
        key = kind.strip().lower()
        factory = self._factories.get(key)
        if factory is None:
            raise ValueError(f"不支持的外部工具源类型: {kind}")
        return factory(config)


__all__ = ["AdapterFactory", "ToolAdapterRegistry"]
