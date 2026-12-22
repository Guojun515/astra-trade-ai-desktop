"""免费舆情数据源适配器、调度退避与月度搜索预算守卫测试。"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.infra.db.model_registry import Base
from astra_trade.backend.modules.intel.adapters.base import BudgetExhaustedError
from astra_trade.backend.modules.intel.adapters.fear_greed import (
    AlternativeFngProvider,
    CmcFngProvider,
)
from astra_trade.backend.modules.intel.adapters.rss import RssFeedProvider, parse_feed_xml
from astra_trade.backend.modules.intel.adapters.search import FreeSearchService
from astra_trade.backend.modules.intel.job.scheduler import SourceRuntimeState
from astra_trade.backend.modules.intel.repository.intel_repository import IntelRepository

SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Odaily Newsflash</title>
    <item>
      <title>比特币现货 ETF 单日净流入 3 亿美元</title>
      <link>https://www.odaily.news/newsflash/1</link>
      <guid>odaily-1</guid>
      <description><![CDATA[<p>据监测，昨日 BTC ETF 净流入 3 亿美元。</p>]]></description>
      <pubDate>Mon, 14 Dec 2026 08:00:00 +0000</pubDate>
    </item>
  </channel>
</rss>
"""

SAMPLE_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>atom-1</id>
    <title>Ethereum Pectra upgrade milestone</title>
    <link href="https://example.com/eth-upgrade" />
    <published>2026-12-14T09:00:00Z</published>
    <summary>Core devs confirmed testnet schedule.</summary>
  </entry>
</feed>
"""


def test_parse_rss_and_atom_feeds() -> None:
    """支持标准 RSS 2.0 与 Atom XML 解析。"""
    rss_items = parse_feed_xml(SAMPLE_RSS, source_id="odaily_rss", lang="zh")
    assert len(rss_items) == 1
    assert rss_items[0].external_id == "odaily-1"
    assert "3 亿美元" in rss_items[0].raw_content

    atom_items = parse_feed_xml(SAMPLE_ATOM, source_id="english_rss", lang="en")
    assert len(atom_items) == 1
    assert atom_items[0].url == "https://example.com/eth-upgrade"
    assert atom_items[0].lang == "en"


async def test_fng_and_rss_providers_with_mock_transport() -> None:
    """F&G 与 RSS 适配器能正确处理响应、ETag 304 与单源失败容错。"""
    calls: dict[str, int] = {"rss": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if "api.alternative.me" in str(request.url):
            return httpx.Response(
                200,
                json={"data": [{"value": "27", "timestamp": "1700000000"}]},
            )
        if "coinmarketcap.com" in str(request.url):
            return httpx.Response(200, json={"data": {"value": 31}})
        if "rss.odaily.news" in str(request.url):
            calls["rss"] += 1
            if request.headers.get("If-None-Match") == '"v1"':
                return httpx.Response(304)
            return httpx.Response(200, text=SAMPLE_RSS, headers={"ETag": '"v1"'})
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        alt = AlternativeFngProvider(client=client)
        alt_res = await alt.fetch()
        assert len(alt_res.metrics) == 1
        assert str(alt_res.metrics[0].value) == "27"

        cmc = CmcFngProvider("cmc-free-key", client=client)
        cmc_res = await cmc.fetch()
        assert len(cmc_res.metrics) == 1
        assert str(cmc_res.metrics[0].value) == "31"

        # 第二个 URL 故意返回 500，不应拖垮第一个 URL；第二次请求命中 ETag 304。
        rss = RssFeedProvider(
            "odaily_rss",
            ["https://rss.odaily.news/rss/newsflash", "https://broken.example/rss"],
            client=client,
        )
        res1 = await rss.fetch()
        res2 = await rss.fetch()
        assert len(res1.items) == 1
        assert len(res2.items) == 0
        assert calls["rss"] == 2


async def test_free_search_cache_and_monthly_budget(tmp_path: Path) -> None:
    """搜索命中 15m TTL 缓存不扣费，超过自然月预算立即熔断。"""
    db_path = tmp_path / "intel.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    http_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "BTC Flash Crash",
                        "url": "https://news.example/1",
                        "content": "Liquidation cascade triggered.",
                    }
                ]
            },
        )

    try:
        repo = IntelRepository(sf)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            svc = FreeSearchService(
                repo,
                provider="tavily",
                source_id="tavily_search",
                api_key="tvly-test-key",
                monthly_budget=1,
                client=client,
            )
            res1 = await svc.search("BTC crash")
            res2 = await svc.search("BTC crash")  # 命中缓存，不发起 HTTP 也不扣预算
            assert len(res1) == 1
            assert res1 == res2
            assert http_calls == 1
            assert await repo.monthly_cost_units("tavily_search") == 1

            # 换新查询词触发月度预算上限 1 -> 熔断。
            with pytest.raises(BudgetExhaustedError, match="已用尽"):
                await svc.search("ETH ETF")
    finally:
        await engine.dispose()


def test_scheduler_backoff_and_freshness() -> None:
    """连续失败触发指数退避并封顶 30 分钟，同时状态标为 stale。"""
    state = SourceRuntimeState(source_id="odaily_rss", interval_seconds=90.0)
    assert state.freshness == "stale"

    state.consecutive_failures = 1
    assert state.next_delay_seconds() == 90.0
    state.consecutive_failures = 3
    assert state.next_delay_seconds() == 360.0
    assert state.freshness == "stale"
    state.consecutive_failures = 10
    assert state.next_delay_seconds() == 1800.0
