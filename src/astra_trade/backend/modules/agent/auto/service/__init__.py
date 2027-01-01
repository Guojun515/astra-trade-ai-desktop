"""Package exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from .agent_service import AgentService
from .context_builder import ContextBuilderMixin
from .decision_executor import DecisionExecutorMixin
from .result import AgentRunResult

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        SignalNotFoundError as SignalNotFoundError,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        get_setup_config as get_setup_config,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        list_decisions as list_decisions,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        list_executions as list_executions,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        list_model_call_logs as list_model_call_logs,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        list_signals as list_signals,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        list_tool_calls as list_tool_calls,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        model_token_summary as model_token_summary,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        run_once as run_once,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        scan_signals as scan_signals,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        signal_detail as signal_detail,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        signals_performance as signals_performance,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        tool_descriptors as tool_descriptors,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        tool_sources as tool_sources,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_api_service import (
        update_setup_config as update_setup_config,
    )
    from astra_trade.backend.modules.agent.auto.service.agent_runtime import (
        AgentRuntime as AgentRuntime,
    )
    from astra_trade.backend.modules.agent.auto.service.gate_service import (
        GateNotFoundError as GateNotFoundError,
    )
    from astra_trade.backend.modules.agent.auto.service.gate_service import (
        GateValidationError as GateValidationError,
    )
    from astra_trade.backend.modules.agent.auto.service.gate_service import list_gates as list_gates
    from astra_trade.backend.modules.agent.auto.service.gate_service import (
        register_gate_rollback_handler as register_gate_rollback_handler,
    )
    from astra_trade.backend.modules.agent.auto.service.gate_service import reset_gate as reset_gate
    from astra_trade.backend.modules.agent.auto.service.gate_service import (
        update_gate as update_gate,
    )

_EXPORT_MODULES: dict[str, str] = {
    "AgentRuntime": "astra_trade.backend.modules.agent.auto.service.agent_runtime",
    "GateNotFoundError": "astra_trade.backend.modules.agent.auto.service.gate_service",
    "GateValidationError": "astra_trade.backend.modules.agent.auto.service.gate_service",
    "list_gates": "astra_trade.backend.modules.agent.auto.service.gate_service",
    "register_gate_rollback_handler": "astra_trade.backend.modules.agent.auto.service.gate_service",
    "reset_gate": "astra_trade.backend.modules.agent.auto.service.gate_service",
    "update_gate": "astra_trade.backend.modules.agent.auto.service.gate_service",
    "SignalNotFoundError": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "get_setup_config": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "list_decisions": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "list_executions": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "list_model_call_logs": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "list_signals": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "list_tool_calls": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "model_token_summary": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "run_once": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "scan_signals": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "signal_detail": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "signals_performance": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "tool_descriptors": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "tool_sources": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
    "update_setup_config": "astra_trade.backend.modules.agent.auto.service.agent_api_service",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AgentRunResult",
    "AgentRuntime",
    "AgentService",
    "ContextBuilderMixin",
    "DecisionExecutorMixin",
    "GateNotFoundError",
    "GateValidationError",
    "ReverseProbeMixin",
    "SignalNotFoundError",
    "get_setup_config",
    "list_decisions",
    "list_executions",
    "list_gates",
    "list_model_call_logs",
    "list_signals",
    "list_tool_calls",
    "model_token_summary",
    "reset_gate",
    "run_once",
    "scan_signals",
    "signal_detail",
    "signals_performance",
    "tool_descriptors",
    "tool_sources",
    "update_gate",
    "update_setup_config",
]
