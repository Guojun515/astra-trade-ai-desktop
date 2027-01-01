"""SentimentCapability、异动唤醒检测与决策审计固化联调测试。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from astra_trade.backend.infra.db.model_registry import Base
from astra_trade.backend.modules.agent.auto.service import AgentService
from astra_trade.backend.modules.agent.auto.service.capabilities.registry import CapabilityRegistry
from astra_trade.backend.modules.agent.auto.service.capabilities.sentiment import (
    build_sentiment_capability,
)
from astra_trade.backend.modules.agent.auto.workflow.agent_workflow import AgentWorkflow
from astra_trade.backend.modules.agent.models.entity.agent import AgentExecution
from astra_trade.backend.modules.agent.prompts.composer import PromptComposer
from astra_trade.backend.modules.agent.repository.agent_repository import AgentRepository
from astra_trade.backend.modules.agent.tools.builtin.builder import build_tool_registry
from astra_trade.backend.modules.intel.repository.intel_repository import IntelRepository
from astra_trade.backend.modules.intel.service.detector import AnomalyDetector
from astra_trade.backend.modules.llm.models.dto.model_response import ModelResponse
from astra_trade.common.config.settings import Settings


class _HoldLlmClient:
    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> ModelResponse:
        return ModelResponse(
            content=json.dumps(
                {
                    "action": "hold",
                    "symbol": "BTC-USDT",
                    "analysis": "结合舆情偏空但均线未破，暂观望",
                    "reason": "等待进一步确认",
                    "confidence": 0.65,
                },
                ensure_ascii=False,
            ),
            model="test-deepseek",
            prompt_tokens=120,
            completion_tokens=40,
            latency_ms=15,
        )


class _DummyBackend:
    async def get_market_data(self, symbol: str) -> dict[str, Any]:
        return {"symbol": symbol, "last_price": "95000"}

    async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
        return []

    async def get_account_info(self) -> dict[str, Any]:
        return {"available_margin": "1000", "equity": "1000"}

    async def get_strategies(self) -> list[dict[str, Any]]:
        return []

    async def get_risk_config(self) -> dict[str, Any]:
        return {
            "max_position_amount": "500",
            "max_total_position_amount": "1000",
            "max_leverage": 5,
        }

    def __getattr__(self, name: str) -> Any:
        raise NotImplementedError(name)


async def test_anomaly_detector_triggers_agent_with_cooldown(tmp_path: Path) -> None:
    """高重要度新闻通过进程内回调唤醒 Agent 并记录日志，冷却期内不再重复触发。"""
    db_path = tmp_path / "intel.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    trigger_calls: list[dict[str, Any]] = []

    async def fake_trigger(payload: dict[str, Any]) -> dict[str, Any]:
        """记录触发请求并返回已接收。"""
        trigger_calls.append(payload)
        return {"accepted": True, "merged": False, "reject_reason": ""}

    try:
        repo = IntelRepository(sf)
        detector = AnomalyDetector(
            repo,
            trigger_callback=fake_trigger,
            cooldown_seconds=600.0,
        )
        now_ms = 1_700_000_000_000
        news = [
            {
                "item_id": "n_sec",
                "importance": 5,
                "symbols": ["BTC-USDT"],
            }
        ]
        ok1 = await detector.evaluate_and_trigger(
            watched_symbols=["BTC-USDT"],
            new_items=news,
            now_ms=now_ms,
        )
        ok2 = await detector.evaluate_and_trigger(
            watched_symbols=["BTC-USDT"],
            new_items=news,
            now_ms=now_ms + 60_000,
        )
        assert ok1 is True
        assert ok2 is False
        assert len(trigger_calls) == 1
        assert trigger_calls[0]["reason"] == "sentiment_event"
        assert trigger_calls[0]["symbols"] == ["BTC-USDT"]
    finally:
        await engine.dispose()


def test_sentiment_prompts_compose_when_present_and_triggered() -> None:
    """上下文含 sentiment 且因 sentiment_event 触发时，自动装配锁定规范与事件指引。"""
    composer = PromptComposer()
    composed = composer.compose(
        "agent.decision",
        reason="sentiment_event",
        present_sections=["sentiment"],
        variables={"tool_specs": "[]"},
    )
    keys = {item["key"] for item in composed.versions}
    # 0.2.3 已移除主路径旧交易决策提示词（含 capability.sentiment / scenario.sentiment_event）。
    assert "capability.sentiment" not in keys
    assert "scenario.sentiment_event" not in keys
    assert composed.content == ""


async def test_agent_execution_persists_sentiment_refs_snapshot(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    """Agent 完成分析后把引用的 narrative 与事件摘要固化进 agent_execution.sentiment_refs_json。"""
    settings = Settings(
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        intel_enabled=True,
    )
    cap = build_sentiment_capability(settings)
    assert cap.is_enabled(settings) is True

    async def fake_collector(symbols: list[str]) -> dict[str, object]:
        return {
            "sentiment": {
                "BTC-USDT": {
                    "composite_score": "-0.35",
                    "label": "恐惧",
                    "narrative": "受监管传闻影响短线承压，但资金费率保持中性。",
                    "top_events": [
                        {
                            "id": "n_1",
                            "summary": "某监管机构推迟 ETF 审批",
                            "importance": 4,
                            "sentiment": "-0.6",
                        }
                    ],
                }
            }
        }

    backend = _DummyBackend()
    registry = build_tool_registry(backend)  # type: ignore[arg-type]
    workflow = AgentWorkflow(_HoldLlmClient(), registry)
    agent_repo = AgentRepository(session_factory)
    service = AgentService(
        agent_repo,
        backend,  # type: ignore[arg-type]
        workflow,
        section_collector=fake_collector,
    )
    res = await service.run_cycle(["BTC-USDT"], trigger={"reason": "sentiment_event"})
    assert res.status == "observed"

    async with session_factory() as session:
        row = await session.scalar(
            select(AgentExecution).where(AgentExecution.execution_id == res.execution_id)
        )
        assert row is not None
        refs = json.loads(row.sentiment_refs_json)
        assert len(refs) == 1
        assert refs[0]["symbol"] == "BTC-USDT"
        assert "受监管传闻影响" in refs[0]["narrative"]
        assert refs[0]["events"][0]["id"] == "n_1"


def test_compact_event_includes_published_at_and_age_hours() -> None:
    """舆情事件摘要应附带 published_at 与 age_hours，便于识别滞后旧闻。"""
    from astra_trade.backend.modules.agent.auto.service.capabilities.sentiment import _compact_event

    now_ms = 1_700_000_000_000
    ev = _compact_event(
        {
            "item_id": "n_old",
            "title": "Old news",
            "ai_summary": "12 小时前的利好",
            "importance": 4,
            "sentiment": "0.8",
            "published_at_ms": now_ms - 12 * 3_600_000,
        },
        now_ms,
    )
    assert ev["id"] == "n_old"
    assert ev["age_hours"] == 12.0
    assert ev["published_at"].endswith("Z")

    no_ts = _compact_event({"item_id": "n_no_ts", "title": "No ts"}, now_ms)
    assert "age_hours" not in no_ts
    assert "published_at" not in no_ts


async def test_sentiment_capability_uses_injected_in_process_backend(tmp_path: Path) -> None:
    """注入进程内舆情后端时，舆情能力直接拉取快照并裁剪为精简上下文。"""
    settings = Settings(
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        intel_enabled=True,
    )
    snapshot = {
        "composite_score": "-0.35",
        "label": "恐惧",
        "narrative": "监管传闻压制短线情绪。",
        "components": {"funding_rate": "0.0001", "fng": 25},
        "top_events": [
            {
                "item_id": "n_1",
                "title": "SEC 推迟 ETF 审批",
                "importance": 4,
                "sentiment": "-0.6",
                "published_at_ms": 1_700_000_000_000,
            }
        ],
        "freshness": {"news_age_minutes": 5},
    }
    seen: list[str] = []

    class _Backend:
        async def get_sentiment_snapshot(self, symbol: str) -> dict[str, Any]:
            """记录请求的交易对并返回预设快照。"""
            seen.append(symbol)
            return snapshot

    capability = build_sentiment_capability(settings, intel_provider=lambda: _Backend())
    registry = CapabilityRegistry()
    registry.register(capability)
    sections = await registry.collect_sections(["BTC-USDT"], settings)

    assert seen == ["BTC-USDT"]
    section = sections["sentiment"]
    assert isinstance(section, dict)
    snap = section["BTC-USDT"]
    assert snap["composite_score"] == "-0.35"
    assert snap["funding_rate"] == "0.0001"
    assert snap["top_events"][0]["id"] == "n_1"
    assert snap["freshness"] == {"news_age_minutes": 5}
