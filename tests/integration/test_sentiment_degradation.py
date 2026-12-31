"""T16 五级降级演练集成测试（100% 离线模拟）。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.infra.db.model_registry import Base
from astra_trade.backend.modules.agent.auto.service.capabilities.registry import CapabilityRegistry
from astra_trade.backend.modules.agent.auto.service.capabilities.sentiment import (
    build_sentiment_capability,
)
from astra_trade.backend.modules.agent.tools.builtin.intel import build_intel_tool_registry
from astra_trade.backend.modules.intel.adapters.base import BudgetExhaustedError
from astra_trade.backend.modules.intel.adapters.rss import RssFeedProvider
from astra_trade.backend.modules.intel.adapters.search import FreeSearchService
from astra_trade.backend.modules.intel.repository.intel_repository import IntelRepository
from astra_trade.backend.modules.intel.service.pipeline.llm_tagger import LlmTagger
from astra_trade.backend.modules.market.job.derivative_collector import DerivativeCollector
from astra_trade.backend.modules.market.repository.derivative_repository import DerivativeRepository
from astra_trade.common.config.settings import Settings


@pytest.fixture()
async def intel_repo(tmp_path):
    """创建独立临时 Intel SQLite 仓储。"""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'intel.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = async_sessionmaker(engine, expire_on_commit=False)
    yield IntelRepository(sm)
    await engine.dispose()


@pytest.fixture()
async def deriv_repo(tmp_path):
    """创建独立临时主库 DerivativeRepository。"""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'main.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = async_sessionmaker(engine, expire_on_commit=False)
    yield DerivativeRepository(sm)
    await engine.dispose()


async def test_level1_tavily_budget_exhausted_degrades(intel_repo: IntelRepository) -> None:
    """一级降级：Tavily 月度额度耗尽时不发外部请求，工具返回 budget_exhausted。"""
    await intel_repo.add_fetch_log("tavily", status="ok", items_count=5, cost_units=1)
    called = False

    def _handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"results": []})

    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    search_svc = FreeSearchService(
        intel_repo,
        provider="tavily",
        source_id="tavily",
        api_key="tvly-test",
        monthly_budget=1,
        client=client,
    )
    with pytest.raises(BudgetExhaustedError):
        await search_svc.search("BTC ETF")
    assert called is False

    class _Backend:
        async def get_sentiment_snapshot(self, symbol: str) -> dict[str, Any]:
            return {}

        async def get_sentiment_history(
            self, symbol: str, metric: str, window: str
        ) -> dict[str, Any]:
            return {}

        async def get_news(self, **_kwargs: Any) -> dict[str, Any]:
            return {"items": []}

        async def get_news_detail(self, item_id: str) -> dict[str, Any]:
            return {}

        async def search_news(
            self, query: str, *, since_hours: int = 24, limit: int = 10
        ) -> dict[str, Any]:
            try:
                items = await search_svc.search(query, since_hours=since_hours, limit=limit)
                return {"status": "ok", "items": items}
            except BudgetExhaustedError as exc:
                return {"status": "budget_exhausted", "reason": str(exc), "items": []}

    registry = build_intel_tool_registry(_Backend())
    res = await registry.call("search_news", {"query": "BTC ETF"})
    assert res.ok is True
    assert res.data is not None
    assert res.data["status"] == "budget_exhausted"
    await client.aclose()


async def test_level2_rss_timeout_and_500_isolated() -> None:
    """二级降级：部分 RSS 源返回 500 或超时，其余 Feed 仍正常采集且不崩溃。"""
    valid_rss = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<rss version='2.0'><channel><title>Feed</title>"
        "<item><title>BTC surges</title><link>https://example.com/1</link></item>"
        "</channel></rss>"
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        if "bad.example.com" in str(request.url):
            return httpx.Response(500, text="server error")
        if "timeout.example.com" in str(request.url):
            raise httpx.ConnectTimeout("timed out", request=request)
        return httpx.Response(200, text=valid_rss)

    client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    provider = RssFeedProvider(
        "rss",
        [
            "https://bad.example.com/rss",
            "https://timeout.example.com/rss",
            "https://ok.example.com/rss",
        ],
        client=client,
    )
    result = await provider.fetch()
    assert len(result.items) == 1
    assert result.items[0].title == "BTC surges"
    await client.aclose()


async def test_level3_llm_tagger_timeout_keeps_rule_baseline(intel_repo: IntelRepository) -> None:
    """三级降级：sentiment_analysis 模型超时时保留规则基线打分而不抛异常。"""
    await intel_repo.insert_items(
        [
            {
                "item_id": "n-1",
                "content_hash": "hash-n-1",
                "source_id": "rss",
                "provider": "rss",
                "title": "SEC approves BTC spot ETF",
                "url": "https://example.com/n1",
                "raw_content": "Positive news",
                "symbols": ["BTC"],
                "importance": 4,
                "sentiment": 0.65,
                "published_at_ms": 1_700_000_000_000,
                "expires_at_ms": 1_900_000_000_000,
            }
        ]
    )

    class _TimeoutLlm:
        async def complete(self, *_args: Any, **_kwargs: Any) -> Any:
            raise TimeoutError("llm request timeout")

    tagger = LlmTagger(intel_repo, client=_TimeoutLlm(), model_name="mock-model")
    tagged = await tagger.tag_pending(min_importance=2, limit=5)
    assert tagged == 0

    rows = await intel_repo.list_news(symbol="BTC", since_ms=0, limit=10)
    assert len(rows) == 1
    assert float(rows[0]["sentiment"]) == pytest.approx(0.65)


async def test_level4_intel_offline_agent_capability_degrades_gracefully() -> None:
    """四级降级：未注入舆情工具后端时 SentimentCapability 降级为不可用，不阻断 Agent 决策。"""
    settings = Settings(intel_enabled=True)
    registry = CapabilityRegistry()
    registry.register(build_sentiment_capability(settings))

    sections = await registry.collect_sections(["BTC-USDT"], settings)
    assert sections["sentiment"]["available"] is False


async def test_level5_derivative_api_error_isolated_from_worker(
    deriv_repo: DerivativeRepository,
) -> None:
    """五级降级：交易所衍生品单接口异常时自动隔离，不影响其余指标采集与 Worker 主循环。"""

    class _PartialBrokenMarket:
        async def funding_rate(self, _symbol: str) -> Any:
            raise RuntimeError("htx funding rate unavailable")

        async def open_interest(self, _symbol: str) -> dict[str, Any]:
            return {"value": "123456.78"}

    collector = DerivativeCollector(deriv_repo, lambda: _PartialBrokenMarket())
    written = await collector.collect_once(["BTC-USDT"], now_ms=1_700_000_000_000)
    assert written == 1
    latest = await deriv_repo.summarize_symbol("BTC-USDT", now_ms=1_700_000_000_000)
    assert latest["open_interest"] is not None
    assert latest["funding_rate"] is None
