"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.llm.adapters.base import ChatLlmClient as ChatLlmClient
    from astra_trade.backend.modules.llm.adapters.base import ChatStreamEvent as ChatStreamEvent
    from astra_trade.backend.modules.llm.adapters.base import ChatTurnResult as ChatTurnResult
    from astra_trade.backend.modules.llm.adapters.base import LlmClient as LlmClient
    from astra_trade.backend.modules.llm.adapters.base import ToolCallRequest as ToolCallRequest
    from astra_trade.backend.modules.llm.adapters.factory import (
        UnsupportedProviderError as UnsupportedProviderError,
    )
    from astra_trade.backend.modules.llm.adapters.factory import (
        create_chat_llm_client as create_chat_llm_client,
    )
    from astra_trade.backend.modules.llm.adapters.factory import (
        create_llm_client as create_llm_client,
    )
    from astra_trade.backend.modules.llm.adapters.openai_client import (
        OpenAIChatClient as OpenAIChatClient,
    )

_EXPORT_MODULES: dict[str, str] = {
    "ChatLlmClient": "astra_trade.backend.modules.llm.adapters.base",
    "ChatStreamEvent": "astra_trade.backend.modules.llm.adapters.base",
    "ChatTurnResult": "astra_trade.backend.modules.llm.adapters.base",
    "LlmClient": "astra_trade.backend.modules.llm.adapters.base",
    "OpenAIChatClient": "astra_trade.backend.modules.llm.adapters.openai_client",
    "ToolCallRequest": "astra_trade.backend.modules.llm.adapters.base",
    "UnsupportedProviderError": "astra_trade.backend.modules.llm.adapters.factory",
    "create_chat_llm_client": "astra_trade.backend.modules.llm.adapters.factory",
    "create_llm_client": "astra_trade.backend.modules.llm.adapters.factory",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ChatLlmClient",
    "ChatStreamEvent",
    "ChatTurnResult",
    "LlmClient",
    "OpenAIChatClient",
    "ToolCallRequest",
    "UnsupportedProviderError",
    "create_chat_llm_client",
    "create_llm_client",
]
