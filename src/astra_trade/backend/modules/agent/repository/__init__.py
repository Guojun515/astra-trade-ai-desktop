"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.repository.agent_repository import (
        AgentRepository as AgentRepository,
    )
    from astra_trade.backend.modules.agent.repository.chat_repository import (
        ChatRepository as ChatRepository,
    )
    from astra_trade.backend.modules.agent.repository.ext_repository import (
        SkillPackageRepository as SkillPackageRepository,
    )
    from astra_trade.backend.modules.agent.repository.ext_repository import (
        ToolSourceRepository as ToolSourceRepository,
    )
    from astra_trade.backend.modules.agent.repository.gate_repository import (
        GateRepository as GateRepository,
    )
    from astra_trade.backend.modules.agent.repository.prompt_repository import (
        PromptRepository as PromptRepository,
    )
    from astra_trade.backend.modules.agent.repository.report_repository import (
        ReportRepository as ReportRepository,
    )
    from astra_trade.backend.modules.agent.repository.signal_repository import (
        SignalRepository as SignalRepository,
    )

_EXPORT_MODULES: dict[str, str] = {
    "AgentRepository": "astra_trade.backend.modules.agent.repository.agent_repository",
    "ChatRepository": "astra_trade.backend.modules.agent.repository.chat_repository",
    "GateRepository": "astra_trade.backend.modules.agent.repository.gate_repository",
    "PromptRepository": "astra_trade.backend.modules.agent.repository.prompt_repository",
    "ReportRepository": "astra_trade.backend.modules.agent.repository.report_repository",
    "SignalRepository": "astra_trade.backend.modules.agent.repository.signal_repository",
    "SkillPackageRepository": "astra_trade.backend.modules.agent.repository.ext_repository",
    "ToolSourceRepository": "astra_trade.backend.modules.agent.repository.ext_repository",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AgentRepository",
    "ChatRepository",
    "GateRepository",
    "PromptRepository",
    "ReportRepository",
    "SignalRepository",
    "SkillPackageRepository",
    "ToolSourceRepository",
]
