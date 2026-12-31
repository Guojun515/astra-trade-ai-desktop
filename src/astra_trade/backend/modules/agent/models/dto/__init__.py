"""Agent module DTO exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.models.dto.api import (
        AgentDecisionDTO as AgentDecisionDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        AgentExecutionDTO as AgentExecutionDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        AgentPromptPreviewRequest as AgentPromptPreviewRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        AgentPromptPreviewResponse as AgentPromptPreviewResponse,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        AgentPromptResetResponse as AgentPromptResetResponse,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        AgentPromptSaveResponse as AgentPromptSaveResponse,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        AgentPromptSectionDTO as AgentPromptSectionDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        AgentPromptWriteRequest as AgentPromptWriteRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        AgentRunResponse as AgentRunResponse,
    )
    from astra_trade.backend.modules.agent.models.dto.api import AgentStatusDTO as AgentStatusDTO
    from astra_trade.backend.modules.agent.models.dto.api import (
        AgentToolCallDTO as AgentToolCallDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        ChatActionDecisionRequest as ChatActionDecisionRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import ChatActionDTO as ChatActionDTO
    from astra_trade.backend.modules.agent.models.dto.api import (
        ChatAttachmentDTO as ChatAttachmentDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.api import ChatCommandDTO as ChatCommandDTO
    from astra_trade.backend.modules.agent.models.dto.api import ChatExportDTO as ChatExportDTO
    from astra_trade.backend.modules.agent.models.dto.api import ChatMemoryDTO as ChatMemoryDTO
    from astra_trade.backend.modules.agent.models.dto.api import (
        ChatMemoryWriteRequest as ChatMemoryWriteRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        ChatMessageSendRequest as ChatMessageSendRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        ChatMessageStartResponse as ChatMessageStartResponse,
    )
    from astra_trade.backend.modules.agent.models.dto.api import ChatSessionDTO as ChatSessionDTO
    from astra_trade.backend.modules.agent.models.dto.api import (
        ChatSessionWriteRequest as ChatSessionWriteRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import ChatSettingsDTO as ChatSettingsDTO
    from astra_trade.backend.modules.agent.models.dto.api import (
        ChatSettingsUpdateRequest as ChatSettingsUpdateRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        MarketSignalDTO as MarketSignalDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        McpRegistryItemDTO as McpRegistryItemDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        McpRegistryPageResponse as McpRegistryPageResponse,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        MemoryDeleteResponse as MemoryDeleteResponse,
    )
    from astra_trade.backend.modules.agent.models.dto.api import SetupConfigDTO as SetupConfigDTO
    from astra_trade.backend.modules.agent.models.dto.api import (
        SetupConfigUpdateRequest as SetupConfigUpdateRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SignalPerformanceResponse as SignalPerformanceResponse,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SignalScanRequest as SignalScanRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import SkillDTO as SkillDTO
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillGithubInstallRequest as SkillGithubInstallRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillGithubItemDTO as SkillGithubItemDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillImportRequest as SkillImportRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillIndexInstallRequest as SkillIndexInstallRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillIndexItemDTO as SkillIndexItemDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillMarketInstallRequest as SkillMarketInstallRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillMarketItemDTO as SkillMarketItemDTO,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        SkillUpdateRequest as SkillUpdateRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import (
        ToolCatalogResponse as ToolCatalogResponse,
    )
    from astra_trade.backend.modules.agent.models.dto.api import ToolGrantDTO as ToolGrantDTO
    from astra_trade.backend.modules.agent.models.dto.api import (
        ToolGrantUpdateRequest as ToolGrantUpdateRequest,
    )
    from astra_trade.backend.modules.agent.models.dto.api import ToolSourceDTO as ToolSourceDTO
    from astra_trade.backend.modules.agent.models.dto.api import (
        ToolSourceTestResponse as ToolSourceTestResponse,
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

_API_MODULE = "astra_trade.backend.modules.agent.models.dto.api"
_EXPORT_MODULES: dict[str, str] = {
    "AgentDecisionDTO": _API_MODULE,
    "AgentExecutionDTO": _API_MODULE,
    "AgentPromptPreviewRequest": _API_MODULE,
    "AgentPromptPreviewResponse": _API_MODULE,
    "AgentPromptResetResponse": _API_MODULE,
    "AgentPromptSaveResponse": _API_MODULE,
    "AgentPromptSectionDTO": _API_MODULE,
    "AgentPromptWriteRequest": _API_MODULE,
    "AgentRunResponse": _API_MODULE,
    "AgentStatusDTO": _API_MODULE,
    "AgentToolCallDTO": _API_MODULE,
    "ChatActionDTO": _API_MODULE,
    "ChatActionDecisionRequest": _API_MODULE,
    "ChatAttachmentDTO": _API_MODULE,
    "ChatAttachmentRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatChunkHit": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatCommandDTO": _API_MODULE,
    "ChatDatasetRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatExportDTO": _API_MODULE,
    "ChatExportRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatMemoryDTO": _API_MODULE,
    "ChatMemoryWriteRequest": _API_MODULE,
    "ChatMessageRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatMessageSendRequest": _API_MODULE,
    "ChatMessageStartResponse": _API_MODULE,
    "ChatSessionDTO": _API_MODULE,
    "ChatSessionRecord": "astra_trade.backend.modules.agent.models.dto.chat",
    "ChatSessionWriteRequest": _API_MODULE,
    "ChatSettingsDTO": _API_MODULE,
    "ChatSettingsUpdateRequest": _API_MODULE,
    "GateItemDTO": "astra_trade.backend.modules.agent.models.dto.gates",
    "GateListResponse": "astra_trade.backend.modules.agent.models.dto.gates",
    "GateParamMetaDTO": "astra_trade.backend.modules.agent.models.dto.gates",
    "GateSharedGlobalDTO": "astra_trade.backend.modules.agent.models.dto.gates",
    "GateUpdateRequest": "astra_trade.backend.modules.agent.models.dto.gates",
    "MarketSignalDTO": _API_MODULE,
    "McpRegistryItemDTO": _API_MODULE,
    "McpRegistryPageResponse": _API_MODULE,
    "MemoryDeleteResponse": _API_MODULE,
    "ProposalDTO": "astra_trade.backend.modules.agent.models.dto.reports",
    "ProposalDecisionRequest": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportRunDTO": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportTaskCreateRequest": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportTaskDTO": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportTaskUpdateRequest": "astra_trade.backend.modules.agent.models.dto.reports",
    "ReportVariableDTO": "astra_trade.backend.modules.agent.models.dto.reports",
    "SetupConfigDTO": _API_MODULE,
    "SetupConfigUpdateRequest": _API_MODULE,
    "SignalPerformanceResponse": _API_MODULE,
    "SignalScanRequest": _API_MODULE,
    "SkillDTO": _API_MODULE,
    "SkillGithubInstallRequest": _API_MODULE,
    "SkillGithubItemDTO": _API_MODULE,
    "SkillImportRequest": _API_MODULE,
    "SkillIndexInstallRequest": _API_MODULE,
    "SkillIndexItemDTO": _API_MODULE,
    "SkillMarketInstallRequest": _API_MODULE,
    "SkillMarketItemDTO": _API_MODULE,
    "SkillUpdateRequest": _API_MODULE,
    "ToolCatalogResponse": _API_MODULE,
    "ToolGrantDTO": _API_MODULE,
    "ToolGrantUpdateRequest": _API_MODULE,
    "ToolSourceDTO": _API_MODULE,
    "ToolSourceTestResponse": _API_MODULE,
    "ToolSourceWriteRequest": _API_MODULE,
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = list(_EXPORT_MODULES.keys())
