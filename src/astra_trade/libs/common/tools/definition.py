"""跨进程共享的工具定义与异常。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

ToolHandler = Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]]


class ToolError(RuntimeError):
    """工具调用失败。"""


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """单个 Agent 工具的元数据与处理器。

    Attributes:
        name: 工具唯一名称。
        description: 给模型与前端展示的职责描述。
        handler: 异步调用处理器。
        write: 是否为写操作（修改状态或发起交易）。
        requires_strategy: 调用时是否强制校验 ``strategy_id``。
        schema: JSON Schema 参数定义。
    """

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
            "parameters": dict(self.schema)
            if self.schema
            else {"type": "object", "properties": {}},
        }

    def descriptor(self) -> dict[str, Any]:
        """转换为包含权限标记的完整工具描述（供 ``GET /api/tools`` 返回）。"""
        return {
            **self.spec(),
            "write": self.write,
            "requires_strategy": self.requires_strategy,
        }


__all__ = ["ToolDefinition", "ToolError", "ToolHandler"]
