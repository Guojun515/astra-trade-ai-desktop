"""舆情清洗、两级打标、Dirty Flag 态势总结与综合聚合流水线测试。"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.infra.db.model_registry import Base
from astra_trade.backend.modules.intel.adapters.base import RawNewsItem
from astra_trade.backend.modules.intel.repository.intel_repository import IntelRepository
from astra_trade.backend.modules.intel.service.pipeline.aggregator import (
    SentimentAggregator,
    news_time_decay_weight,
)
from astra_trade.backend.modules.intel.service.pipeline.llm_tagger import LlmTagger
from astra_trade.backend.modules.intel.service.pipeline.narrative import NarrativeGenerator
from astra_trade.backend.modules.intel.service.pipeline.normalizer import normalize_news_item
from astra_trade.backend.modules.intel.service.pipeline.rule_tagger import rule_tag_item
from astra_trade.backend.modules.llm.models.dto.model_response import ModelResponse


class _FakeLlmClient:
    """可记录调用次数的伪造 LLM 客户端。"""

    def __init__(
        self, reply_text: str, *, prompt_tokens: int = 100, completion_tokens: int = 50
    ) -> None:
        self.reply_text = reply_text
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.calls = 0
        self.kwargs: list[dict[str, Any]] = []

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        response_format: bool = True,
        **extra: Any,
    ) -> ModelResponse:
        self.calls += 1
        self.kwargs.append({"max_tokens": max_tokens, "response_format": response_format, **extra})
        return ModelResponse(
            content=self.reply_text,
            model="fake-tagger-model",
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            latency_ms=10,
        )


def test_normalizer_and_rule_tagger() -> None:
    """清洗 HTML 并通过规则识别中英文币种、事件类型与情绪。"""
    raw = RawNewsItem(
        source_id="odaily_rss",
        external_id="1",
        lang="zh",
        title="某交易所疑似遭遇黑客攻击并暂停提现，影响 BTC 市场情绪",
        raw_content="<p>安全机构监测到异常流出，比特币短线承压暴跌。</p>",
        url="https://example.com/1",
        published_at_ms=1_700_000_000_000,
    )
    norm = normalize_news_item(raw)
    assert "<p>" not in str(norm["raw_content"])
    tagged = rule_tag_item(norm, watched_symbols=["BTC-USDT", "ETH-USDT"])
    assert "BTC-USDT" in tagged["symbols"]
    assert tagged["event_type"] == "hack"
    assert tagged["importance"] >= 4
    assert Decimal(str(tagged["sentiment"])) < 0


async def test_llm_tagger_batch_and_token_budget(tmp_path: Path) -> None:
    """LlmTagger 批量更新 ai_summary 与打分，超出每日 Token 上限时自动降级。"""
    db_path = tmp_path / "intel.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    try:
        repo = IntelRepository(sf)
        await repo.insert_items(
            [
                {
                    "item_id": "n1",
                    "source_id": "odaily_rss",
                    "content_hash": "h_n1",
                    "title": "SEC approves spot BTC ETF",
                    "raw_content": "SEC formally approved spot BTC ETF.",
                    "symbols": ["BTC-USDT"],
                    "importance": 4,
                    "scored_by": "rule",
                    "published_at_ms": 1_700_000_000_000,
                },
                {
                    "item_id": "n2",
                    "source_id": "odaily_rss",
                    "content_hash": "h_n2",
                    "title": "ETH staking inflow rises",
                    "raw_content": "Inflow increased.",
                    "symbols": ["ETH-USDT"],
                    "importance": 3,
                    "scored_by": "rule",
                    "published_at_ms": 1_700_000_000_000,
                },
            ]
        )
        llm_reply = json.dumps(
            [
                {
                    "item_id": "n1",
                    "sentiment": 0.85,
                    "importance": 5,
                    "event_type": "etf",
                    "symbols": ["BTC-USDT"],
                    "ai_summary": "SEC 正式批准比特币现货 ETF，长期资金流入预期增强。",
                }
            ],
            ensure_ascii=False,
        )
        fake_client = _FakeLlmClient(llm_reply, prompt_tokens=150, completion_tokens=50)
        tagger = LlmTagger(repo, client=fake_client, daily_token_limit=200)
        updated = await tagger.tag_pending(min_importance=2)
        assert updated == 1
        assert fake_client.calls == 1
        assert fake_client.kwargs[0]["max_tokens"] == 512
        assert fake_client.kwargs[0]["reasoning_effort"] == "none"

        detail = await repo.get_news_detail("n1")
        assert detail is not None
        assert detail["ai_summary"] == "SEC 正式批准比特币现货 ETF，长期资金流入预期增强。"
        assert detail["scored_by"] == "llm:fake-tagger-model"

        # 上一轮刚好用满 200 tokens，本轮应直接降级跳过，不再调用模型。
        updated2 = await tagger.tag_pending(min_importance=2)
        assert updated2 == 0
        assert fake_client.calls == 1

        # enabled=False 时即使配额充足也直接跳过。
        disabled_tagger = LlmTagger(repo, client=fake_client, daily_token_limit=0, enabled=False)
        assert await disabled_tagger.tag_pending(min_importance=2) == 0
        assert fake_client.calls == 1
    finally:
        await engine.dispose()


async def test_narrative_empty_content_retries_with_larger_budget() -> None:
    """简报首轮 512 耗尽输出预算时提高到 1024 重试（关闭思考），审计记录真实 Token。"""
    from astra_trade.backend.modules.llm.errors import LlmInvalidResponse

    class _RetryClient:
        model = "deepseek-v4-flash"

        def __init__(self) -> None:
            self.max_tokens_seen: list[int] = []

        async def complete(
            self,
            messages: list[dict[str, str]],
            *,
            temperature: float = 0.2,
            max_tokens: int = 1024,
            response_format: bool = True,
            **extra: Any,
        ) -> ModelResponse:
            assert response_format is False
            assert extra.get("reasoning_effort") == "none"
            self.max_tokens_seen.append(max_tokens)
            if len(self.max_tokens_seen) == 1:
                raise LlmInvalidResponse(
                    "LLM 响应缺少 content（finish_reason=length，completion_tokens=512）",
                    prompt_tokens=180,
                    completion_tokens=512,
                    model=self.model,
                )
            return ModelResponse(
                content="市场避险情绪主导，资金费率偏负。",
                model=self.model,
                prompt_tokens=180,
                completion_tokens=96,
            )

    audits: list[dict[str, Any]] = []

    async def _audit(payload: dict[str, Any]) -> None:
        audits.append(payload)

    client = _RetryClient()
    gen = NarrativeGenerator(client=client, model_name=client.model, on_model_call=_audit)  # type: ignore[arg-type]
    text, _, called = await gen.generate_if_dirty(
        symbol="BTC-USDT",
        top_events=[{"item_id": "n1", "importance": 4, "ai_summary": "安全事件"}],
        derivatives={"funding_rate": "-0.0001"},
        fng_value="15",
    )

    assert called is True
    assert "避险情绪" in text
    assert client.max_tokens_seen == [512, 1024]
    assert len(audits) == 2
    assert audits[0]["status"] == "error"
    assert audits[0]["prompt_tokens"] == 180
    assert audits[0]["completion_tokens"] == 512
    assert audits[0]["request"]["max_tokens"] == 512
    assert audits[1]["status"] == "ok"
    assert audits[1]["request"]["max_tokens"] == 1024


async def test_narrative_dirty_flag_and_aggregator(tmp_path: Path) -> None:
    """Dirty Flag 指纹未变时不调模型；半衰期衰减严格单调递减。"""
    assert news_time_decay_weight(1.0) > news_time_decay_weight(6.0) > news_time_decay_weight(24.0)

    fake_client = _FakeLlmClient("BTC 受 ETF 获批推动偏多，市场整体情绪回暖。")
    gen = NarrativeGenerator(client=fake_client)
    events: list[dict[str, Any]] = [
        {"item_id": "n1", "importance": 5, "sentiment": "0.8", "ai_summary": "ETF 获批"}
    ]
    deriv = {"funding_rate": "0.0002", "elite_account_ls": "0.62"}

    text1, fp1, called1 = await gen.generate_if_dirty(
        symbol="BTC-USDT", top_events=events, derivatives=deriv, fng_value="65"
    )
    assert called1 is True
    assert fake_client.calls == 1
    assert fake_client.kwargs[0]["response_format"] is False
    assert fake_client.kwargs[0]["max_tokens"] == 512
    assert fake_client.kwargs[0]["reasoning_effort"] == "none"

    # 输入完全不变：直接复用，零模型调用。
    text2, fp2, called2 = await gen.generate_if_dirty(
        symbol="BTC-USDT",
        top_events=events,
        derivatives=deriv,
        fng_value="65",
        previous_fingerprint=fp1,
        previous_narrative=text1,
    )
    assert called2 is False
    assert fp2 == fp1
    assert text2 == text1
    assert fake_client.calls == 1

    # 聚合器落盘校验。
    db_path = tmp_path / "intel.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    try:
        repo = IntelRepository(sf)
        now_ms = 1_700_000_000_000
        await repo.insert_items(
            [
                {
                    "item_id": "n1",
                    "source_id": "odaily_rss",
                    "content_hash": "h1",
                    "title": "ETF 获批",
                    "ai_summary": "ETF 获批",
                    "symbols": ["BTC-USDT"],
                    "importance": 5,
                    "sentiment": "0.8",
                    "published_at_ms": now_ms - 600_000,
                }
            ]
        )
        await repo.upsert_metrics(
            [{"source_id": "alternative_fng", "metric": "fng", "value": "70", "ts_ms": now_ms}]
        )
        agg = SentimentAggregator(repo, narrative_generator=gen)
        snap = await agg.aggregate_symbol(
            "BTC-USDT", freshness={"odaily_rss": "fresh"}, now_ms=now_ms
        )
        assert Decimal(snap["composite_score"]) > 0
        assert snap["freshness"] == {"odaily_rss": "fresh"}
    finally:
        await engine.dispose()


async def test_aggregator_6h_window_4h_top_events_and_renormalizes_without_news(
    tmp_path: Path,
) -> None:
    """超过 6h 的旧闻不参与聚合，4~6h 新闻不进 top_events，无新闻时按比例归一化权重。"""
    db_path = tmp_path / "intel_window.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    try:
        repo = IntelRepository(sf)
        now_ms = 1_700_000_000_000
        await repo.insert_items(
            [
                {
                    "item_id": "n_stale_8h",
                    "source_id": "odaily_rss",
                    "content_hash": "h8",
                    "title": "8h old",
                    "ai_summary": "8 小时前旧闻",
                    "symbols": ["BTC-USDT"],
                    "importance": 5,
                    "sentiment": "-0.9",
                    "published_at_ms": now_ms - 8 * 3_600_000,
                },
                {
                    "item_id": "n_mid_5h",
                    "source_id": "odaily_rss",
                    "content_hash": "h5",
                    "title": "5h old",
                    "ai_summary": "5 小时前新闻",
                    "symbols": ["BTC-USDT"],
                    "importance": 4,
                    "sentiment": "0.6",
                    "published_at_ms": now_ms - 5 * 3_600_000,
                },
            ]
        )
        await repo.upsert_metrics(
            [{"source_id": "alternative_fng", "metric": "fng", "value": "75", "ts_ms": now_ms}]
        )
        gen = NarrativeGenerator(client=None)
        agg = SentimentAggregator(repo, narrative_generator=gen)

        # BTC-USDT 仅命中 5h 前新闻（8h 前被 6h 窗口排除；5h 前不进 4h top_events）。
        btc_snap = await agg.aggregate_symbol("BTC-USDT", now_ms=now_ms)
        assert btc_snap["components"]["news_score"] == "0.6"
        assert btc_snap["top_events"] == []

        # ETH-USDT 没有任何 6h 内新闻：fng=75 -> fng_score=0.5，按 0.20/0.70 归一化得 0.1429。
        eth_snap = await agg.aggregate_symbol("ETH-USDT", now_ms=now_ms)
        assert eth_snap["components"]["news_score"] == "0"
        assert Decimal(eth_snap["composite_score"]) == Decimal("0.1429")
    finally:
        await engine.dispose()
