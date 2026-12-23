"""对话服务包导出门面。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.chat.service.chat_service import (
        ChatClientFactory as ChatClientFactory,
    )
    from astra_trade.backend.modules.agent.chat.service.chat_service import (
        ChatRuntime as ChatRuntime,
    )
    from astra_trade.backend.modules.agent.chat.service.chat_service import (
        EventCallback as EventCallback,
    )

_EXPORT_MODULES: dict[str, str] = {
    "ChatClientFactory": "astra_trade.backend.modules.agent.chat.service.chat_service",
    "ChatRuntime": "astra_trade.backend.modules.agent.chat.service.chat_service",
    "EventCallback": "astra_trade.backend.modules.agent.chat.service.chat_service",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = ["ChatClientFactory", "ChatRuntime", "EventCallback"]
