"""Workflow runner protocol."""

from __future__ import annotations

from typing import Protocol

from astra_trade.agent.contracts.context import AgentContext
from astra_trade.agent.workflow.result import WorkflowResult


class WorkflowRunner(Protocol):
    """Protocol for agent workflow runners."""

    async def run(self, context: AgentContext) -> WorkflowResult:
        """Run one analysis and return a structured result."""
        ...


__all__ = ["WorkflowRunner"]
