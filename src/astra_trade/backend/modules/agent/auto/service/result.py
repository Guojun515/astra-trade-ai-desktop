"""Agent 运行结果 DTO。"""

from __future__ import annotations

from dataclasses import dataclass

from astra_trade.backend.modules.agent.auto.common import AgentDecision


@dataclass(frozen=True, slots=True)
class AgentRunResult:
    """一次 Agent 运行循环的结果。"""

    execution_id: str
    status: str
    decision: AgentDecision | None
    executed: bool = False
    error: str = ""
    stage: str = "observed"
    symbol: str = ""
    # 监控与扫描分离后一轮可能包含多个币种子运行；单币种时 results 也包含该子运行。
    results: tuple[AgentRunResult, ...] = ()


@dataclass(frozen=True, slots=True)
class _ModelUsage:
    """跟踪后续反向研判执行产生的模型用量。"""

    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0


__all__ = ["AgentRunResult"]
