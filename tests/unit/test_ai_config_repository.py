"""AI 供应商、模型、任务绑定与 Agent 配置仓储测试。"""

from __future__ import annotations

from pathlib import Path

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


async def test_intel_reload_llm_switches_from_binding_to_current_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """舆情解绑后调用 reload_llm 即改用当前默认模型，且不重启资讯源调度器。"""
    from types import SimpleNamespace

    from astra_trade.backend.modules.intel.service import intel_service as intel_module

    old_model = SimpleNamespace(
        model_id="m_old",
        model_name="wb-cn/kimi-k3.2-flash",
        provider_id="p_local",
        enabled=True,
        is_default=False,
    )
    default_model = SimpleNamespace(
        model_id="m_default",
        model_name="deepseek-v4-flash",
        provider_id="p_deepseek",
        enabled=True,
        is_default=True,
    )
    provider = SimpleNamespace(provider_id="p_local", enabled=True)
    default_provider = SimpleNamespace(provider_id="p_deepseek", enabled=True)
    bindings = [SimpleNamespace(task="sentiment_analysis", model_id="m_old")]

    class _Repo:
        def __init__(self, value: object) -> None:
            self._value = value

        async def list(self, **kwargs: object) -> object:
            return self._value() if callable(self._value) else self._value

    runtime = intel_module.IntelRuntime.__new__(intel_module.IntelRuntime)
    runtime.provider_repository = _Repo([provider, default_provider])
    runtime.model_repository = _Repo([old_model, default_model])
    runtime.binding_repository = _Repo(lambda: list(bindings))
    runtime.intel_repository = object()
    runtime.derivative_repository = None
    runtime._prompt_provider = object()
    runtime._on_model_call = None
    scheduler = object()
    runtime._scheduler = scheduler  # type: ignore[assignment]

    monkeypatch.setattr(
        intel_module,
        "create_llm_client",
        lambda _provider, model: SimpleNamespace(model=model.model_name),
    )

    await runtime.reload_llm()
    assert runtime._llm_tagger._model_name == "wb-cn/kimi-k3.2-flash"

    bindings.clear()
    await runtime.reload_llm()

    assert runtime._llm_tagger._model_name == "deepseek-v4-flash"
    assert runtime._narrative_gen._model_name == "deepseek-v4-flash"
    assert runtime._aggregator._narrative is runtime._narrative_gen
    assert runtime._scheduler is scheduler


