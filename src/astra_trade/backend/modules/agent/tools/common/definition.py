"""Agent 工具定义、风险注解、描述指纹、统一结果信封与异常。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel

ToolHandler = Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]]
ToolRiskLevel = Literal["L0", "L1", "L2"]

_RISK_RANK: dict[str, int] = {"L0": 0, "L1": 1, "L2": 2}


def risk_level_allowed(level: str, *, max_level: str) -> bool:
    """判断工具风险等级是否在指定上限内。"""
    return _RISK_RANK.get(level.upper(), 99) <= _RISK_RANK.get(max_level.upper(), 0)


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
class ToolResult:
    """统一工具调用结果信封（供审计、前端展示与模型自我修正）。"""

    ok: bool
    data: dict[str, Any] | None = None
    error_code: str = ""
    error_message: str = ""
    truncated: bool = False
    elapsed_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        """转为可序列化字典。"""
        return {
            "ok": self.ok,
            "data": self.data,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "truncated": self.truncated,
            "elapsed_ms": self.elapsed_ms,
        }


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """单个 Agent 工具的元数据、风险注解与处理器。"""

    name: str
    description: str
    handler: ToolHandler
    write: bool = False
    requires_strategy: bool = False
    schema: Mapping[str, Any] | None = None
    args_model: type[BaseModel] | None = None
    risk_level: ToolRiskLevel | None = None
    idempotent: bool = True
    destructive: bool = False
    timeout_seconds: float = 30.0
    max_output_chars: int = 16_000
    trust: str = "builtin"
    enabled_for: tuple[str, ...] = ("auto", "chat")
    policy: str = "allow"
    description_hash: str = field(default="")

    def __post_init__(self) -> None:
        """自动从 ``args_model`` 推导 schema、默认风险等级与描述指纹。"""
        if self.schema is None and self.args_model is not None:
            object.__setattr__(self, "schema", self.args_model.model_json_schema())
        if self.risk_level is None:
            inferred: ToolRiskLevel = "L2" if self.write else "L0"
            object.__setattr__(self, "risk_level", inferred)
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
        """转换为包含风险注解与权限标记的完整工具描述。"""
        return {
            **self.spec(),
            "write": self.write,
            "requires_strategy": self.requires_strategy,
            "risk_level": self.risk_level,
            "idempotent": self.idempotent,
            "destructive": self.destructive,
            "timeout_seconds": self.timeout_seconds,
            "max_output_chars": self.max_output_chars,
            "trust": self.trust,
            "enabled_for": list(self.enabled_for),
            "policy": self.policy,
            "description_hash": self.description_hash,
        }


__all__ = [
    "ToolDefinition",
    "ToolError",
    "ToolHandler",
    "ToolResult",
    "ToolRiskLevel",
    "risk_level_allowed",
]
