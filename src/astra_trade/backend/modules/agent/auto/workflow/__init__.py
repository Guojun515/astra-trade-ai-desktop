"""Agent 工作流引擎。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.auto.workflow.agent_workflow import (
        AgentWorkflow as AgentWorkflow,
    )
    from astra_trade.backend.modules.agent.auto.workflow.error import WorkflowError as WorkflowError
    from astra_trade.backend.modules.agent.auto.workflow.invocation import (
        ToolInvocation as ToolInvocation,
    )
    from astra_trade.backend.modules.agent.auto.workflow.json_parser import (
        parse_json_object as parse_json_object,
    )
    from astra_trade.backend.modules.agent.auto.workflow.json_parser import (
        parse_json_objects as parse_json_objects,
    )
    from astra_trade.backend.modules.agent.auto.workflow.langgraph_workflow import (
        LangGraphAgentWorkflow as LangGraphAgentWorkflow,
    )
    from astra_trade.backend.modules.agent.auto.workflow.metadata import (
        collect_workflow_metadata as collect_workflow_metadata,
    )
    from astra_trade.backend.modules.agent.auto.workflow.result import (
        WorkflowResult as WorkflowResult,
    )
    from astra_trade.backend.modules.agent.auto.workflow.runner import (
        WorkflowRunner as WorkflowRunner,
    )

_EXPORT_MODULES: dict[str, str] = {
    "AgentWorkflow": "astra_trade.backend.modules.agent.auto.workflow.agent_workflow",
    "LangGraphAgentWorkflow": "astra_trade.backend.modules.agent.auto.workflow.langgraph_workflow",
    "ToolInvocation": "astra_trade.backend.modules.agent.auto.workflow.invocation",
    "WorkflowError": "astra_trade.backend.modules.agent.auto.workflow.error",
    "WorkflowResult": "astra_trade.backend.modules.agent.auto.workflow.result",
    "WorkflowRunner": "astra_trade.backend.modules.agent.auto.workflow.runner",
    "collect_workflow_metadata": "astra_trade.backend.modules.agent.auto.workflow.metadata",
    "parse_json_object": "astra_trade.backend.modules.agent.auto.workflow.json_parser",
    "parse_json_objects": "astra_trade.backend.modules.agent.auto.workflow.json_parser",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AgentWorkflow",
    "LangGraphAgentWorkflow",
    "ToolInvocation",
    "WorkflowError",
    "WorkflowResult",
    "WorkflowRunner",
    "collect_workflow_metadata",
    "parse_json_object",
    "parse_json_objects",
]
