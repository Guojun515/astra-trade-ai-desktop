"""Module DTO package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.llm.models.dto.llm import AIModelConfig as AIModelConfig
    from astra_trade.backend.modules.llm.models.dto.llm import AIProviderConfig as AIProviderConfig
    from astra_trade.backend.modules.llm.models.dto.llm import (
        AITaskBindingConfig as AITaskBindingConfig,
    )
    from astra_trade.backend.modules.llm.models.dto.model_response import (
        ModelResponse as ModelResponse,
    )

_EXPORT_MODULES: dict[str, str] = {
    "AIModelConfig": "astra_trade.backend.modules.llm.models.dto.llm",
    "AIProviderConfig": "astra_trade.backend.modules.llm.models.dto.llm",
    "AITaskBindingConfig": "astra_trade.backend.modules.llm.models.dto.llm",
    "ModelResponse": "astra_trade.backend.modules.llm.models.dto.model_response",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AIModelConfig",
    "AIProviderConfig",
    "AITaskBindingConfig",
    "ModelResponse",
]
