"""对话服务包导出门面。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.chat.service.action_service import (
        ActionRecord as ActionRecord,
    )
    from astra_trade.backend.modules.agent.chat.service.action_service import (
        ActionStateError as ActionStateError,
    )
    from astra_trade.backend.modules.agent.chat.service.action_service import (
        ChatActionManager as ChatActionManager,
    )
    from astra_trade.backend.modules.agent.chat.service.chat_service import (
        ChatClientFactory as ChatClientFactory,
    )
    from astra_trade.backend.modules.agent.chat.service.chat_service import (
        ChatRuntime as ChatRuntime,
    )
    from astra_trade.backend.modules.agent.chat.service.chat_service import (
        EventCallback as EventCallback,
    )
    from astra_trade.backend.modules.agent.chat.service.permission_service import (
        ChatLimits as ChatLimits,
    )
    from astra_trade.backend.modules.agent.chat.service.permission_service import (
        ChatRateAndBudgetGuard as ChatRateAndBudgetGuard,
    )
    from astra_trade.backend.modules.agent.chat.service.permission_service import (
        PermissionDecision as PermissionDecision,
    )
    from astra_trade.backend.modules.agent.chat.service.permission_service import (
        PermissionMode as PermissionMode,
    )
    from astra_trade.backend.modules.agent.chat.service.permission_service import (
        RiskLevelCode as RiskLevelCode,
    )
    from astra_trade.backend.modules.agent.chat.service.permission_service import (
        evaluate_permission as evaluate_permission,
    )
    from astra_trade.backend.modules.agent.chat.service.permission_service import (
        normalize_permission_mode as normalize_permission_mode,
    )
    from astra_trade.backend.modules.agent.chat.service.permission_service import (
        on_account_switch_permission as on_account_switch_permission,
    )
    from astra_trade.backend.modules.agent.chat.service.proposal_service import (
        ProposalError as ProposalError,
    )
    from astra_trade.backend.modules.agent.chat.service.proposal_service import (
        decide_proposal as decide_proposal,
    )
    from astra_trade.backend.modules.agent.chat.service.proposal_service import (
        register_proposal_rollback_handler as register_proposal_rollback_handler,
    )
    from astra_trade.backend.modules.agent.chat.service.proposal_service import (
        rollback_proposal as rollback_proposal,
    )
    from astra_trade.backend.modules.agent.chat.service.report_service import (
        REPORT_PLACEHOLDER_SPECS as REPORT_PLACEHOLDER_SPECS,
    )
    from astra_trade.backend.modules.agent.chat.service.report_service import (
        ReportNotFoundError as ReportNotFoundError,
    )
    from astra_trade.backend.modules.agent.chat.service.report_service import (
        ReportService as ReportService,
    )
    from astra_trade.backend.modules.agent.chat.service.report_service import (
        ReportValidationError as ReportValidationError,
    )
    from astra_trade.backend.modules.agent.chat.service.report_service import (
        build_report_repository as build_report_repository,
    )
    from astra_trade.backend.modules.agent.chat.service.skill_service import (
        SkillIndexError as SkillIndexError,
    )
    from astra_trade.backend.modules.agent.chat.service.skill_service import (
        SkillManifestError as SkillManifestError,
    )
    from astra_trade.backend.modules.agent.chat.service.skill_service import (
        SkillService as SkillService,
    )
    from astra_trade.backend.modules.agent.chat.service.webhook_notifier import (
        send_report_webhook as send_report_webhook,
    )

_EXPORT_MODULES: dict[str, str] = {
    "ActionRecord": "astra_trade.backend.modules.agent.chat.service.action_service",
    "ActionStateError": "astra_trade.backend.modules.agent.chat.service.action_service",
    "ChatActionManager": "astra_trade.backend.modules.agent.chat.service.action_service",
    "ChatClientFactory": "astra_trade.backend.modules.agent.chat.service.chat_service",
    "ChatLimits": "astra_trade.backend.modules.agent.chat.service.permission_service",
    "ChatRateAndBudgetGuard": "astra_trade.backend.modules.agent.chat.service.permission_service",
    "ChatRuntime": "astra_trade.backend.modules.agent.chat.service.chat_service",
    "EventCallback": "astra_trade.backend.modules.agent.chat.service.chat_service",
    "PermissionDecision": "astra_trade.backend.modules.agent.chat.service.permission_service",
    "PermissionMode": "astra_trade.backend.modules.agent.chat.service.permission_service",
    "ProposalError": "astra_trade.backend.modules.agent.chat.service.proposal_service",
    "REPORT_PLACEHOLDER_SPECS": "astra_trade.backend.modules.agent.chat.service.report_service",
    "ReportNotFoundError": "astra_trade.backend.modules.agent.chat.service.report_service",
    "ReportService": "astra_trade.backend.modules.agent.chat.service.report_service",
    "ReportValidationError": "astra_trade.backend.modules.agent.chat.service.report_service",
    "RiskLevelCode": "astra_trade.backend.modules.agent.chat.service.permission_service",
    "SkillIndexError": "astra_trade.backend.modules.agent.chat.service.skill_service",
    "SkillManifestError": "astra_trade.backend.modules.agent.chat.service.skill_service",
    "SkillService": "astra_trade.backend.modules.agent.chat.service.skill_service",
    "build_report_repository": "astra_trade.backend.modules.agent.chat.service.report_service",
    "decide_proposal": "astra_trade.backend.modules.agent.chat.service.proposal_service",
    "register_proposal_rollback_handler": (
        "astra_trade.backend.modules.agent.chat.service.proposal_service"
    ),
    "evaluate_permission": "astra_trade.backend.modules.agent.chat.service.permission_service",
    "normalize_permission_mode": (
        "astra_trade.backend.modules.agent.chat.service.permission_service"
    ),
    "on_account_switch_permission": (
        "astra_trade.backend.modules.agent.chat.service.permission_service"
    ),
    "rollback_proposal": "astra_trade.backend.modules.agent.chat.service.proposal_service",
    "send_report_webhook": "astra_trade.backend.modules.agent.chat.service.webhook_notifier",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "REPORT_PLACEHOLDER_SPECS",
    "ActionRecord",
    "ActionStateError",
    "ChatActionManager",
    "ChatClientFactory",
    "ChatLimits",
    "ChatRateAndBudgetGuard",
    "ChatRuntime",
    "EventCallback",
    "PermissionDecision",
    "PermissionMode",
    "ProposalError",
    "ReportNotFoundError",
    "ReportService",
    "ReportValidationError",
    "RiskLevelCode",
    "SkillIndexError",
    "SkillManifestError",
    "SkillService",
    "build_report_repository",
    "decide_proposal",
    "evaluate_permission",
    "normalize_permission_mode",
    "on_account_switch_permission",
    "rollback_proposal",
]
