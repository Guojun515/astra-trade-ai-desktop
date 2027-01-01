"""AI Provider、模型、任务绑定与 Agent 配置仓储。"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.infra.security import SecretBox, mask_secret
from astra_trade.backend.modules.llm.constants import get_ai_task_codes
from astra_trade.backend.modules.llm.models.dto import (
    AIModelConfig,
    AIProviderConfig,
    AITaskBindingConfig,
)
from astra_trade.backend.modules.llm.models.entity import (
    AgentConfig,
    AIModel,
    AIProvider,
    AITaskBinding,
)
from astra_trade.common.domain.agent import AgentRuntimeConfig, AgentTradeMode
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.time import utc_now_ms


class AIProviderRepository(BaseRepository[AIProvider]):
    """模型服务供应商仓储。"""

    model = AIProvider

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        secret_box: SecretBox | None = None,
    ) -> None:
        """绑定会话工厂与加密器。"""
        super().__init__(session_factory)
        self._session_factory = session_factory
        self._secrets = secret_box or SecretBox.from_settings()

    async def list(self, *, include_secret: bool = False) -> list[AIProviderConfig]:  # type: ignore[override]
        """列出全部供应商。"""
        async with self._session_factory() as session:
            rows = await session.scalars(select(AIProvider).order_by(AIProvider.created_at_ms))
            return [self._to_config(row, include_secret=include_secret) for row in rows]

    async def get(
        self, provider_id: str, *, include_secret: bool = False
    ) -> AIProviderConfig | None:
        """按 provider_id 查询。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(AIProvider).where(AIProvider.provider_id == provider_id)
            )
            return self._to_config(row, include_secret=include_secret) if row else None

    async def save(
        self,
        *,
        provider_id: str | None = None,
        name: str,
        provider_type: str,
        base_url: str,
        api_key: str | None = None,
        timeout_seconds: float = 30.0,
        extra: dict[str, Any] | None = None,
        enabled: bool = True,
    ) -> AIProviderConfig:
        """创建或更新供应商。

        ``api_key=None`` 表示保留旧 Key；空字符串表示清除 Key。
        """
        now_ms = utc_now_ms()
        async with self._session_factory() as session:
            row = None
            if provider_id:
                row = await session.scalar(
                    select(AIProvider).where(AIProvider.provider_id == provider_id)
                )
            if row is None:
                row = AIProvider(
                    provider_id=provider_id or new_id("prov"),
                    created_at_ms=now_ms,
                )
                session.add(row)
            row.name = name
            row.provider_type = provider_type
            row.base_url = base_url
            row.timeout_seconds = Decimal(str(timeout_seconds))
            row.extra_json = json.dumps(extra or {}, ensure_ascii=False, default=str)
            row.enabled = enabled
            row.updated_at_ms = now_ms
            if api_key is not None:
                row.api_key_ciphertext = self._secrets.encrypt(api_key)
                row.api_key_hint = mask_secret(api_key)
            await session.commit()
            return self._to_config(row, include_secret=False)

    async def delete(self, provider_id: str) -> None:
        """删除供应商，并级联删除其模型与相关任务绑定。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(AIProvider).where(AIProvider.provider_id == provider_id)
            )
            if row is None:
                raise KeyError(f"Provider 不存在: {provider_id}")
            model_ids = list(
                await session.scalars(
                    select(AIModel.model_id).where(AIModel.provider_id == provider_id)
                )
            )
            if model_ids:
                await session.execute(
                    delete(AITaskBinding).where(AITaskBinding.model_id.in_(model_ids))
                )
                await session.execute(delete(AIModel).where(AIModel.provider_id == provider_id))
            await session.delete(row)
            await session.commit()

    def _to_config(self, row: AIProvider, *, include_secret: bool) -> AIProviderConfig:
        """把 ORM 行转换为 DTO。"""
        try:
            extra = json.loads(row.extra_json)
        except (ValueError, TypeError):
            extra = {}
        api_key = ""
        if include_secret and row.api_key_ciphertext:
            api_key = self._secrets.decrypt(row.api_key_ciphertext)
        return AIProviderConfig(
            provider_id=row.provider_id,
            name=row.name,
            provider_type=row.provider_type,
            base_url=row.base_url,
            timeout_seconds=float(row.timeout_seconds),
            enabled=row.enabled,
            extra=extra if isinstance(extra, dict) else {},
            api_key=api_key,
            api_key_hint=row.api_key_hint,
        )


class AIModelRepository(BaseRepository[AIModel]):
    """供应商下的模型仓储。"""

    model = AIModel

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定会话工厂。"""
        super().__init__(session_factory)
        self._session_factory = session_factory

    async def list(self, *, provider_id: str | None = None) -> list[AIModelConfig]:  # type: ignore[override]
        """列出模型；可按供应商过滤。"""
        statement = select(AIModel).order_by(AIModel.created_at_ms)
        if provider_id:
            statement = statement.where(AIModel.provider_id == provider_id)
        async with self._session_factory() as session:
            rows = await session.scalars(statement)
            return [self._to_config(row) for row in rows]

    async def get(self, model_id: str) -> AIModelConfig | None:
        """按 model_id 查询。"""
        async with self._session_factory() as session:
            row = await session.scalar(select(AIModel).where(AIModel.model_id == model_id))
            return self._to_config(row) if row else None

    async def get_default(self) -> AIModelConfig | None:
        """读取默认模型；没有默认时取第一个启用的。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(AIModel)
                .where(AIModel.enabled.is_(True))
                .order_by(AIModel.is_default.desc(), AIModel.created_at_ms)
                .limit(1)
            )
            return self._to_config(row) if row else None

    async def save(
        self,
        *,
        model_id: str | None = None,
        provider_id: str,
        model_name: str,
        display_name: str = "",
        max_tokens: int = 2048,
        temperature: float = 0.2,
        supports_tools: bool = True,
        supports_vision: bool = False,
        supports_stream: bool = True,
        context_window: int = 65536,
        extra: dict[str, Any] | None = None,
        enabled: bool = True,
        is_default: bool = False,
    ) -> AIModelConfig:
        """创建或更新模型。

        Raises:
            KeyError: 所属供应商不存在。
        """
        now_ms = utc_now_ms()
        async with self._session_factory() as session:
            provider = await session.scalar(
                select(AIProvider).where(AIProvider.provider_id == provider_id)
            )
            if provider is None:
                raise KeyError(f"Provider 不存在: {provider_id}")
            row = None
            if model_id:
                row = await session.scalar(select(AIModel).where(AIModel.model_id == model_id))
            if row is None:
                row = AIModel(
                    model_id=model_id or new_id("model"),
                    created_at_ms=now_ms,
                )
                session.add(row)
            row.provider_id = provider_id
            row.model_name = model_name
            row.display_name = display_name
            row.max_tokens = max_tokens
            row.temperature = Decimal(str(temperature))
            row.supports_tools = bool(supports_tools)
            row.supports_vision = bool(supports_vision)
            row.supports_stream = bool(supports_stream)
            row.context_window = max(1024, int(context_window))
            row.extra_json = json.dumps(extra or {}, ensure_ascii=False, default=str)
            if is_default:
                provider_enabled = await session.scalar(
                    select(AIProvider.enabled).where(AIProvider.provider_id == provider_id)
                )
                if not provider_enabled:
                    raise ValueError(f"模型所属供应商未启用，不能设为默认: {model_name}")
            row.enabled = enabled
            row.is_default = is_default
            row.updated_at_ms = now_ms
            if is_default:
                await session.execute(
                    update(AIModel).where(AIModel.model_id != row.model_id).values(is_default=False)
                )
            await session.commit()
            return self._to_config(row)

    async def set_default(self, model_id: str) -> AIModelConfig:
        """设置默认模型。"""
        async with self._session_factory() as session:
            row = await session.scalar(select(AIModel).where(AIModel.model_id == model_id))
            if row is None:
                raise KeyError(f"模型不存在: {model_id}")
            provider_enabled = await session.scalar(
                select(AIProvider.enabled).where(AIProvider.provider_id == row.provider_id)
            )
            if not provider_enabled:
                raise ValueError(f"模型所属供应商未启用，不能设为默认: {row.model_name}")
            await session.execute(update(AIModel).values(is_default=False))
            row.is_default = True
            row.enabled = True
            row.updated_at_ms = utc_now_ms()
            await session.commit()
            return self._to_config(row)

    async def delete(self, model_id: str) -> None:
        """删除模型，并清理指向它的任务绑定。"""
        async with self._session_factory() as session:
            row = await session.scalar(select(AIModel).where(AIModel.model_id == model_id))
            if row is None:
                raise KeyError(f"模型不存在: {model_id}")
            await session.execute(delete(AITaskBinding).where(AITaskBinding.model_id == model_id))
            await session.delete(row)
            await session.commit()

    def _to_config(self, row: AIModel) -> AIModelConfig:
        """把 ORM 行转换为 DTO。"""
        try:
            extra = json.loads(row.extra_json)
        except (ValueError, TypeError):
            extra = {}
        return AIModelConfig(
            model_id=row.model_id,
            provider_id=row.provider_id,
            model_name=row.model_name,
            display_name=row.display_name,
            max_tokens=row.max_tokens,
            temperature=row.temperature,
            supports_tools=bool(getattr(row, "supports_tools", True)),
            supports_vision=bool(getattr(row, "supports_vision", False)),
            supports_stream=bool(getattr(row, "supports_stream", True)),
            context_window=int(getattr(row, "context_window", 65536) or 65536),
            enabled=row.enabled,
            is_default=row.is_default,
            extra=extra if isinstance(extra, dict) else {},
        )


class AITaskBindingRepository(BaseRepository[AITaskBinding]):
    """任务与模型绑定仓储。"""

    model = AITaskBinding

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定会话工厂。"""
        super().__init__(session_factory)
        self._session_factory = session_factory

    async def list(self) -> list[AITaskBindingConfig]:  # type: ignore[override]
        """列出全部任务绑定。"""
        async with self._session_factory() as session:
            rows = await session.scalars(select(AITaskBinding).order_by(AITaskBinding.task))
            return [AITaskBindingConfig(task=row.task, model_id=row.model_id) for row in rows]

    async def bind(self, task: str, model_id: str | None) -> AITaskBindingConfig | None:
        """绑定任务到模型；``model_id`` 为空时解除绑定。

        Raises:
            ValueError: 任务未注册、模型未启用或模型所属供应商未启用。
            KeyError: 模型不存在。
        """
        if task not in get_ai_task_codes():
            raise ValueError(f"未知任务: {task}")
        async with self._session_factory() as session:
            row = await session.scalar(select(AITaskBinding).where(AITaskBinding.task == task))
            if not model_id:
                if row is not None:
                    await session.delete(row)
                    await session.commit()
                return None
            model = await session.scalar(select(AIModel).where(AIModel.model_id == model_id))
            if model is None:
                raise KeyError(f"模型不存在: {model_id}")
            if not model.enabled:
                raise ValueError(f"模型未启用，不能绑定任务: {model.model_name}")
            provider_enabled = await session.scalar(
                select(AIProvider.enabled).where(AIProvider.provider_id == model.provider_id)
            )
            if not provider_enabled:
                raise ValueError(f"模型所属供应商未启用，不能绑定任务: {model.model_name}")
            if row is None:
                row = AITaskBinding(task=task, model_id=model_id)
                session.add(row)
            else:
                row.model_id = model_id
            row.updated_at_ms = utc_now_ms()
            await session.commit()
            return AITaskBindingConfig(task=row.task, model_id=row.model_id)


