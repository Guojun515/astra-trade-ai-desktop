"""AI 供应商、模型、任务绑定与 Agent 配置仓储测试。"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.security.secrets import SecretBox, generate_fernet_key
from astra_trade.backend.modules.llm.constants import (
    TASK_MARKET_ANALYSIS,
    TASK_STRATEGY_DECISION,
    TASK_TOOL_CALL,
)
from astra_trade.backend.modules.llm.repository.llm_repository import (
    AgentConfigRepository,
    AIModelRepository,
    AIProviderRepository,
    AITaskBindingRepository,
)
from astra_trade.common.domain.agent import AgentRuntimeConfig


def _provider_repository(
    session_factory: async_sessionmaker[AsyncSession],
) -> AIProviderRepository:
    """创建使用临时密钥的供应商仓储。"""
    return AIProviderRepository(session_factory, secret_box=SecretBox(generate_fernet_key()))


async def test_provider_api_key_is_encrypted(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证 Provider Key 只保存密文，列表不泄露明文。"""
    repository = _provider_repository(session_factory)
    created = await repository.save(
        name="Custom",
        provider_type="openai_compatible",
        base_url="http://localhost:11434/v1",
        api_key="sk-test-1234567890",
    )
    assert created.api_key_hint == "sk-t****7890"

    listed = await repository.list()
    assert listed[0].api_key == ""
    full = await repository.get(created.provider_id, include_secret=True)
    assert full is not None
    assert full.api_key == "sk-test-1234567890"


