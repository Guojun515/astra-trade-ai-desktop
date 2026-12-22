"""Module entity exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.models.entity.agent import AgentDecision as AgentDecision
    from astra_trade.backend.modules.agent.models.entity.agent import (
        AgentExecution as AgentExecution,
    )
    from astra_trade.backend.modules.agent.models.entity.agent import (
        AgentModelCall as AgentModelCall,
    )
    from astra_trade.backend.modules.agent.models.entity.agent import AgentPrompt as AgentPrompt
    from astra_trade.backend.modules.agent.models.entity.agent import AgentToolCall as AgentToolCall
    from astra_trade.backend.modules.agent.models.entity.signal import FactorReport as FactorReport
    from astra_trade.backend.modules.agent.models.entity.signal import MarketSignal as MarketSignal
    from astra_trade.backend.modules.agent.models.entity.signal import (
        SetupConfigRow as SetupConfigRow,
    )
    from astra_trade.backend.modules.agent.models.entity.signal import (
        SignalOutcome as SignalOutcome,
    )

_EXPORT_MODULES: dict[str, str] = {
    "AgentDecision": "astra_trade.backend.modules.agent.models.entity.agent",
    "AgentExecution": "astra_trade.backend.modules.agent.models.entity.agent",
    "AgentModelCall": "astra_trade.backend.modules.agent.models.entity.agent",
    "AgentPrompt": "astra_trade.backend.modules.agent.models.entity.agent",
    "AgentToolCall": "astra_trade.backend.modules.agent.models.entity.agent",
    "FactorReport": "astra_trade.backend.modules.agent.models.entity.signal",
    "MarketSignal": "astra_trade.backend.modules.agent.models.entity.signal",
    "SetupConfigRow": "astra_trade.backend.modules.agent.models.entity.signal",
    "SignalOutcome": "astra_trade.backend.modules.agent.models.entity.signal",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AgentDecision",
    "AgentExecution",
    "AgentModelCall",
    "AgentPrompt",
    "AgentToolCall",
    "FactorReport",
    "MarketSignal",
    "SetupConfigRow",
    "SignalOutcome",
]
