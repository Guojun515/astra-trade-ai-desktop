"""LangGraph 工作流实现。

实现与 AgentWorkflow 相同的工作流运行器契约。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import structlog

from astra_trade.backend.modules.agent.auto.common import AgentContext
from astra_trade.backend.modules.agent.auto.workflow.agent_workflow import AgentWorkflow
from astra_trade.backend.modules.agent.auto.workflow.error import WorkflowError
from astra_trade.backend.modules.agent.auto.workflow.result import WorkflowResult
from astra_trade.backend.modules.agent.prompts import PromptComposer
from astra_trade.backend.modules.llm.adapters import LlmClient
from astra_trade.backend.modules.llm.service import LlmRouter

logger = structlog.get_logger(__name__)


class LangGraphAgentWorkflow:
    """LangGraph 工作流实现。

    实现 `WorkflowRunner`。
    """

    def __init__(
        self,
        client: LlmClient | LlmRouter,
        tools: Any,
        *,
        max_tool_calls: int = 8,
        on_call: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        composer: PromptComposer | None = None,
    ) -> None:
        """创建底层线性实现，并尝试构建 LangGraph。"""
        self._fallback = AgentWorkflow(
            client,
            tools,
            max_tool_calls=max_tool_calls,
            on_call=on_call,
            composer=composer,
        )
        self._router = self._fallback.router
        self._tools = tools
        self._max_tool_calls = max_tool_calls
        self._graph: Any | None = self._build_graph()

    @property
    def uses_langgraph(self) -> bool:
        """是否成功构建 LangGraph。"""
        return self._graph is not None

    async def run(self, context: AgentContext) -> WorkflowResult:
        """运行工作流。"""
        self.set_execution(self._execution_id)
        if self._graph is None:
            return await self._fallback.run(context)
        state = await self._graph.ainvoke({"context": context})
        result = state.get("result")
        if not isinstance(result, WorkflowResult):
            raise WorkflowError("LangGraph 工作流未返回有效结果")
        return result

    def set_execution(self, execution_id: str) -> None:
        """绑定当前运行 ID。"""
        self._execution_id = execution_id
        self._fallback.set_execution(execution_id)

    def _build_graph(self) -> Any | None:
        """构建包含决策节点的 LangGraph。

        工具调用循环仍在 :class:`AgentWorkflow` 内完成；LangGraph 负责状态图
        编排，便于后续扩展分析、风控、执行、观察等独立节点。
        """
        try:
            from langgraph.graph import END, StateGraph

            graph: Any = StateGraph(dict)
            graph.add_node("decide", self._decide_node)
            graph.set_entry_point("decide")
            graph.add_edge("decide", END)
            return graph.compile()
        except Exception as exc:  # pragma: no cover - 依赖版本差异
            logger.warning("agent.langgraph_build_failed", error=str(exc))
            return None

    async def _decide_node(self, state: dict[str, Any]) -> dict[str, Any]:  # pragma: no cover
        """执行分析→工具→决策，并把结果写入图状态。"""
        context = state.get("context")
        if not isinstance(context, AgentContext):
            raise WorkflowError("LangGraph 状态缺少 AgentContext")
        result = await self._fallback.run(context)
        return {"result": result}
