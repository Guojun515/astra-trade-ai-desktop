"""显式白名单 Tool 开放目录：复用业务 ``Service + Pydantic DTO``，零 HTTP 回环。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from astra_trade.backend.modules.agent.tools.common import (
    ToolDefinition,
    ToolHandler,
    ToolRiskLevel,
)


@dataclass(frozen=True, slots=True)
class ExposedToolSpec:
    """将已审核的业务 ``Service`` 函数显式声明为 Agent Tool 的规格条目。"""

    name: str
    description: str
    args_model: type[BaseModel]
    handler: ToolHandler
    risk_level: ToolRiskLevel = "L0"
    default_enabled_for: tuple[str, ...] = ("chat", "report")
    idempotent: bool = True
    destructive: bool = False
    timeout_seconds: float = 10.0
    max_output_chars: int = 8_000

    def to_tool_definition(
        self,
        *,
        enabled_for: tuple[str, ...] | None = None,
        policy: str | None = None,
        max_output_chars: int | None = None,
        timeout_seconds: float | None = None,
    ) -> ToolDefinition:
        """转换为 ``ToolDefinition``（``risk_level`` 硬锁定，禁止配置越权抬升）。"""
        effective_scopes = enabled_for if enabled_for is not None else self.default_enabled_for
        # report 定时任务作用域硬禁止开放 > L1 的写操作。
        if self.risk_level == "L2":
            effective_scopes = tuple(s for s in effective_scopes if s != "report")
        effective_policy = policy or ("allow" if self.risk_level == "L0" else "ask")
        return ToolDefinition(
            name=self.name,
            description=self.description,
            handler=self.handler,
            write=self.risk_level != "L0",
            args_model=self.args_model,
            risk_level=self.risk_level,
            idempotent=self.idempotent,
            destructive=self.destructive,
            timeout_seconds=timeout_seconds or self.timeout_seconds,
            max_output_chars=max_output_chars or self.max_output_chars,
            trust="builtin",
            enabled_for=effective_scopes,
            policy=effective_policy,
        )


def build_exposed_tools(
    specs: list[ExposedToolSpec],
    *,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> list[ToolDefinition]:
    """按白名单规格与可选非越权配置构建工具列表。"""
    ov_map = overrides or {}
    tools: list[ToolDefinition] = []
    for spec in specs:
        ov = ov_map.get(spec.name, {})
        if ov.get("enabled") is False:
            continue
        raw_scopes = ov.get("enabled_for")
        scopes = (
            tuple(str(s) for s in raw_scopes) if isinstance(raw_scopes, (list, tuple)) else None
        )
        tools.append(
            spec.to_tool_definition(
                enabled_for=scopes,
                policy=str(ov["policy"]) if ov.get("policy") else None,
                max_output_chars=(
                    int(ov["max_output_chars"]) if ov.get("max_output_chars") else None
                ),
                timeout_seconds=(
                    float(ov["timeout_seconds"]) if ov.get("timeout_seconds") else None
                ),
            )
        )
    return tools


__all__ = ["ExposedToolSpec", "build_exposed_tools"]
