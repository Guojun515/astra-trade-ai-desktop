"""Agent 决策契约。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.auto.common.context import AgentContext as AgentContext
    from astra_trade.backend.modules.agent.auto.common.decision import AgentAction as AgentAction
    from astra_trade.backend.modules.agent.auto.common.decision import (
        AgentDecision as AgentDecision,
    )
    from astra_trade.backend.modules.agent.auto.common.decision import (
        format_decision_error as format_decision_error,
    )

_EXPORT_MODULES: dict[str, str] = {
    "AgentAction": "astra_trade.backend.modules.agent.auto.common.decision",
    "AgentContext": "astra_trade.backend.modules.agent.auto.common.context",
    "AgentDecision": "astra_trade.backend.modules.agent.auto.common.decision",
    "format_decision_error": "astra_trade.backend.modules.agent.auto.common.decision",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AgentAction",
    "AgentContext",
    "AgentDecision",
    "format_decision_error",
]
