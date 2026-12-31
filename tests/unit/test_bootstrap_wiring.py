"""单后台启动器进程内装配端到端测试。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select

from astra_trade.backend.bootstrap import BackendBootstrap
from astra_trade.backend.infra.db import get_sessionmaker
from astra_trade.backend.infra.db.engine import dispose_engine, get_engine
from astra_trade.backend.infra.db.model_registry import Base
from astra_trade.backend.modules.intel.models.entity.intel import IntelTriggerLog
from astra_trade.common.config import Settings, get_settings

TOKEN = "bootstrap-wiring-token"


@pytest_asyncio.fixture
async def bootstrap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[BackendBootstrap]:
    """构建绑定临时 SQLite 的单后台启动器实例。"""
    monkeypatch.setenv("ASTRA_MASTER_KEY", "test-master-key-wiring-32bytes-padding!")
    monkeypatch.setenv("ASTRA_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    await dispose_engine()
    async with get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    settings = Settings(
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        intel_enabled=True,
    )
    instance = BackendBootstrap(settings, TOKEN)
    try:
        yield instance
    finally:
        await instance.aclose()
        await dispose_engine()
        get_settings.cache_clear()


async def test_bootstrap_wires_in_process_dependencies(bootstrap: BackendBootstrap) -> None:
    """单后台启动器把交易账户服务、舆情运行时、事件发布器与异动触发回调全部装配在进程内。"""
    assert (
        bootstrap.agent_runtime._trading_service_provider
        == bootstrap.worker_runtime.account_service_for
    )
    assert bootstrap.agent_runtime._intel_service is bootstrap.intel_runtime
    assert bootstrap.intel_runtime._detector._trigger_callback is not None
    assert bootstrap.intel_runtime._on_model_call == bootstrap.agent_runtime.record_model_call
    assert bootstrap.agent_runtime._event_publisher is not None
    # 交易侧读取策略关联的 AI 决策，并在平仓/止损后直接回写 Agent 信号状态。
    assert bootstrap.worker_runtime.decision_lookup is bootstrap.agent_runtime.repository
    assert bootstrap.worker_runtime.signal_status is bootstrap.agent_runtime.signal_repository


async def test_sentiment_context_reaches_intel_runtime(bootstrap: BackendBootstrap) -> None:
    """Agent 舆情能力直接读取进程内舆情运行时快照，不触发降级。"""
    sections = await bootstrap.agent_runtime.capabilities.collect_sections(
        ["BTC-USDT"],
        bootstrap.agent_runtime.settings,
    )
    section = sections["sentiment"]
    assert isinstance(section, dict)
    assert "available" not in section
    assert section["BTC-USDT"]["label"] == "中性"
    assert section["BTC-USDT"]["composite_score"] == "0"


async def test_detector_trigger_reaches_agent_runtime(bootstrap: BackendBootstrap) -> None:
    """舆情异动检测器通过进程内回调唤醒 Agent，未启用时记录明确拒绝原因。"""
    accepted = await bootstrap.intel_runtime._detector.evaluate_and_trigger(
        watched_symbols=["BTC-USDT"],
        new_items=[
            {
                "item_id": "news-1",
                "importance": 5,
                "symbols": ["BTC-USDT"],
            }
        ],
    )
    assert accepted is False
    async with get_sessionmaker()() as session:
        row = await session.scalar(select(IntelTriggerLog).order_by(IntelTriggerLog.id.desc()))
    assert row is not None
    assert row.accepted is False
    assert row.reject_reason == "Agent 未启用或未就绪"


async def test_publish_event_reaches_market_hub(
    bootstrap: BackendBootstrap,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Agent 实时事件直接写入交易行情总线，不再经过内部 HTTP 接口。"""
    recorded: list[dict[str, Any]] = []

    async def _noop_background_market(symbols: list[str] | None = None) -> None:
        """跳过行情订阅，避免测试触发外部行情网络请求。"""
        return None

    monkeypatch.setattr(
        bootstrap.worker_runtime,
        "ensure_background_market",
        _noop_background_market,
    )
    monkeypatch.setattr(
        bootstrap.worker_runtime.market_hub,
        "publish_agent_event",
        lambda data: recorded.append(data),
    )
    payload = {"event": "signal_scan", "symbols": ["BTC-USDT"]}
    await bootstrap.agent_runtime._publish_event(payload)
    assert recorded == [payload]


