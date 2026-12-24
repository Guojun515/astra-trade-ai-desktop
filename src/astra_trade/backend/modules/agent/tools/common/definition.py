"""Agent 工具定义、描述指纹与异常。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

ToolHandler = Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]]


def _description_hash(name: str, description: str, schema: Mapping[str, Any] | None) -> str:
    """计算工具描述指纹，用于外部工具描述变更后重置授权档位。"""
    payload = json.dumps(
        {"name": name, "description": description, "schema": dict(schema or {})},
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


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
    trust: str = "builtin"
    enabled_for: tuple[str, ...] = ("auto", "chat")
    policy: str = "allow"
    description_hash: str = field(default="")

    def __post_init__(self) -> None:
        """补全描述指纹，确保与工具描述内容一致。"""
        if not self.description_hash:
            object.__setattr__(
                self,
                "description_hash",
                _description_hash(self.name, self.description, self.schema),
            )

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
            "trust": self.trust,
            "enabled_for": list(self.enabled_for),
            "policy": self.policy,
            "description_hash": self.description_hash,
        }


__all__ = ["ToolDefinition", "ToolError", "ToolHandler"]
