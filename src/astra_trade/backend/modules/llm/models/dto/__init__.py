"""Module DTO package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.llm.models.dto.api import (
        AgentRuntimeConfigDTO as AgentRuntimeConfigDTO,
    )
    from astra_trade.backend.modules.llm.models.dto.api import (
        AgentRuntimeConfigUpdateRequest as AgentRuntimeConfigUpdateRequest,
    )
    from astra_trade.backend.modules.llm.models.dto.api import AIModelDTO as AIModelDTO
    from astra_trade.backend.modules.llm.models.dto.api import (
        AIModelTestResponse as AIModelTestResponse,
    )
    from astra_trade.backend.modules.llm.models.dto.api import (
        AIModelWriteRequest as AIModelWriteRequest,
    )
    from astra_trade.backend.modules.llm.models.dto.api import AIProviderDTO as AIProviderDTO
    from astra_trade.backend.modules.llm.models.dto.api import (
        AIProviderTestResponse as AIProviderTestResponse,
    )
    from astra_trade.backend.modules.llm.models.dto.api import (
        AIProviderWriteRequest as AIProviderWriteRequest,
    )
    from astra_trade.backend.modules.llm.models.dto.api import (
        AITaskBindRequest as AITaskBindRequest,
    )
    from astra_trade.backend.modules.llm.models.dto.api import (
        AITaskBindResponse as AITaskBindResponse,
    )
    from astra_trade.backend.modules.llm.models.dto.api import AITaskDTO as AITaskDTO
    from astra_trade.backend.modules.llm.models.dto.api import ModelCallLogDTO as ModelCallLogDTO
    from astra_trade.backend.modules.llm.models.dto.api import TokenStatsDTO as TokenStatsDTO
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
    "AIModelDTO": "astra_trade.backend.modules.llm.models.dto.api",
    "AIModelTestResponse": "astra_trade.backend.modules.llm.models.dto.api",
    "AIModelWriteRequest": "astra_trade.backend.modules.llm.models.dto.api",
    "AIProviderConfig": "astra_trade.backend.modules.llm.models.dto.llm",
    "AIProviderDTO": "astra_trade.backend.modules.llm.models.dto.api",
    "AIProviderTestResponse": "astra_trade.backend.modules.llm.models.dto.api",
    "AIProviderWriteRequest": "astra_trade.backend.modules.llm.models.dto.api",
    "AITaskBindRequest": "astra_trade.backend.modules.llm.models.dto.api",
    "AITaskBindResponse": "astra_trade.backend.modules.llm.models.dto.api",
    "AITaskBindingConfig": "astra_trade.backend.modules.llm.models.dto.llm",
    "AITaskDTO": "astra_trade.backend.modules.llm.models.dto.api",
    "AgentRuntimeConfigDTO": "astra_trade.backend.modules.llm.models.dto.api",
    "AgentRuntimeConfigUpdateRequest": "astra_trade.backend.modules.llm.models.dto.api",
    "ModelCallLogDTO": "astra_trade.backend.modules.llm.models.dto.api",
    "ModelResponse": "astra_trade.backend.modules.llm.models.dto.model_response",
    "TokenStatsDTO": "astra_trade.backend.modules.llm.models.dto.api",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AIModelConfig",
    "AIModelDTO",
    "AIModelTestResponse",
    "AIModelWriteRequest",
    "AIProviderConfig",
    "AIProviderDTO",
    "AIProviderTestResponse",
    "AIProviderWriteRequest",
    "AITaskBindRequest",
    "AITaskBindResponse",
    "AITaskBindingConfig",
    "AITaskDTO",
    "AgentRuntimeConfigDTO",
    "AgentRuntimeConfigUpdateRequest",
    "ModelCallLogDTO",
    "ModelResponse",
    "TokenStatsDTO",
]
