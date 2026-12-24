"""工作流运行器协议。"""

from __future__ import annotations

from typing import Protocol

from astra_trade.backend.modules.agent.auto.common import AgentContext
from astra_trade.backend.modules.agent.auto.workflow.result import WorkflowResult


class WorkflowRunner(Protocol):
    """Agent 工作流运行器协议。"""

    async def run(self, context: AgentContext) -> WorkflowResult:
        """运行一次分析并返回结构化结果。"""
        ...


__all__ = ["WorkflowRunner"]
