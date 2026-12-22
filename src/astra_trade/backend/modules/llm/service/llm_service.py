"""LLM 任务绑定、Agent 配置与调用日志辅助服务。"""

from __future__ import annotations

from typing import Any

from astra_trade.backend.modules.llm.models.dto import AITaskBindingConfig
from astra_trade.backend.modules.llm.repository import (
    AgentConfigRepository,
    AITaskBindingRepository,
)
from astra_trade.common.domain.agent import AgentRuntimeConfig


class TaskBindingConfigService:
    """AI 任务模型绑定服务（对外封装仓储）。"""

    def __init__(self, session_factory: Any | None = None) -> None:
        """绑定主库或指定会话工厂。"""
        self._repository = (
            AITaskBindingRepository(session_factory)
            if session_factory is not None
            else AITaskBindingRepository.default()
        )

    async def list(self) -> list[AITaskBindingConfig]:
        """列出全部任务绑定。"""
        return await self._repository.list()

    async def bind(self, task: str, model_id: str | None) -> AITaskBindingConfig | None:
        """绑定任务到模型。"""
        return await self._repository.bind(task, model_id)


class AgentConfigService:
    """Agent 运行配置服务（对外封装仓储）。"""

    def __init__(self, session_factory: Any | None = None) -> None:
        """绑定主库或指定会话工厂。"""
        self._repository = (
            AgentConfigRepository(session_factory)
            if session_factory is not None
            else AgentConfigRepository.default()
        )

    async def get(self) -> AgentRuntimeConfig:
        """读取 Agent 配置。"""
        return await self._repository.get()

    async def save(self, config: AgentRuntimeConfig) -> AgentRuntimeConfig:
        """保存 Agent 配置。"""
        return await self._repository.save(config)


def _ai_task_repository() -> AITaskBindingRepository:
    """延迟创建任务绑定仓储。"""
    return AITaskBindingRepository.default()


def _agent_config_repository() -> AgentConfigRepository:
    """延迟创建 Agent 配置仓储。"""
    return AgentConfigRepository.default()
