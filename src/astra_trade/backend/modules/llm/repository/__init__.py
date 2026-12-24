"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.llm.repository.llm_repository import (
        AgentConfigRepository as AgentConfigRepository,
    )
    from astra_trade.backend.modules.llm.repository.llm_repository import (
        AIModelRepository as AIModelRepository,
    )
    from astra_trade.backend.modules.llm.repository.llm_repository import (
        AIProviderRepository as AIProviderRepository,
    )
    from astra_trade.backend.modules.llm.repository.llm_repository import (
        AITaskBindingRepository as AITaskBindingRepository,
    )

_EXPORT_MODULES: dict[str, str] = {
    "AIModelRepository": "astra_trade.backend.modules.llm.repository.llm_repository",
    "AIProviderRepository": "astra_trade.backend.modules.llm.repository.llm_repository",
    "AITaskBindingRepository": "astra_trade.backend.modules.llm.repository.llm_repository",
    "AgentConfigRepository": "astra_trade.backend.modules.llm.repository.llm_repository",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AIModelRepository",
    "AIProviderRepository",
    "AITaskBindingRepository",
    "AgentConfigRepository",
]
