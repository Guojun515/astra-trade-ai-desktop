"""Agent 对话子域公共能力包门面。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.chat.common.whitelist import (
        ASK_ONLY_SETTING_KEYS as ASK_ONLY_SETTING_KEYS,
    )
    from astra_trade.backend.modules.agent.chat.common.whitelist import (
        CHAT_ACTION_WHITELIST as CHAT_ACTION_WHITELIST,
    )
    from astra_trade.backend.modules.agent.chat.common.whitelist import (
        L4_BLOCKED_ACTIONS as L4_BLOCKED_ACTIONS,
    )
    from astra_trade.backend.modules.agent.chat.common.whitelist import (
        L4_BLOCKED_SETTING_KEYS as L4_BLOCKED_SETTING_KEYS,
    )
    from astra_trade.backend.modules.agent.chat.common.whitelist import (
        is_chat_action_allowed as is_chat_action_allowed,
    )
    from astra_trade.backend.modules.agent.chat.common.whitelist import (
        is_setting_change_blocked as is_setting_change_blocked,
    )

_EXPORT_MODULES: dict[str, str] = {
    "ASK_ONLY_SETTING_KEYS": "astra_trade.backend.modules.agent.chat.common.whitelist",
    "CHAT_ACTION_WHITELIST": "astra_trade.backend.modules.agent.chat.common.whitelist",
    "L4_BLOCKED_ACTIONS": "astra_trade.backend.modules.agent.chat.common.whitelist",
    "L4_BLOCKED_SETTING_KEYS": "astra_trade.backend.modules.agent.chat.common.whitelist",
    "is_chat_action_allowed": "astra_trade.backend.modules.agent.chat.common.whitelist",
    "is_setting_change_blocked": "astra_trade.backend.modules.agent.chat.common.whitelist",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ASK_ONLY_SETTING_KEYS",
    "CHAT_ACTION_WHITELIST",
    "L4_BLOCKED_ACTIONS",
    "L4_BLOCKED_SETTING_KEYS",
    "is_chat_action_allowed",
    "is_setting_change_blocked",
]
