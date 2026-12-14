"""工具定义 DTO。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from astra_trade.apps.agent.tools.backend import ToolError

ToolHandler = Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """单个 Agent 工具的元数据与处理器。"""

    name: str
    description: str
    handler: ToolHandler
    write: bool = False
    requires_strategy: bool = False
    schema: Mapping[str, Any] | None = None

    def spec(self) -> dict[str, Any]:
        """转换为模型可读的工具规格。"""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.schema or {"type": "object", "properties": {}},
        }


__all__ = ["ToolDefinition", "ToolHandler"]
