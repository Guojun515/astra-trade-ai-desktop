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
    from astra_trade.backend.modules.agent.chat.service.skill_service import (
        SkillIndexError as SkillIndexError,
    )
    from astra_trade.backend.modules.agent.chat.service.skill_service import (
        SkillManifestError as SkillManifestError,
    )
    from astra_trade.backend.modules.agent.chat.service.skill_service import (
        SkillService as SkillService,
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
    "RiskLevelCode": "astra_trade.backend.modules.agent.chat.service.permission_service",
    "SkillIndexError": "astra_trade.backend.modules.agent.chat.service.skill_service",
    "SkillManifestError": "astra_trade.backend.modules.agent.chat.service.skill_service",
    "SkillService": "astra_trade.backend.modules.agent.chat.service.skill_service",
    "evaluate_permission": "astra_trade.backend.modules.agent.chat.service.permission_service",
    "normalize_permission_mode": (
        "astra_trade.backend.modules.agent.chat.service.permission_service"
    ),
    "on_account_switch_permission": (
        "astra_trade.backend.modules.agent.chat.service.permission_service"
    ),
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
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
    "RiskLevelCode",
    "SkillIndexError",
    "SkillManifestError",
    "SkillService",
    "evaluate_permission",
    "normalize_permission_mode",
    "on_account_switch_permission",
]
