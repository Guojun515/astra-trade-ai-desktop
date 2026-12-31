"""LLM service exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.llm.adapters import LlmClient as LlmClient
    from astra_trade.backend.modules.llm.constants import TASK_CHAT as TASK_CHAT
    from astra_trade.backend.modules.llm.constants import TASK_CHAT_AUX as TASK_CHAT_AUX
    from astra_trade.backend.modules.llm.constants import (
        TASK_MARKET_ANALYSIS as TASK_MARKET_ANALYSIS,
    )
    from astra_trade.backend.modules.llm.constants import (
        TASK_STRATEGY_DECISION as TASK_STRATEGY_DECISION,
    )
    from astra_trade.backend.modules.llm.constants import TASK_TOOL_CALL as TASK_TOOL_CALL
    from astra_trade.backend.modules.llm.constants import get_ai_task_codes as get_ai_task_codes
    from astra_trade.backend.modules.llm.constants import (
        resolve_reasoning_effort as resolve_reasoning_effort,
    )
    from astra_trade.backend.modules.llm.errors import LlmError as LlmError
    from astra_trade.backend.modules.llm.errors import LlmInvalidResponse as LlmInvalidResponse
    from astra_trade.backend.modules.llm.models.dto import AIModelConfig as AIModelConfig
    from astra_trade.backend.modules.llm.models.dto import AIProviderConfig as AIProviderConfig
    from astra_trade.backend.modules.llm.models.dto import ModelResponse as ModelResponse
    from astra_trade.backend.modules.llm.service.config_service import (
        LlmConfigNotFoundError as LlmConfigNotFoundError,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        bind_ai_task as bind_ai_task,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        delete_ai_model as delete_ai_model,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        delete_ai_provider as delete_ai_provider,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        ensure_ai_model_exists as ensure_ai_model_exists,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        get_agent_config as get_agent_config,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        list_ai_models as list_ai_models,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        list_ai_providers as list_ai_providers,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        list_ai_tasks as list_ai_tasks,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        save_ai_model as save_ai_model,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        save_ai_provider as save_ai_provider,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        set_default_ai_model as set_default_ai_model,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        test_ai_model as test_ai_model,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        test_ai_provider as test_ai_provider,
    )
    from astra_trade.backend.modules.llm.service.config_service import (
        update_agent_config as update_agent_config,
    )
    from astra_trade.backend.modules.llm.service.llm_service import (
        AgentConfigService as AgentConfigService,
    )
    from astra_trade.backend.modules.llm.service.llm_service import (
        TaskBindingConfigService as TaskBindingConfigService,
    )
    from astra_trade.backend.modules.llm.service.model_service import (
        ModelConfigService as ModelConfigService,
    )
    from astra_trade.backend.modules.llm.service.provider_service import (
        ProviderConfigService as ProviderConfigService,
    )
    from astra_trade.backend.modules.llm.service.router_service import LlmRouter as LlmRouter
    from astra_trade.backend.modules.llm.service.router_service import TaskRoute as TaskRoute

_EXPORT_MODULES: dict[str, str] = {
    "AIModelConfig": "astra_trade.backend.modules.llm.models.dto",
    "AIProviderConfig": "astra_trade.backend.modules.llm.models.dto",
    "AgentConfigService": "astra_trade.backend.modules.llm.service.llm_service",
    "LlmClient": "astra_trade.backend.modules.llm.adapters",
    "LlmConfigNotFoundError": "astra_trade.backend.modules.llm.service.config_service",
    "LlmError": "astra_trade.backend.modules.llm.errors",
    "LlmInvalidResponse": "astra_trade.backend.modules.llm.errors",
    "LlmRouter": "astra_trade.backend.modules.llm.service.router_service",
    "ModelConfigService": "astra_trade.backend.modules.llm.service.model_service",
    "ModelResponse": "astra_trade.backend.modules.llm.models.dto",
    "ProviderConfigService": "astra_trade.backend.modules.llm.service.provider_service",
    "TASK_CHAT": "astra_trade.backend.modules.llm.constants",
    "TASK_CHAT_AUX": "astra_trade.backend.modules.llm.constants",
    "TASK_MARKET_ANALYSIS": "astra_trade.backend.modules.llm.constants",
    "TASK_STRATEGY_DECISION": "astra_trade.backend.modules.llm.constants",
    "TASK_TOOL_CALL": "astra_trade.backend.modules.llm.constants",
    "TaskBindingConfigService": "astra_trade.backend.modules.llm.service.llm_service",
    "TaskRoute": "astra_trade.backend.modules.llm.service.router_service",
    "bind_ai_task": "astra_trade.backend.modules.llm.service.config_service",
    "delete_ai_model": "astra_trade.backend.modules.llm.service.config_service",
    "delete_ai_provider": "astra_trade.backend.modules.llm.service.config_service",
    "ensure_ai_model_exists": "astra_trade.backend.modules.llm.service.config_service",
    "get_agent_config": "astra_trade.backend.modules.llm.service.config_service",
    "get_ai_task_codes": "astra_trade.backend.modules.llm.constants",
    "resolve_reasoning_effort": "astra_trade.backend.modules.llm.constants",
    "list_ai_models": "astra_trade.backend.modules.llm.service.config_service",
    "list_ai_providers": "astra_trade.backend.modules.llm.service.config_service",
    "list_ai_tasks": "astra_trade.backend.modules.llm.service.config_service",
    "save_ai_model": "astra_trade.backend.modules.llm.service.config_service",
    "save_ai_provider": "astra_trade.backend.modules.llm.service.config_service",
    "set_default_ai_model": "astra_trade.backend.modules.llm.service.config_service",
    "test_ai_model": "astra_trade.backend.modules.llm.service.config_service",
    "test_ai_provider": "astra_trade.backend.modules.llm.service.config_service",
    "update_agent_config": "astra_trade.backend.modules.llm.service.config_service",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "TASK_CHAT",
    "TASK_CHAT_AUX",
    "TASK_MARKET_ANALYSIS",
    "TASK_STRATEGY_DECISION",
    "TASK_TOOL_CALL",
    "AIModelConfig",
    "AIProviderConfig",
    "AgentConfigService",
    "LlmClient",
    "LlmConfigNotFoundError",
    "LlmError",
    "LlmInvalidResponse",
    "LlmRouter",
    "ModelConfigService",
    "ModelResponse",
    "ProviderConfigService",
    "TaskBindingConfigService",
    "TaskRoute",
    "bind_ai_task",
    "delete_ai_model",
    "delete_ai_provider",
    "ensure_ai_model_exists",
    "get_agent_config",
    "get_ai_task_codes",
    "list_ai_models",
    "list_ai_providers",
    "list_ai_tasks",
    "resolve_reasoning_effort",
    "save_ai_model",
    "save_ai_provider",
    "set_default_ai_model",
    "test_ai_model",
    "test_ai_provider",
    "update_agent_config",
]
