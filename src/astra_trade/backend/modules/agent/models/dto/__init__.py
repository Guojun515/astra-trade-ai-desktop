"""Agent module DTO exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.models.dto.api import (
        AgentPromptPreviewRequest as AgentPromptPreviewRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        AgentPromptWriteRequest as AgentPromptWriteRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import AgentRecordDTO as AgentRecordDTO
    from astra_trade.backend.modules.agent.models.dto.api import (
        ChatActionDecisionRequest as ChatActionDecisionRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import ChatCommandDTO as ChatCommandDTO
    from astra_trade.backend.modules.agent.models.dto.api import (
        ChatMemoryWriteRequest as ChatMemoryWriteRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        ChatMessageSendRequest as ChatMessageSendRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        ChatSessionWriteRequest as ChatSessionWriteRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        ChatSettingsUpdateRequest as ChatSettingsUpdateRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        MemoryDeleteResponse as MemoryDeleteResponse,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SetupConfigUpdateRequest as SetupConfigUpdateRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SignalScanRequest as SignalScanRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillGithubInstallRequest as SkillGithubInstallRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillImportRequest as SkillImportRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillIndexInstallRequest as SkillIndexInstallRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillMarketInstallRequest as SkillMarketInstallRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillUpdateRequest as SkillUpdateRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        ToolCatalogResponse as ToolCatalogResponse,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        ToolGrantUpdateRequest as ToolGrantUpdateRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        ToolSourceWriteRequest as ToolSourceWriteRequest,
    )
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
    "AgentPromptPreviewRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "AgentPromptWriteRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "AgentRecordDTO": "astra_trade.backend.modules.agent.models.dto.api",
    "ChatActionDecisionRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "ChatAttachmentRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatChunkHit": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatCommandDTO": "astra_trade.backend.modules.agent.models.dto.api",
    "ChatDatasetRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatExportRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatMemoryWriteRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "ChatMessageRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatMessageSendRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "ChatSessionRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatSessionWriteRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "ChatSettingsUpdateRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "GateItemDTO": "astra_trade.backend.modules.agent.models.dto.gates",
    "GateListResponse": "astra_trade.backend.modules.agent.models.dto.gates",
    "GateParamMetaDTO": "astra_trade.backend.modules.agent.models.dto.gates",
    "GateSharedGlobalDTO": "astra_trade.backend.modules.agent.models.dto.gates",
    "GateUpdateRequest": "astra_trade.backend.modules.agent.models.dto.gates",
    "MemoryDeleteResponse": "astra_trade.backend.modules.agent.models.dto.api",
    "ProposalDTO": "astra_trade.backend.modules.agent.models.dto.reports",
    "ProposalDecisionRequest": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportRunDTO": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportTaskCreateRequest": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportTaskDTO": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportTaskUpdateRequest": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportVariableDTO": "astra_trade.backend.modules.agent.models.dto.reports",
    "SetupConfigUpdateRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "SignalScanRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "SkillGithubInstallRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "SkillImportRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "SkillIndexInstallRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "SkillMarketInstallRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "SkillUpdateRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "ToolCatalogResponse": "astra_trade.backend.modules.agent.models.dto.api",
    "ToolGrantUpdateRequest": "astra_trade.backend.modules.agent.models.dto.api",
    "ToolSourceWriteRequest": "astra_trade.backend.modules.agent.models.dto.api",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AgentPromptPreviewRequest",
    "AgentPromptWriteRequest",
    "AgentRecordDTO",
    "ChatActionDecisionRequest",
    "ChatAttachmentRecord",
    "ChatChunkHit",
    "ChatCommandDTO",
    "ChatDatasetRecord",
    "ChatExportRecord",
    "ChatMemoryWriteRequest",
    "ChatMessageRecord",
    "ChatMessageSendRequest",
    "ChatSessionRecord",
    "ChatSessionWriteRequest",
    "ChatSettingsUpdateRequest",
    "GateItemDTO",
    "GateListResponse",
    "GateParamMetaDTO",
    "GateSharedGlobalDTO",
    "GateUpdateRequest",
    "MemoryDeleteResponse",
    "ProposalDTO",
    "ProposalDecisionRequest",
    "ReportRunDTO",
    "ReportTaskCreateRequest",
    "ReportTaskDTO",
    "ReportTaskUpdateRequest",
    "ReportVariableDTO",
    "SetupConfigUpdateRequest",
    "SignalScanRequest",
    "SkillGithubInstallRequest",
    "SkillImportRequest",
    "SkillIndexInstallRequest",
    "SkillMarketInstallRequest",
    "SkillUpdateRequest",
    "ToolCatalogResponse",
    "ToolGrantUpdateRequest",
    "ToolSourceWriteRequest",
]
