"""对话引擎包导出门面。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.chat.engine.commands import (
        list_slash_commands as list_slash_commands,
    )
    from astra_trade.backend.modules.agent.chat.engine.commands import (
        parse_slash_command as parse_slash_command,
    )
    from astra_trade.backend.modules.agent.chat.engine.compaction import (
        compact_history_locally as compact_history_locally,
    )
    from astra_trade.backend.modules.agent.chat.engine.compaction import (
        should_compact as should_compact,
    )
    from astra_trade.backend.modules.agent.chat.engine.context import (
        build_llm_messages as build_llm_messages,
    )
    from astra_trade.backend.modules.agent.chat.engine.context import (
        build_param_glossary as build_param_glossary,
    )
    from astra_trade.backend.modules.agent.chat.engine.context import (
        build_system_prompt as build_system_prompt,
    )
    from astra_trade.backend.modules.agent.chat.engine.context import (
        estimate_tokens as estimate_tokens,
    )
    from astra_trade.backend.modules.agent.chat.engine.graph import (
        ReadonlyChatGraph as ReadonlyChatGraph,
    )
    from astra_trade.backend.modules.agent.chat.engine.memory import (
        format_memories_prompt as format_memories_prompt,
    )

_EXPORT_MODULES: dict[str, str] = {
    "ReadonlyChatGraph": "astra_trade.backend.modules.agent.chat.engine.graph",
    "build_llm_messages": "astra_trade.backend.modules.agent.chat.engine.context",
    "build_param_glossary": "astra_trade.backend.modules.agent.chat.engine.context",
    "build_system_prompt": "astra_trade.backend.modules.agent.chat.engine.context",
    "compact_history_locally": "astra_trade.backend.modules.agent.chat.engine.compaction",
    "estimate_tokens": "astra_trade.backend.modules.agent.chat.engine.context",
    "format_memories_prompt": "astra_trade.backend.modules.agent.chat.engine.memory",
    "list_slash_commands": "astra_trade.backend.modules.agent.chat.engine.commands",
    "parse_slash_command": "astra_trade.backend.modules.agent.chat.engine.commands",
    "should_compact": "astra_trade.backend.modules.agent.chat.engine.compaction",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ReadonlyChatGraph",
    "build_llm_messages",
    "build_param_glossary",
    "build_system_prompt",
    "compact_history_locally",
    "estimate_tokens",
    "format_memories_prompt",
    "list_slash_commands",
    "parse_slash_command",
    "should_compact",
]
