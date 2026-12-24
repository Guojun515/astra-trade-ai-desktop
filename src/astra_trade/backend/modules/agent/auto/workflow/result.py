"""工作流结果 DTO。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from astra_trade.backend.modules.agent.auto.common import AgentDecision
from astra_trade.backend.modules.agent.auto.workflow.invocation import ToolInvocation


@dataclass(frozen=True, slots=True)
class WorkflowResult:
    """一次工作流执行的结构化结果。"""

    decision: AgentDecision
    tool_calls: tuple[ToolInvocation, ...] = ()
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    raw_content: str = ""
    task_models: Mapping[str, str] = field(default_factory=dict)
    model_id: str = ""
    prompt_hash: str = ""
    prompt_versions: tuple[dict[str, Any], ...] = ()


__all__ = ["WorkflowResult"]