async def test_provider_only_keeps_connection_fields(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证供应商不再承载模型、采样参数与默认标记。"""
    repository = _provider_repository(session_factory)
    created = await repository.save(
        name="A", provider_type="openai_compatible", base_url="https://api.deepseek.com"
    )
    assert created.timeout_seconds == 30.0
    assert created.enabled is True
    for removed in ("model", "max_tokens", "temperature", "is_default"):
        assert not hasattr(created, removed)


async def test_provider_delete_cascades_models_and_bindings(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证删除供应商会级联删除其模型与相关任务绑定。"""
    providers = _provider_repository(session_factory)
    models = AIModelRepository(session_factory)
    bindings = AITaskBindingRepository(session_factory)

    first = await providers.save(name="A", provider_type="openai_compatible", base_url="u")
    second = await providers.save(name="B", provider_type="openai_compatible", base_url="u")
    model = await models.save(provider_id=first.provider_id, model_name="qwen", is_default=True)
    await models.save(provider_id=second.provider_id, model_name="llama")
    await bindings.bind(TASK_MARKET_ANALYSIS, model.model_id)

    await providers.delete(first.provider_id)
    assert await providers.get(first.provider_id) is None
    assert [item.provider_id for item in await models.list()] == [second.provider_id]
    assert await bindings.list() == []

    await providers.delete(second.provider_id)
    assert await providers.list() == []
    assert await models.list() == []

    with pytest.raises(KeyError):
        await providers.delete(first.provider_id)


async def test_provider_supports_multiple_models_with_single_default(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证同一供应商可添加多个模型，且只有一个默认模型。"""
    providers = _provider_repository(session_factory)
    models = AIModelRepository(session_factory)
    provider = await providers.save(
        name="DeepSeek", provider_type="openai_compatible", base_url="https://api.deepseek.com"
    )

    chat = await models.save(
        provider_id=provider.provider_id,
        model_name="deepseek-chat",
        max_tokens=4096,
        temperature=0.3,
        is_default=True,
    )
    reasoner = await models.save(
        provider_id=provider.provider_id,
        model_name="deepseek-reasoner",
        display_name="推理模型",
        is_default=True,
    )

    assert chat.label == "deepseek-chat"
    assert reasoner.label == "推理模型"
    listed = await models.list(provider_id=provider.provider_id)
    assert {item.model_name for item in listed} == {"deepseek-chat", "deepseek-reasoner"}

    default = await models.get_default()
    assert default is not None
    assert default.model_id == reasoner.model_id
    refreshed = await models.get(chat.model_id)
    assert refreshed is not None
    assert refreshed.is_default is False
    assert refreshed.max_tokens == 4096

    with pytest.raises(KeyError):
        await models.save(provider_id="prov_missing", model_name="x")


async def test_task_binding_roundtrip(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证任务可以绑定到不同模型，并支持覆盖与解除绑定。"""
    providers = _provider_repository(session_factory)
    models = AIModelRepository(session_factory)
    bindings = AITaskBindingRepository(session_factory)
    provider = await providers.save(
        name="DeepSeek", provider_type="openai_compatible", base_url="u"
    )
    fast = await models.save(
        provider_id=provider.provider_id, model_name="deepseek-chat", is_default=True
    )
    smart = await models.save(provider_id=provider.provider_id, model_name="deepseek-reasoner")

    await bindings.bind(TASK_MARKET_ANALYSIS, fast.model_id)
    await bindings.bind(TASK_STRATEGY_DECISION, smart.model_id)
    bound = {item.task: item.model_id for item in await bindings.list()}
    assert bound == {
        TASK_MARKET_ANALYSIS: fast.model_id,
        TASK_STRATEGY_DECISION: smart.model_id,
    }

    # 重新绑定覆盖旧值。
    await bindings.bind(TASK_MARKET_ANALYSIS, smart.model_id)
    assert {item.task: item.model_id for item in await bindings.list()} == {
        TASK_MARKET_ANALYSIS: smart.model_id,
        TASK_STRATEGY_DECISION: smart.model_id,
    }

    # 解除绑定后任务回退到默认模型。
    assert await bindings.bind(TASK_MARKET_ANALYSIS, None) is None
    assert [item.task for item in await bindings.list()] == [TASK_STRATEGY_DECISION]

    with pytest.raises(ValueError):
        await bindings.bind("unknown_task", smart.model_id)
    with pytest.raises(KeyError):
        await bindings.bind(TASK_TOOL_CALL, "model_missing")


async def test_model_delete_clears_task_bindings(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证删除模型会清理指向它的任务绑定。"""
    providers = _provider_repository(session_factory)
    models = AIModelRepository(session_factory)
    bindings = AITaskBindingRepository(session_factory)
    provider = await providers.save(
        name="DeepSeek", provider_type="openai_compatible", base_url="u"
    )
    model = await models.save(
        provider_id=provider.provider_id, model_name="deepseek-chat", is_default=True
    )
    await bindings.bind(TASK_TOOL_CALL, model.model_id)

    await models.delete(model.model_id)

    assert await models.get(model.model_id) is None
    assert await bindings.list() == []
    with pytest.raises(KeyError):
        await models.delete(model.model_id)


async def test_agent_config_roundtrip(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证 Agent 配置持久化。"""
    repository = AgentConfigRepository(session_factory)
    saved = await repository.save(
        AgentRuntimeConfig(
            enabled=True,
            interval_seconds=120,
            symbols=("BTC-USDT", "SOL-USDT"),
            max_tool_calls=5,
        )
    )
    loaded = await repository.get()
    assert saved == loaded
    assert loaded.symbols == ("BTC-USDT", "SOL-USDT")
    assert not hasattr(loaded, "provider_id")


async def test_dynamic_ai_task_binding_roundtrip(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证动态注册的任务（如 sentiment_analysis）可正常绑定与解绑，未注册任务仍报错。"""
    from astra_trade.common.domain.ai_tasks import register_ai_task

    register_ai_task("sentiment_analysis", "舆情打标与总结")
    providers = _provider_repository(session_factory)
    models = AIModelRepository(session_factory)
    bindings = AITaskBindingRepository(session_factory)
    provider = await providers.save(
        name="Gemini", provider_type="openai_compatible", base_url="u"
    )
    model = await models.save(
        provider_id=provider.provider_id, model_name="gemini-helium", is_default=True
    )

    bound = await bindings.bind("sentiment_analysis", model.model_id)
    assert bound is not None
    assert bound.task == "sentiment_analysis"
    assert bound.model_id == model.model_id
    assert await bindings.bind("sentiment_analysis", None) is None
    with pytest.raises(ValueError, match="未知任务"):
        await bindings.bind("nonexistent_task", model.model_id)
