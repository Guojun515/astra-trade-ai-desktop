"""Intel Worker 运行时容器：串联调度采集、两级打标、态势总结、综合聚合与异动唤醒。"""

from __future__ import annotations

import asyncio
import os
from contextlib import suppress
from typing import Any

import structlog

from astra_trade.apps.intel.detector import AnomalyDetector
from astra_trade.apps.intel.pipeline import (
    LlmTagger,
    NarrativeGenerator,
    SentimentAggregator,
    normalize_news_item,
    rule_tag_item,
)
from astra_trade.apps.intel.providers import (
    AlternativeFngProvider,
    BudgetExhaustedError,
    CmcFngProvider,
    FetchResult,
    FreeSearchService,
    RssFeedProvider,
    SentimentProvider,
)
from astra_trade.apps.intel.scheduler import IntelScheduler
from astra_trade.apps.intel.tools import build_intel_tool_registry
from astra_trade.libs.common.config import Settings, get_settings
from astra_trade.libs.common.security.secrets import SecretBox
from astra_trade.libs.common.services import ServiceCatalog
from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.common.tools import ToolRegistry
from astra_trade.libs.llm.factory import create_llm_client
from astra_trade.libs.storage.db import get_sessionmaker
from astra_trade.libs.storage.intel import (
    IntelRepository,
    cleanup_intel_data,
    dispose_intel_engine,
    get_intel_sessionmaker,
    init_intel_db,
)
from astra_trade.libs.storage.repositories.ai import (
    AgentConfigRepository,
    AIModelRepository,
    AIProviderRepository,
    AITaskBindingRepository,
)
from astra_trade.libs.storage.repositories.derivative import DerivativeRepository
from astra_trade.libs.storage.repositories.sentiment_source import SentimentSourceRepository

logger = structlog.get_logger(__name__)