async def test_agent_runtime_loads_prompt_overrides_from_db(
    bootstrap: BackendBootstrap,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AgentRuntime._configure 从主库加载提示词覆盖并注入工作流组合器。"""
    from astra_trade.backend.modules.agent.auto.service import agent_runtime as runtime_module
    from astra_trade.backend.modules.agent.prompts import PromptKind, PromptSection
    from astra_trade.backend.modules.agent.repository import PromptRepository
    from astra_trade.backend.modules.llm.models.dto import AIModelConfig, AIProviderConfig
    from astra_trade.common.domain.agent import AgentRuntimeConfig

    override_text = "自定义每日复盘模板：${fact_snapshot}"
    capability_override = "能力片段覆盖内容。"
    repository = PromptRepository(get_sessionmaker())
    await repository.upsert_override("report.daily_review", override_text, mode="replace")
    await repository.upsert_override("capability.extra", capability_override, mode="replace")

    class _FakeAgentConfigRepo:
        async def get(self) -> AgentRuntimeConfig:
            return AgentRuntimeConfig(enabled=True, symbols=("BTC-USDT",))

    class _FakeProviderRepo:
        async def list(self, *, include_secret: bool = False) -> list[AIProviderConfig]:
            return [
                AIProviderConfig(
                    provider_id="prov1",
                    name="Test",
                    provider_type="openai_compatible",
                    base_url="http://127.0.0.1",
                    api_key="key",
                    enabled=True,
                )
            ]

    class _FakeModelRepo:
        async def list(self) -> list[AIModelConfig]:
            return [
                AIModelConfig(
                    model_id="m1",
                    provider_id="prov1",
                    model_name="test-model",
                    enabled=True,
                    is_default=True,
                )
            ]

    class _FakeBindingRepo:
        async def list(self) -> list[Any]:
            return []

    class _FakeLlmClient:
        pass

    runtime = bootstrap.agent_runtime
    runtime.agent_config_repository = _FakeAgentConfigRepo()  # type: ignore[assignment]
    runtime.provider_repository = _FakeProviderRepo()  # type: ignore[assignment]
    runtime.model_repository = _FakeModelRepo()  # type: ignore[assignment]
    runtime.binding_repository = _FakeBindingRepo()  # type: ignore[assignment]
    monkeypatch.setattr(
        runtime_module, "create_llm_client", lambda _provider, _model: _FakeLlmClient()
    )
    original_register_prompts = runtime.capabilities.register_prompts

    def register_prompts_with_capability(registry: Any, settings: Any) -> None:
        """在注册能力提示词时追加一个动态能力片段，用于验证覆盖加载顺序。"""
        original_register_prompts(registry, settings)
        registry.register(
            PromptSection(
                key="capability.extra",
                target="agent.decision",
                kind=PromptKind.CAPABILITY,
                order=99,
                template="能力片段默认内容。",
            )
        )

    monkeypatch.setattr(runtime.capabilities, "register_prompts", register_prompts_with_capability)

    await runtime._configure()

    assert runtime.service is not None
    composer = runtime.service._workflow._fallback._composer
    assert composer.registry.get("report.daily_review").template == override_text
    assert composer.registry.get("capability.extra").template == capability_override

    await bootstrap.prompt_provider.refresh_overrides()
    assert bootstrap.prompt_provider.registry.get("report.daily_review").template == override_text


async def test_bootstrap_wraps_system_cleanup_job(
    bootstrap: BackendBootstrap,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bootstrap 注册并托管 system.cleanup job，可独立启停并上报状态。"""
    from astra_trade.backend.modules.system.job import SYSTEM_CLEANUP_JOB_NAME

    statuses = {item["name"]: item for item in bootstrap.job_statuses()}
    assert statuses[SYSTEM_CLEANUP_JOB_NAME]["state"] == "stopped"

    ran = asyncio.Event()

    async def fake_run_once(*, now_ms: int | None = None) -> None:
        ran.set()

    monkeypatch.setattr(bootstrap.system_cleanup_job, "run_once", fake_run_once)
    await bootstrap.start_job(SYSTEM_CLEANUP_JOB_NAME)
    await asyncio.wait_for(ran.wait(), timeout=1.0)
    statuses = {item["name"]: item for item in bootstrap.job_statuses()}
    assert statuses[SYSTEM_CLEANUP_JOB_NAME]["state"] == "running"
    await bootstrap.stop_job(SYSTEM_CLEANUP_JOB_NAME)
    statuses = {item["name"]: item for item in bootstrap.job_statuses()}
    assert statuses[SYSTEM_CLEANUP_JOB_NAME]["state"] == "stopped"


async def test_bootstrap_lifecycle_starts_and_stops_jobs(
    bootstrap: BackendBootstrap,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """start_all/stop_all 连带启停受管 job，且 job 在运行时之后启动、之前停止。"""
    from astra_trade.backend.modules.system.job import SYSTEM_CLEANUP_JOB_NAME

    events: list[str] = []
    for name, runtime in (
        ("worker", bootstrap.worker_runtime),
        ("agent", bootstrap.agent_runtime),
        ("intel", bootstrap.intel_runtime),
    ):

        async def _start(runtime_name: str = name) -> None:
            events.append(f"start:{runtime_name}")

        async def _stop(runtime_name: str = name) -> None:
            events.append(f"stop:{runtime_name}")

        monkeypatch.setattr(runtime, "start", _start)
        monkeypatch.setattr(runtime, "stop", _stop)

    job_ran = asyncio.Event()

    async def fake_run_once(*, now_ms: int | None = None) -> None:
        events.append("job:run")
        job_ran.set()

    monkeypatch.setattr(bootstrap.system_cleanup_job, "run_once", fake_run_once)
    await bootstrap.start_all()
    await asyncio.wait_for(job_ran.wait(), timeout=1.0)
    statuses = {item["name"]: item for item in bootstrap.job_statuses()}
    assert statuses[SYSTEM_CLEANUP_JOB_NAME]["state"] == "running"
    assert events[:3] == ["start:worker", "start:agent", "start:intel"]
    assert "job:run" in events[3:]

    await bootstrap.stop_all()
    statuses = {item["name"]: item for item in bootstrap.job_statuses()}
    assert statuses[SYSTEM_CLEANUP_JOB_NAME]["state"] == "stopped"
    assert events[-3:] == ["stop:intel", "stop:agent", "stop:worker"]


async def test_bootstrap_aclose_stops_relay_and_jobs(
    bootstrap: BackendBootstrap,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Aclose 同时收尾受管 job、运行时与行情中继。"""
    from astra_trade.backend.modules.system.job import SYSTEM_CLEANUP_JOB_NAME

    relay_stopped = asyncio.Event()

    async def fake_relay_stop() -> None:
        relay_stopped.set()

    monkeypatch.setattr(bootstrap.market_relay, "stop", fake_relay_stop)
    await bootstrap.aclose()
    assert relay_stopped.is_set()
    statuses = {item["name"]: item for item in bootstrap.job_statuses()}
    assert statuses[SYSTEM_CLEANUP_JOB_NAME]["state"] == "stopped"


async def test_intel_llm_tagger_and_narrative_persist_model_call_audit(
    bootstrap: BackendBootstrap,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """舆情批量打标与态势简报调用大模型时，必须以 sentiment_analysis 落入 agent_model_call。"""
    from types import SimpleNamespace

    from astra_trade.backend.modules.intel.service.pipeline.llm_tagger import LlmTagger
    from astra_trade.backend.modules.intel.service.pipeline.narrative import NarrativeGenerator

    async def _noop_publish(payload: dict[str, Any]) -> None:
        return None

    monkeypatch.setattr(bootstrap.agent_runtime, "_publish_event", _noop_publish)

    # 1) 构造一条待打标新闻并验证 LlmTagger 成功/失败调用均落库。
    await bootstrap.intel_runtime.intel_repository.insert_items(
        [
            {
                "item_id": "item_audit_1",
                "content_hash": "hash_item_audit_1",
                "source_id": "src_rss",
                "provider": "rss",
                "title": "BTC ETF 资金大幅净流入",
                "raw_content": "机构持续增持比特币现货 ETF",
                "url": "https://example.com/news/1",
                "published_at_ms": 1_798_000_000_000,
                "expires_at_ms": 1_900_000_000_000,
                "sentiment": 0.20,
                "importance": 3,
                "event_type": "macro",
                "symbols": ["BTC"],
            }
        ]
    )

    class _FakeTagClient:
        model = "gemini-sentiment"

        async def complete(self, messages: Any, **_kwargs: Any) -> Any:
            return SimpleNamespace(
                content='[{"item_id": "item_audit_1", "sentiment": 0.65, "importance": 4, '
                '"event_type": "etf", "symbols": ["BTC"], "ai_summary": "ETF 资金显著净流入"}]',
                model="gemini-sentiment",
                prompt_tokens=120,
                completion_tokens=45,
            )

    tagger = LlmTagger(
        bootstrap.intel_runtime.intel_repository,
        client=_FakeTagClient(),  # type: ignore[arg-type]
        model_id="mdl_sent_1",
        model_name="gemini-sentiment",
        prompt_provider=bootstrap.prompt_provider,
        on_model_call=bootstrap.intel_runtime._on_model_call,
    )
    updated = await tagger.tag_pending(min_importance=2)
    assert updated == 1

    # 2) 验证 NarrativeGenerator 成功与失败均落库。
    class _FakeNarrativeClient:
        model = "gemini-sentiment"
        should_fail = False

        async def complete(self, messages: Any, **_kwargs: Any) -> Any:
            if self.should_fail:
                raise RuntimeError("upstream timeout")
            return SimpleNamespace(
                content="BTC 近期 ETF 净流入强劲，资金费率温和偏正，市场情绪偏多。",
                model="gemini-sentiment",
                prompt_tokens=80,
                completion_tokens=30,
            )

    nar_client = _FakeNarrativeClient()
    narrative_gen = NarrativeGenerator(
        client=nar_client,  # type: ignore[arg-type]
        model_id="mdl_sent_1",
        model_name="gemini-sentiment",
        prompt_provider=bootstrap.prompt_provider,
        on_model_call=bootstrap.intel_runtime._on_model_call,
    )
    text, fp, called = await narrative_gen.generate_if_dirty(
        symbol="BTC-USDT",
        top_events=[
            {"item_id": "item_audit_1", "importance": 4, "sentiment": "0.65", "title": "ETF"}
        ],
        derivatives={"funding_rate": "0.0001"},
        fng_value="65",
    )
    assert called is True and fp and "ETF" in text

    nar_client.should_fail = True
    _, _, called_err = await narrative_gen.generate_if_dirty(
        symbol="ETH-USDT",
        top_events=[
            {"item_id": "item_audit_1", "importance": 4, "sentiment": "0.65", "title": "ETF"}
        ],
        derivatives={"funding_rate": "0.0002"},
        fng_value="60",
    )
    assert called_err is False

    calls = await bootstrap.agent_runtime.repository.list_model_calls(limit=10)
    assert len(calls) == 3
    assert {c["task"] for c in calls} == {"sentiment_analysis"}
    by_subtask = {(c["request"]["subtask"], c["status"]): c for c in calls}
    assert by_subtask[("tagging", "ok")]["prompt_tokens"] == 120
    assert by_subtask[("tagging", "ok")]["completion_tokens"] == 45
    assert by_subtask[("tagging", "ok")]["model_id"] == "mdl_sent_1"
    assert by_subtask[("narrative", "ok")]["prompt_tokens"] == 80
    assert by_subtask[("narrative", "ok")]["completion_tokens"] == 30
    assert "upstream timeout" in by_subtask[("narrative", "error")]["error"]

    summary = await bootstrap.agent_runtime.repository.token_summary()
    assert summary["total"]["prompt_tokens"] == 200
    assert summary["total"]["completion_tokens"] == 75
    assert summary["total"]["total_tokens"] == 275
