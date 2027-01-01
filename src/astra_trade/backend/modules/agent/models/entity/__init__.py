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
    from astra_trade.backend.modules.agent.models.entity.chat import ChatAction as ChatAction
    from astra_trade.backend.modules.agent.models.entity.chat import (
        ChatAttachment as ChatAttachment,
    )
    from astra_trade.backend.modules.agent.models.entity.chat import ChatDataset as ChatDataset
    from astra_trade.backend.modules.agent.models.entity.chat import ChatExport as ChatExport
    from astra_trade.backend.modules.agent.models.entity.chat import ChatMemory as ChatMemory
    from astra_trade.backend.modules.agent.models.entity.chat import ChatMessage as ChatMessage
    from astra_trade.backend.modules.agent.models.entity.chat import ChatSession as ChatSession
    from astra_trade.backend.modules.agent.models.entity.ext import SkillPackage as SkillPackage
    from astra_trade.backend.modules.agent.models.entity.ext import ToolGrant as ToolGrant
    from astra_trade.backend.modules.agent.models.entity.ext import ToolSource as ToolSource
    from astra_trade.backend.modules.agent.models.entity.report import (
        ReportRunRow as ReportRunRow,
    )
    from astra_trade.backend.modules.agent.models.entity.report import (
        ReportTaskRow as ReportTaskRow,
    )
    from astra_trade.backend.modules.agent.models.entity.signal import FactorReport as FactorReport
    from astra_trade.backend.modules.agent.models.entity.signal import (
        GateConfigRow as GateConfigRow,
    )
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
    "ChatAction": "astra_trade.backend.modules.agent.models.entity.chat",
    "ChatAttachment": "astra_trade.backend.modules.agent.models.entity.chat",
    "ChatDataset": "astra_trade.backend.modules.agent.models.entity.chat",
    "ChatExport": "astra_trade.backend.modules.agent.models.entity.chat",
    "ChatMemory": "astra_trade.backend.modules.agent.models.entity.chat",
    "ChatMessage": "astra_trade.backend.modules.agent.models.entity.chat",
    "ChatSession": "astra_trade.backend.modules.agent.models.entity.chat",
    "FactorReport": "astra_trade.backend.modules.agent.models.entity.signal",
    "GateConfigRow": "astra_trade.backend.modules.agent.models.entity.signal",
    "SkillPackage": "astra_trade.backend.modules.agent.models.entity.ext",
    "ToolGrant": "astra_trade.backend.modules.agent.models.entity.ext",
    "ToolSource": "astra_trade.backend.modules.agent.models.entity.ext",
    "MarketSignal": "astra_trade.backend.modules.agent.models.entity.signal",
    "ReportRunRow": "astra_trade.backend.modules.agent.models.entity.report",
    "ReportTaskRow": "astra_trade.backend.modules.agent.models.entity.report",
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
    "ChatAction",
    "ChatAttachment",
    "ChatDataset",
    "ChatExport",
    "ChatMemory",
    "ChatMessage",
    "ChatSession",
    "FactorReport",
    "GateConfigRow",
    "MarketSignal",
    "ReportRunRow",
    "ReportTaskRow",
    "SetupConfigRow",
    "SignalOutcome",
    "SkillPackage",
    "ToolGrant",
    "ToolSource",
]