class AgentConfigRepository(BaseRepository[AgentConfig]):
    """Agent 单例配置仓储。"""

    model = AgentConfig

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定会话工厂。"""
        super().__init__(session_factory)
        self._session_factory = session_factory

    async def get(self) -> AgentRuntimeConfig:
        """读取配置；不存在时返回默认值。"""
        async with self._session_factory() as session:
            row = await session.get(AgentConfig, 1)
            if row is None:
                return AgentRuntimeConfig()
            try:
                symbols = tuple(str(item) for item in json.loads(row.symbols_json))
            except (ValueError, TypeError):
                symbols = ("BTC-USDT", "ETH-USDT")
            return AgentRuntimeConfig(
                enabled=row.enabled,
                interval_seconds=float(row.interval_seconds),
                symbols=symbols,
                max_tool_calls=row.max_tool_calls,
                trade_mode=AgentTradeMode.normalize(row.trade_mode),
            )

    async def save(self, config: AgentRuntimeConfig) -> AgentRuntimeConfig:
        """保存 Agent 配置。"""
        async with self._session_factory() as session:
            row = await session.get(AgentConfig, 1)
            if row is None:
                row = AgentConfig(id=1)
                session.add(row)
            row.enabled = config.enabled
            row.interval_seconds = Decimal(str(config.interval_seconds))
            row.symbols_json = json.dumps(list(config.symbols), ensure_ascii=False)
            row.trade_mode = AgentTradeMode.normalize(config.trade_mode).value
            row.max_tool_calls = config.max_tool_calls
            row.updated_at_ms = utc_now_ms()
            await session.commit()
        return config


__all__ = [
    "AIModelRepository",
    "AIProviderRepository",
    "AITaskBindingRepository",
    "AgentConfigRepository",
]
