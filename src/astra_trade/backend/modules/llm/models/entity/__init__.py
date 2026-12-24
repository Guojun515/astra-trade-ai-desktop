"""Module entity exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.llm.models.entity.ai import AgentConfig as AgentConfig
    from astra_trade.backend.modules.llm.models.entity.ai import AIModel as AIModel
    from astra_trade.backend.modules.llm.models.entity.ai import AIProvider as AIProvider
    from astra_trade.backend.modules.llm.models.entity.ai import AITaskBinding as AITaskBinding

_EXPORT_MODULES: dict[str, str] = {
    "AIModel": "astra_trade.backend.modules.llm.models.entity.ai",
    "AIProvider": "astra_trade.backend.modules.llm.models.entity.ai",
    "AITaskBinding": "astra_trade.backend.modules.llm.models.entity.ai",
    "AgentConfig": "astra_trade.backend.modules.llm.models.entity.ai",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AIModel",
    "AIProvider",
    "AITaskBinding",
    "AgentConfig",
]
