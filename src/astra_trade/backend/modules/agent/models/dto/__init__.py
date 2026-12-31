"""Agent module DTO exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.models.dto.chat import (
        ChatAttachmentRecord as ChatAttachmentRecord,
    )
    from astra_trade.backend.modules.agent.models.dto.chat import ChatChunkHit as ChatChunkHit
    from astra_trade.backend.modules.agent.models.dto.chat import (
        ChatDatasetRecord as ChatDatasetRecord,
    )
    from astra_trade.backend.modules.agent.models.dto.chat import (
        ChatExportRecord as ChatExportRecord,
    )
    from astra_trade.backend.modules.agent.models.dto.chat import (
        ChatMessageRecord as ChatMessageRecord,
    )
    from astra_trade.backend.modules.agent.models.dto.chat import (
        ChatSessionRecord as ChatSessionRecord,
    )
    from astra_trade.backend.modules.agent.models.dto.gates import GateItemDTO as GateItemDTO
    from astra_trade.backend.modules.agent.models.dto.gates import (
        GateListResponse as GateListResponse,
    )
    from astra_trade.backend.modules.agent.models.dto.gates import (
        GateParamMetaDTO as GateParamMetaDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.gates import (
        GateSharedGlobalDTO as GateSharedGlobalDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.gates import (
        GateUpdateRequest as GateUpdateRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.reports import (
        ProposalDecisionRequest as ProposalDecisionRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.reports import ProposalDTO as ProposalDTO
    from astra_trade.backend.modules.agent.models.dto.reports import ReportRunDTO as ReportRunDTO
    from astra_trade.backend.modules.agent.models.dto.reports import (
        ReportTaskCreateRequest as ReportTaskCreateRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.reports import (
        ReportTaskDTO as ReportTaskDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.reports import (
        ReportTaskUpdateRequest as ReportTaskUpdateRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.reports import (
        ReportVariableDTO as ReportVariableDTO,
    )

_EXPORT_MODULES: dict[str, str] = {
    "ChatAttachmentRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatChunkHit": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatDatasetRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatExportRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatMessageRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatSessionRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "GateItemDTO": "astra_trade.backend.modules.agent.models.dto.gates",
    "GateListResponse": "astra_trade.backend.modules.agent.models.dto.gates",
    "GateParamMetaDTO": "astra_trade.backend.modules.agent.models.dto.gates",
    "GateSharedGlobalDTO": "astra_trade.backend.modules.agent.models.dto.gates",
    "GateUpdateRequest": "astra_trade.backend.modules.agent.models.dto.gates",
    "ProposalDTO": "astra_trade.backend.modules.agent.models.dto.reports",
    "ProposalDecisionRequest": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportRunDTO": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportTaskCreateRequest": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportTaskDTO": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportTaskUpdateRequest": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportVariableDTO": "astra_trade.backend.modules.agent.models.dto.reports",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ChatAttachmentRecord",
    "ChatChunkHit",
    "ChatDatasetRecord",
    "ChatExportRecord",
    "ChatMessageRecord",
    "ChatSessionRecord",
    "GateItemDTO",
    "GateListResponse",
    "GateParamMetaDTO",
    "GateSharedGlobalDTO",
    "GateUpdateRequest",
    "ProposalDTO",
    "ProposalDecisionRequest",
    "ReportRunDTO",
    "ReportTaskCreateRequest",
    "ReportTaskDTO",
    "ReportTaskUpdateRequest",
    "ReportVariableDTO",
]
