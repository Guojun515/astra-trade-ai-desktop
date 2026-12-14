"""Agent run result DTOs."""

from __future__ import annotations

from dataclasses import dataclass

from astra_trade.agent.contracts.decision import AgentDecision


@dataclass(frozen=True, slots=True)
class AgentRunResult:
    """Result of one agent run cycle."""

    execution_id: str
    status: str
    decision: AgentDecision | None
    executed: bool = False
    error: str = ""
    stage: str = "observed"


@dataclass(frozen=True, slots=True)
class _ModelUsage:
    """Track model usage from a later reverse probe execution."""

    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0


__all__ = ["AgentRunResult"]
