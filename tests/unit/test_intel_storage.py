"""主库存储（衍生品/数据源配置 + 舆情仓储与分级清理）测试。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from astra_trade.backend.infra.db.model_registry import Base
from astra_trade.backend.infra.security.secrets import SecretBox, generate_fernet_key
from astra_trade.backend.modules.intel.job.retention import cleanup_intel_data
from astra_trade.backend.modules.intel.repository.intel_repository import IntelRepository
from astra_trade.backend.modules.intel.repository.sentiment_source_repository import (
    SentimentSourceRepository,
)
from astra_trade.backend.modules.market.repository.derivative_repository import DerivativeRepository
from astra_trade.common.domain.sentiment import DerivativeMetricPoint, label_from_score


async def test_derivative_repository_upsert_and_percentile(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """衍生品指标支持幂等写入、24h 变化与 30 天历史分位计算。"""
    repo = DerivativeRepository(session_factory)
    base_ms = 1_700_000_000_000
    points = [
        DerivativeMetricPoint(1, "BTC-USDT", "funding_rate", "5m", Decimal("0.0001"), base_ms),
        DerivativeMetricPoint(
            1, "BTC-USDT", "funding_rate", "5m", Decimal("0.0002"), base_ms + 3_600_000
        ),
        DerivativeMetricPoint(
            1, "BTC-USDT", "funding_rate", "5m", Decimal("0.0003"), base_ms + 7_200_000
        ),
        DerivativeMetricPoint(
            1, "BTC-USDT", "funding_rate", "5m", Decimal("0.0004"), base_ms + 86_400_000
        ),
    ]
    assert await repo.upsert_metrics(points) == 4
    # 幂等覆盖同一时间戳。
    assert (
        await repo.upsert_metrics(
            [
                DerivativeMetricPoint(
                    1,
                    "BTC-USDT",
                    "funding_rate",
                    "5m",
                    Decimal("0.0005"),
                    base_ms + 86_400_000,
                )
            ]
        )
        == 1
    )

    summary = await repo.summarize_symbol(
        "BTC-USDT", exchange_id=1, now_ms=base_ms + 86_400_000 + 1000
    )
    assert summary["funding_rate"] == "0.0005"
    assert summary["percentiles_30d"]["funding_rate"] == "1"


async def test_sentiment_source_repository_encryption_and_defaults(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """免费源默认初始化且 API Key 经 Fernet 加密存储。"""
    repo = SentimentSourceRepository(session_factory, secret_box=SecretBox(generate_fernet_key()))
    created = await repo.ensure_defaults()
    assert created >= 7
    assert await repo.ensure_defaults() == 0

    updated = await repo.upsert_source(
        "tavily_search",
        provider="tavily",
        kind="search",
        enabled=True,
        interval_seconds=0,
        api_key="tvly-secret-123456",
        monthly_budget=1000,
    )
    assert updated.api_key == ""
    assert updated.api_key_hint.endswith("3456")

    decrypted = await repo.list_sources(decrypt=True)
    tavily = next(item for item in decrypted if item.source_id == "tavily_search")
    assert tavily.api_key == "tvly-secret-123456"


async def test_intel_db_dedup_snapshot_and_tiered_retention(tmp_path: Path) -> None:
    """主库舆情表支持内容去重、快照简报存取及 3天清正文 / 30天删摘要。"""
    db_path = tmp_path / "intel.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    try:
        repo = IntelRepository(sf)
        now_ms = 1_700_000_000_000
        day_ms = 86_400_000

        # 插入 3 条不同时间的新闻（1天前、5天前、35天前），其中 1 条重复 hash。
        ids = await repo.insert_items(
            [
                {
                    "item_id": "n_fresh",
                    "source_id": "odaily_rss",
                    "content_hash": "h1",
                    "title": "最新快讯",
                    "raw_content": "完整正文1",
                    "ai_summary": "摘要1",
                    "symbols": ["BTC-USDT"],
                    "importance": 4,
                    "sentiment": "-0.5",
                    "published_at_ms": now_ms - day_ms,
                    "fetched_at_ms": now_ms - day_ms,
                },
                {
                    "item_id": "n_fresh_dup",
                    "source_id": "blockbeats_rss",
                    "content_hash": "h1",  # 重复哈希应去重跳过
                    "title": "转载重复",
                    "raw_content": "完整正文1",
                    "published_at_ms": now_ms - day_ms,
                    "fetched_at_ms": now_ms - day_ms,
                },
                {
                    "item_id": "n_5d",
                    "source_id": "odaily_rss",
                    "content_hash": "h2",
                    "title": "5天前快讯",
                    "raw_content": "5天前完整正文",
                    "ai_summary": "5天前摘要",
                    "symbols": ["BTC-USDT"],
                    "importance": 3,
                    "published_at_ms": now_ms - 5 * day_ms,
                    "fetched_at_ms": now_ms - 5 * day_ms,
                },
                {
                    "item_id": "n_35d",
                    "source_id": "odaily_rss",
                    "content_hash": "h3",
                    "title": "35天前旧闻",
                    "raw_content": "旧正文",
                    "ai_summary": "旧摘要",
                    "published_at_ms": now_ms - 35 * day_ms,
                    "fetched_at_ms": now_ms - 35 * day_ms,
                },
            ]
        )
        assert ids == ["n_fresh", "n_5d", "n_35d"]

        await repo.save_snapshot(
            symbol="BTC-USDT",
            window_end_ms=now_ms,
            composite_score=Decimal("-0.42"),
            label=label_from_score(Decimal("-0.42")),
            narrative="市场受突发利空影响偏空，但衍生品资金费率保持平稳。",
            data_fingerprint="fp_1",
            components={"news": "-0.5", "funding_rate": "0.0"},
            top_event_ids=["n_fresh"],
            freshness={"odaily_rss": "fresh"},
        )
        snap = await repo.latest_snapshot("BTC-USDT")
        assert snap is not None
        assert snap["label"] == "恐惧"
        assert "市场受突发利空影响偏空" in snap["narrative"]
        assert len(snap["top_events"]) == 1

        # 统计自然月搜索消耗。
        await repo.add_fetch_log("tavily_search", status="ok", cost_units=2, started_at_ms=now_ms)
        await repo.add_fetch_log("tavily_search", status="ok", cost_units=3, started_at_ms=now_ms)
        assert await repo.monthly_cost_units("tavily_search", now_ms=now_ms) == 5

        # 执行分级清理：3 天清正文，30 天清整条。
        res = await cleanup_intel_data(sf, raw_days=3, summary_days=30, now_ms=now_ms)
        assert res.cleared_raw_items >= 1
        assert res.deleted_items == 1

        d_fresh = await repo.get_news_detail("n_fresh")
        d_5d = await repo.get_news_detail("n_5d")
        d_35d = await repo.get_news_detail("n_35d")
        assert d_fresh is not None and d_fresh["raw_content"] == "完整正文1"
        assert d_5d is not None and d_5d["raw_content"] is None and d_5d["content_expired"] is True
        assert d_5d["ai_summary"] == "5天前摘要"
        assert d_35d is None
    finally:
        await engine.dispose()