class IntelRuntime:
    """管理 ``astra_intel.db`` 仓储、数据源调度、打标聚合流水线与异动检测器。"""

    def __init__(self, settings: Settings | None = None) -> None:
        """初始化舆情运行时容器。"""
        self.settings = settings or get_settings()
        main_sf = get_sessionmaker()
        intel_sf = get_intel_sessionmaker()
        secret_box = SecretBox.from_settings()
        self.source_repository = SentimentSourceRepository(main_sf, secret_box=secret_box)
        self.derivative_repository = DerivativeRepository(main_sf)
        self.agent_config_repository = AgentConfigRepository(main_sf)
        self.provider_repository = AIProviderRepository(main_sf, secret_box=secret_box)
        self.model_repository = AIModelRepository(main_sf)
        self.binding_repository = AITaskBindingRepository(main_sf)
        self.intel_repository = IntelRepository(intel_sf)
        self._intel_sf = intel_sf
        self.tools: ToolRegistry = build_intel_tool_registry(self)

        self._stop_event = asyncio.Event()
        self._retention_task: asyncio.Task[None] | None = None
        self._aggregate_task: asyncio.Task[None] | None = None
        self._scheduler: IntelScheduler | None = None
        self._llm_tagger = LlmTagger(self.intel_repository)
        self._narrative_gen = NarrativeGenerator()
        self._aggregator = SentimentAggregator(
            self.intel_repository,
            self.derivative_repository,
            self._narrative_gen,
        )
        token = os.environ.get("ASTRA_INTERNAL_TOKEN", "")
        agent_url = ServiceCatalog(self.settings).url_for("agent")
        self._detector = AnomalyDetector(
            self.intel_repository,
            agent_url=agent_url,
            token=token,
        )
        self._search_services: dict[str, FreeSearchService] = {}
        self._ready = False
        self.freshness: dict[str, str] = {}

    @property
    def ready(self) -> bool:
        """运行时是否已就绪。"""
        return self._ready

    async def start(self) -> None:
        """初始化 ``astra_intel.db`` 与配置，启动调度器、聚合循环与清理任务。"""
        await init_intel_db()
        await self.source_repository.ensure_defaults()
        self._stop_event.clear()
        await self._configure_llm()
        await self._start_sources()
        self._ready = True
        self._aggregate_task = asyncio.create_task(self._aggregate_loop())
        self._retention_task = asyncio.create_task(self._retention_loop())
        logger.info("intel.started")

    async def stop(self) -> None:
        """优雅停止所有后台任务并释放 ``astra_intel.db`` 连接。"""
        self._stop_event.set()
        if self._scheduler is not None:
            await self._scheduler.stop_all()
            self._scheduler = None
        for attr in ("_aggregate_task", "_retention_task"):
            task = getattr(self, attr, None)
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
                setattr(self, attr, None)
        self._ready = False
        await dispose_intel_engine()
        logger.info("intel.stopped")

    async def reload(self) -> None:
        """重新加载数据源配置、免费搜索服务与 ``sentiment_analysis`` 模型路由。"""
        if self._scheduler is not None:
            await self._scheduler.stop_all()
            self._scheduler = None
        await self.source_repository.ensure_defaults()
        await self._configure_llm()
        await self._start_sources()
        logger.info("intel.reloaded")

    async def _configure_llm(self) -> None:
        """从主库读取 ``sentiment_analysis`` 绑定模型；未绑定时回退默认模型。"""
        try:
            providers = await self.provider_repository.list(include_secret=True)
            models = await self.model_repository.list()
            bindings = await self.binding_repository.list()
        except Exception as exc:
            logger.warning("intel.llm_config_unavailable", error=str(exc))
            return

        provider_map = {p.provider_id: p for p in providers if p.enabled}
        usable = [m for m in models if m.enabled and m.provider_id in provider_map]
        if not usable:
            self._llm_tagger = LlmTagger(self.intel_repository)
            self._narrative_gen = NarrativeGenerator()
            self._aggregator = SentimentAggregator(
                self.intel_repository, self.derivative_repository, self._narrative_gen
            )
            return

        binding_map = {b.task: b.model_id for b in bindings}
        model_map = {m.model_id: m for m in usable}
        chosen = model_map.get(binding_map.get("sentiment_analysis", ""))
        if chosen is None:
            chosen = next((m for m in usable if m.is_default), usable[0])
        try:
            client = create_llm_client(provider_map[chosen.provider_id], chosen)
        except Exception as exc:
            logger.warning("intel.llm_client_init_failed", error=str(exc))
            return
        self._llm_tagger = LlmTagger(
            self.intel_repository,
            client=client,
            model_name=chosen.model_name,
        )
        self._narrative_gen = NarrativeGenerator(client=client)
        self._aggregator = SentimentAggregator(
            self.intel_repository, self.derivative_repository, self._narrative_gen
        )

    async def _start_sources(self) -> None:
        """根据数据库配置初始化调度器与实时搜索客户端。"""
        sources = await self.source_repository.list_sources(decrypt=True)
        scheduler = IntelScheduler(self._on_fetch_result, self._on_fetch_error)
        self._search_services.clear()

        for src in sources:
            if not src.enabled:
                continue
            if src.kind == "search":
                self._search_services[src.provider] = FreeSearchService(
                    self.intel_repository,
                    provider=src.provider,
                    source_id=src.source_id,
                    api_key=src.api_key,
                    monthly_budget=src.monthly_budget or 1000,
                    cache_ttl_seconds=float(src.options.get("cache_ttl_seconds") or 900.0),
                )
                continue

            adapter = self._build_adapter(src)
            if adapter is not None:
                scheduler.register_and_start(
                    src.source_id,
                    adapter,
                    interval_seconds=float(max(30, src.interval_seconds)),
                    stop_event=self._stop_event,
                )

        self._scheduler = scheduler
        self.freshness = scheduler.freshness_map()

    @staticmethod
    def _build_adapter(src: Any) -> SentimentProvider | None:
        if src.provider == "alternative_fng":
            return AlternativeFngProvider(
                source_id=src.source_id,
                limit=int(src.options.get("limit") or 30),
            )
        if src.provider == "cmc_fng":
            if not src.api_key:
                return None
            return CmcFngProvider(src.api_key, source_id=src.source_id)
        if src.provider == "rss":
            feeds = [str(u) for u in (src.options.get("feeds") or []) if str(u).strip()]
            if not feeds:
                return None
            return RssFeedProvider(
                src.source_id,
                feeds,
                lang=str(src.options.get("lang") or "zh"),
            )
        return None

    async def _watched_symbols(self) -> list[str]:
        try:
            cfg = await self.agent_config_repository.get()
            if cfg.symbols:
                return list(cfg.symbols)
        except Exception:
            pass
        return ["BTC-USDT", "ETH-USDT"]

    async def _on_fetch_result(self, source_id: str, result: FetchResult) -> None:
        if self._scheduler is not None:
            self.freshness = self._scheduler.freshness_map()
        watched = await self._watched_symbols()
        if result.items:
            tagged = [
                rule_tag_item(normalize_news_item(item), watched_symbols=watched)
                for item in result.items
            ]
            new_ids = await self.intel_repository.insert_items(tagged)
            new_set = set(new_ids)
            if new_ids:
                await self._llm_tagger.tag_pending(min_importance=2)
                recent = await self.intel_repository.list_news(min_importance=4, limit=10)
                inserted_items = [item for item in recent if item["item_id"] in new_set]
                await self._detector.evaluate_and_trigger(
                    watched_symbols=watched,
                    new_items=inserted_items,
                )

        if result.metrics:
            metric_rows = [
                {
                    "source_id": m.source_id,
                    "symbol": m.symbol,
                    "metric": m.metric,
                    "period": m.period,
                    "value": str(m.value),
                    "ts_ms": m.ts_ms,
                }
                for m in result.metrics
            ]
            await self.intel_repository.upsert_metrics(metric_rows)

        await self.intel_repository.add_fetch_log(
            source_id,
            status="ok",
            items_count=len(result.items) + len(result.metrics),
            cost_units=result.cost_units,
        )

    async def _on_fetch_error(self, source_id: str, error: str) -> None:
        if self._scheduler is not None:
            self.freshness = self._scheduler.freshness_map()
        await self.intel_repository.add_fetch_log(source_id, status="error", error=error)

    async def _aggregate_loop(self) -> None:
        """每 5 分钟聚合各监控币种的 ``sentiment_snapshot``。"""
        while not self._stop_event.is_set():
            try:
                watched = await self._watched_symbols()
                if self._scheduler is not None:
                    self.freshness = self._scheduler.freshness_map()
                for symbol in watched:
                    await self._aggregator.aggregate_symbol(
                        symbol,
                        freshness=self.freshness,
                    )
            except Exception as exc:
                logger.warning("intel.aggregate_loop_failed", error=str(exc))
            with suppress(TimeoutError):
                await asyncio.wait_for(self._stop_event.wait(), timeout=300.0)

    async def _retention_loop(self) -> None:
        """每 6 小时执行一次分级保留清理（3 天置空正文 / 30 天清摘要与日志）。"""
        while not self._stop_event.is_set():
            try:
                sources = await self.source_repository.list_sources(decrypt=False)
                raw_days = max((s.retention_raw_days for s in sources), default=3)
                summary_days = max((s.retention_summary_days for s in sources), default=30)
                await cleanup_intel_data(
                    self._intel_sf,
                    raw_days=raw_days,
                    summary_days=summary_days,
                )
            except Exception as exc:
                logger.warning("intel.retention_cleanup_failed", error=str(exc))
            with suppress(TimeoutError):
                await asyncio.wait_for(self._stop_event.wait(), timeout=21_600.0)

    def status(self) -> dict[str, Any]:
        """返回运行状态摘要。"""
        return {
            "ready": self._ready,
            "freshness": dict(self.freshness),
            "tools_count": len(self.tools.specs()),
            "search_providers": sorted(self._search_services.keys()),
        }

    # ---------- IntelToolBackend 实现 ----------

    async def get_sentiment_snapshot(self, symbol: str) -> dict[str, Any]:
        """读取指定币种最新快照；无数据时返回中性占位。"""
        snap = await self.intel_repository.latest_snapshot(symbol)
        if snap is not None:
            return snap
        return {
            "symbol": symbol,
            "window_end_ms": 0,
            "composite_score": "0",
            "label": "中性",
            "narrative": "",
            "components": {},
            "top_events": [],
            "freshness": dict(self.freshness),
        }

    async def get_sentiment_history(self, symbol: str, metric: str, window: str) -> dict[str, Any]:
        """查询第三方情绪指标时间序列。"""
        hours = {"24h": 24, "7d": 168, "30d": 720}.get(window, 168)
        since_ms = utc_now_ms() - hours * 3_600_000
        items = await self.intel_repository.list_metrics(metric, symbol=symbol, since_ms=since_ms)
        return {"symbol": symbol, "metric": metric, "window": window, "items": items}

    async def get_news(
        self,
        *,
        symbol: str | None = None,
        since_hours: int = 6,
        min_importance: int = 0,
        lang: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """查询轻量新闻摘要列表。"""
        since_ms = utc_now_ms() - since_hours * 3_600_000
        items = await self.intel_repository.list_news(
            symbol=symbol,
            since_ms=since_ms,
            min_importance=min_importance,
            lang=lang,
            limit=limit,
        )
        return {"items": items}

    async def get_news_detail(self, item_id: str) -> dict[str, Any]:
        """查询单条新闻详情（含 3 天内完整原文）。"""
        detail = await self.intel_repository.get_news_detail(item_id)
        if detail is None:
            return {"error": f"新闻不存在或已过期清理: {item_id}"}
        return detail

    async def search_news(
        self,
        query: str,
        *,
        since_hours: int = 6,
        limit: int = 10,
    ) -> dict[str, Any]:
        """按需调用已启用的免费实时搜索（Tavily 优先，其次 Exa）。"""
        for name in ("tavily", "exa"):
            svc = self._search_services.get(name)
            if svc is None:
                continue
            try:
                items = await svc.search(query, since_hours=since_hours, limit=limit)
                return {"provider": name, "query": query, "items": items}
            except BudgetExhaustedError as exc:
                return {
                    "provider": name,
                    "query": query,
                    "items": [],
                    "error": str(exc),
                    "status": "budget_exhausted",
                }
            except Exception as exc:
                logger.warning("intel.search_failed", provider=name, error=str(exc))
                continue
        return {"query": query, "items": [], "status": "not_configured"}


__all__ = ["IntelRuntime"]