def test_ai_task_and_default_model_apis_reload_intel_llm(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """解绑舆情模型或修改全局默认模型接口都会刷新舆情运行时缓存。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from astra_trade.backend.infra.context import GatewayContext
    from astra_trade.backend.infra.events import EventHub
    from astra_trade.backend.modules.llm.api import models as models_api
    from astra_trade.backend.modules.llm.api import tasks as tasks_api
    from astra_trade.common.config.settings import Settings

    agent_reload = AsyncMock()
    intel_reload_llm = AsyncMock()
    intel_full_reload = AsyncMock()
    ctx = GatewayContext(
        settings=Settings(logs_dir=tmp_path),
        manager=None,
        token="test-token",
        agent_runtime=SimpleNamespace(reload=agent_reload),
        intel_runtime=SimpleNamespace(
            reload_llm=intel_reload_llm,
            reload=intel_full_reload,
        ),
        hub=EventHub(),
    )
    app = FastAPI()
    app.include_router(tasks_api.build_tasks_router(ctx, app))
    app.include_router(models_api.build_models_router(ctx, app))
    app.dependency_overrides[ctx.require_token] = lambda: None

    async def _bind(task: str, body: dict) -> dict:
        return {"task": task, "model_id": body.get("model_id")}

    async def _set_default(model_id: str) -> dict:
        return {"model_id": model_id, "is_default": True}

    monkeypatch.setattr(tasks_api._service, "bind_ai_task", _bind)
    monkeypatch.setattr(models_api._service, "set_default_ai_model", _set_default)

    with TestClient(app) as client:
        response = client.put("/api/ai/tasks/sentiment_analysis", json={"model_id": None})
        assert response.status_code == 200
        response = client.post("/api/ai/models/model_default/default")
        assert response.status_code == 200

    assert agent_reload.await_count == 2
    assert intel_reload_llm.await_count == 2
    intel_full_reload.assert_not_awaited()


async def test_task_binding_rejects_disabled_model_and_disabled_provider(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """未启用模型、所属供应商未启用的模型均不能绑定到任务，原绑定不被破坏。"""
    from astra_trade.common.domain.ai_tasks import register_ai_task

    register_ai_task("sentiment_analysis", "舆情打标与总结")
    providers = _provider_repository(session_factory)
    models = AIModelRepository(session_factory)
    bindings = AITaskBindingRepository(session_factory)
    provider_on = await providers.save(
        name="EnabledProvider", provider_type="openai_compatible", base_url="u1", enabled=True
    )
    provider_off = await providers.save(
        name="DisabledProvider", provider_type="openai_compatible", base_url="u2", enabled=False
    )
    enabled_model = await models.save(
        provider_id=provider_on.provider_id, model_name="enabled-model", enabled=True
    )
    disabled_model = await models.save(
        provider_id=provider_on.provider_id, model_name="disabled-model", enabled=False
    )
    disabled_provider_model = await models.save(
        provider_id=provider_off.provider_id, model_name="provider-off-model", enabled=True
    )

    await bindings.bind("sentiment_analysis", enabled_model.model_id)

    with pytest.raises(ValueError, match="模型未启用"):
        await bindings.bind("sentiment_analysis", disabled_model.model_id)
    with pytest.raises(ValueError, match="供应商未启用"):
        await bindings.bind("sentiment_analysis", disabled_provider_model.model_id)
    assert (await bindings.list())[0].model_id == enabled_model.model_id

    assert await bindings.bind("sentiment_analysis", None) is None


def test_bind_ai_task_api_returns_400_for_disabled_model_without_reloading(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """API 将模型未启用校验错误转换为 HTTP 400，且不触发运行时重载。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from astra_trade.backend.infra.context import GatewayContext
    from astra_trade.backend.infra.events import EventHub
    from astra_trade.backend.modules.llm.api import tasks as tasks_api
    from astra_trade.common.config.settings import Settings

    ctx = GatewayContext(
        settings=Settings(logs_dir=tmp_path),
        manager=None,
        token="test-token",
        agent_runtime=None,
        hub=EventHub(),
    )
    app = FastAPI()
    app.include_router(tasks_api.build_tasks_router(ctx, app))
    app.dependency_overrides[ctx.require_token] = lambda: None

    async def _reject(_task: str, _body: dict) -> dict:
        raise ValueError("模型未启用，不能绑定任务: disabled-model")

    monkeypatch.setattr(tasks_api._service, "bind_ai_task", _reject)
    with TestClient(app) as client:
        response = client.put(
            "/api/ai/tasks/sentiment_analysis", json={"model_id": "model_disabled"}
        )

    assert response.status_code == 400
    assert "模型未启用" in response.json()["detail"]


@pytest.mark.asyncio
async def test_disabled_provider_model_cannot_be_default(tmp_path: Path) -> None:
    """所属供应商未启用时，set_default 与 save(is_default=True) 都必须拒绝。"""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from astra_trade.backend.infra.db import Base
    from astra_trade.backend.modules.llm.repository.llm_repository import (
        AIModelRepository,
        AIProviderRepository,
    )

    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    prov_repo = AIProviderRepository(sf)
    model_repo = AIModelRepository(sf)

    disabled_prov = await prov_repo.save(
        name="OffProvider",
        provider_type="openai_compatible",
        base_url="http://127.0.0.1:9999/v1",
        api_key="sk-test",
        enabled=False,
    )
    model = await model_repo.save(
        provider_id=disabled_prov.provider_id,
        model_name="off-model",
        enabled=True,
        is_default=False,
    )
    with pytest.raises(ValueError, match="供应商未启用"):
        await model_repo.set_default(model.model_id)
    with pytest.raises(ValueError, match="供应商未启用"):
        await model_repo.save(
            model_id=model.model_id,
            provider_id=disabled_prov.provider_id,
            model_name="off-model",
            enabled=True,
            is_default=True,
        )
    await engine.dispose()
