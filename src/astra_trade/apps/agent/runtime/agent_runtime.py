"""Agent 运行时编排。"""

from __future__ import annotations

import asyncio
import os
from contextlib import suppress
from typing import Any

import httpx
import structlog

from astra_trade.apps.agent.capabilities import (
    TRADING_CAPABILITY,
    CapabilityRegistry,
    build_sentiment_capability,
)
from astra_trade.apps.agent.runtime.request_queue import (
    AnalysisRequest,
    AnalysisRequestQueue,
    TriggerSubmitResult,
)
from astra_trade.apps.agent.runtime.service import AgentRunResult, AgentService
from astra_trade.apps.agent.scanner import BarCloseScheduler, OutcomeTracker, SetupScanner
from astra_trade.apps.agent.tools import build_tool_registry
from astra_trade.apps.agent.tools.remote import RemoteIntelBackend, RemoteToolBackend
from astra_trade.apps.agent.workflow import LangGraphAgentWorkflow
from astra_trade.libs.common.config import Settings, get_settings
from astra_trade.libs.common.ipc.health import TOKEN_HEADER
from astra_trade.libs.common.services import ServiceCatalog
from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.domain.agent import AgentRuntimeConfig, AgentTradeMode
from astra_trade.libs.llm.factory import UnsupportedProviderError, create_llm_client
from astra_trade.libs.llm.models import AIModelConfig, AIProviderConfig
from astra_trade.libs.llm.router import LlmRouter, TaskRoute
from astra_trade.libs.llm.tasks import (
    get_ai_task_codes,
)
from astra_trade.libs.prompts import PromptComposer, PromptRegistry
from astra_trade.libs.storage.db import get_sessionmaker
from astra_trade.libs.storage.repositories.agent import AgentRepository
from astra_trade.libs.storage.repositories.ai import (
    AgentConfigRepository,
    AIModelRepository,
    AIProviderRepository,
    AITaskBindingRepository,
)
from astra_trade.libs.storage.repositories.signal import SignalRepository

logger = structlog.get_logger(__name__)


class AgentRuntime:
    """Agent 服务容器，从 SQLite 加载 Provider 与 Agent 配置。"""

    def __init__(self, settings: Settings | None = None) -> None:
        """构建基础仓储与运行状态。"""
        session_factory = get_sessionmaker()
        self.settings = settings or get_settings()
        self.repository = AgentRepository(session_factory)
        self.signal_repository = SignalRepository(session_factory)
        self.agent_config_repository = AgentConfigRepository(session_factory)
        self.provider_repository = AIProviderRepository(session_factory)
        self.model_repository = AIModelRepository(session_factory)
        self.binding_repository = AITaskBindingRepository(session_factory)
        self.agent_config = AgentRuntimeConfig()
        self.provider: AIProviderConfig | None = None
        self.default_model: AIModelConfig | None = None
        self.router: LlmRouter | None = None
        self.symbols = ["BTC-USDT"]
        self.interval_seconds = 300.0
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self.last_result: AgentRunResult | None = None
        self.last_run_ms: int | None = None
        # 下一轮计划开始时刻，供状态接口与桌面端展示「下次研判」。
        self.next_run_ms: int | None = None
        self.configuration_error = ""
        self.service: AgentService | None = None
        self.enabled = False
        self.uses_langgraph = False
        # 当前循环指向的交易所/账户，用于决策与模型调用留档。
        self._account_scope: dict[str, Any] = {}
        self._backend: RemoteToolBackend | None = None
        self.scanner: SetupScanner | None = None
        self.bar_scheduler: BarCloseScheduler | None = None
        self.last_scan: dict[str, Any] | None = None
        self.capabilities = CapabilityRegistry()
        self.capabilities.register(TRADING_CAPABILITY)
        self.capabilities.register(
            build_sentiment_capability(
                self.settings, os.environ.get("ASTRA_INTERNAL_TOKEN", "")
            )
        )
        self.request_queue = AnalysisRequestQueue()

    async def start(self) -> None:
        """加载 SQLite 配置；仅当启用自动调度时启动周期分析任务。"""
        await self._reconcile_stale_executions()
        await self._configure()
        if self.service is None or not self.enabled:
            return
        self._stop_event.clear()
        if self.bar_scheduler is not None:
            self.bar_scheduler.start()
        await self._requeue_active_candidates()
        self._task = asyncio.create_task(self._loop())

    async def _reconcile_stale_executions(self) -> None:
        """启动对账：上次进程退出遗留的僵尸运行与已过期未复核信号统一收口。"""
        try:
            stale = await self.repository.fail_stale_executions(error="服务重启，上次运行未完成")
        except Exception as exc:
            # 对账失败不阻塞启动，只影响历史记录展示的整洁性。
            logger.warning("agent.stale_execution_reconcile_failed", error=str(exc))
        else:
            if stale:
                logger.info("agent.stale_executions_reconciled", count=stale)
        try:
            expired = await self.signal_repository.expire_stale_candidates()
        except Exception as exc:
            logger.warning("agent.stale_candidates_reconcile_failed", error=str(exc))
        else:
            if expired:
                logger.info("agent.stale_candidates_expired", count=expired)

    async def _requeue_active_candidates(self) -> None:
        """重启后若仍有在有效期内的 candidate 信号，重新投递进复核队列。"""
        try:
            pending = await self.signal_repository.list_pending_candidates()
        except Exception as exc:
            logger.warning("agent.pending_candidates_reload_failed", error=str(exc))
            return
        for item in pending:
            sym = str(item.get("symbol") or "").strip().upper()
            sid = str(item.get("signal_id") or "").strip()
            if not sym or not sid:
                continue
            self.submit_trigger(
                AnalysisRequest(
                    reason="setup_candidate",
                    symbols=(sym,),
                    priority=1,
                    payload={
                        "signal_id": sid,
                        "setup_type": item.get("setup_type"),
                        "direction": item.get("direction"),
                        "regime": item.get("regime"),
                        "score": item.get("score"),
                    },
                )
            )

    async def stop(self) -> None:
        """停止周期任务与周期收盘扫描调度器。"""
        self._stop_event.set()
        if self.bar_scheduler is not None:
            await self.bar_scheduler.stop()
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def reload(self) -> None:
        """重新加载 SQLite Provider/Agent 配置。"""
        await self.stop()
        self.service = None
        self.enabled = False
        await self.start()

    async def _configure(self) -> None:
        """从 SQLite 读取 Agent、供应商、模型与任务绑定；不会读取环境变量凭证。"""
        try:
            config = await self.agent_config_repository.get()
            providers = await self.provider_repository.list(include_secret=True)
            models = await self.model_repository.list()
            bindings = await self.binding_repository.list()
        except Exception as exc:
            self._reset(str(exc))
            return

        self.agent_config = config
        self.symbols = list(config.symbols) or ["BTC-USDT"]
        self.interval_seconds = config.interval_seconds
        self.configuration_error = ""

        provider_map = {item.provider_id: item for item in providers}
        usable: list[AIModelConfig] = []
        for model in models:
            provider = provider_map.get(model.provider_id)
            if model.enabled and provider is not None and provider.enabled:
                usable.append(model)
        if not usable:
            self._reset("未配置可用模型，请先在 AI 管理中添加供应商与模型")
            return

        default_model = next((item for item in usable if item.is_default), usable[0])
        routes: dict[str, TaskRoute] = {}
        cache: dict[str, TaskRoute] = {}
        errors: list[str] = []

        def build_route(model: AIModelConfig) -> TaskRoute | None:
            """按模型创建路由；同一模型只创建一次客户端。"""
            cached = cache.get(model.model_id)
            if cached is not None:
                return cached
            provider = provider_map[model.provider_id]
            try:
                client = create_llm_client(provider, model)
            except UnsupportedProviderError as exc:
                errors.append(f"{model.label}: {exc}")
                return None
            route = TaskRoute(
                client=client,
                temperature=float(model.temperature),
                max_tokens=model.max_tokens,
                model_id=model.model_id,
            )
            cache[model.model_id] = route
            return route

        default_route = build_route(default_model)
        if default_route is None:
            self._reset(errors[0] if errors else "默认模型不可用")
            return

        self.capabilities.register_ai_tasks(self.settings)
        prompt_registry = PromptRegistry()
        self.capabilities.register_prompts(prompt_registry, self.settings)
        composer = PromptComposer(prompt_registry)

        model_map = {item.model_id: item for item in usable}
        binding_map = {item.task: item.model_id for item in bindings}
        for task in get_ai_task_codes():
            model = model_map.get(binding_map.get(task, ""))
            route = build_route(model) if model is not None else None
            if route is not None:
                routes[task] = route

        self.router = LlmRouter(routes, default=default_route)
        self.provider = provider_map[default_model.provider_id]

        assert self.router is not None  # 上面已赋值，帮助类型检查器缩窄
        self.default_model = default_model

        catalog = ServiceCatalog(self.settings)
        internal_token = os.environ.get("ASTRA_INTERNAL_TOKEN", "")
        worker_url = catalog.url_for("worker")
        backend = RemoteToolBackend(
            worker_url,
            internal_token,
            timeout_seconds=self.provider.timeout_seconds,
        )
        self._backend = backend
        intel_backend = (
            RemoteIntelBackend(
                catalog.url_for("intel"),
                internal_token,
                timeout_seconds=self.provider.timeout_seconds,
            )
            if self.settings.intel_enabled
            else None
        )
        registry = build_tool_registry(
            backend,
            trade_mode=config.trade_mode,
            intel_backend=intel_backend,
        )
        workflow = LangGraphAgentWorkflow(
            self.router,
            registry,
            max_tool_calls=config.max_tool_calls,
            on_call=self._on_model_call,
            composer=composer,
        )
        self.enabled = bool(config.enabled)
        self.uses_langgraph = workflow.uses_langgraph
        self.scanner = SetupScanner(backend, self.signal_repository)
        outcome_tracker = OutcomeTracker(self.signal_repository, backend)
        self.bar_scheduler = BarCloseScheduler(
            scanner=self.scanner,
            signal_repository=self.signal_repository,
            outcome_tracker=outcome_tracker,
            symbols_provider=lambda: list(self.symbols),
            scope_provider=self._resolve_account_scope,
            on_candidate=self.submit_trigger,
            on_scan_complete=self._on_scan_complete,
        )
        # 无论自动调度是否开启，只要模型可用即构造 service，以支持手动「立即分析」。
        self.service = AgentService(
            self.repository,
            backend,
            workflow,
            on_call=self._on_cycle,
            section_collector=lambda syms: self.capabilities.collect_sections(syms, self.settings),
            signal_repository=self.signal_repository,
            scanner=self.scanner,
        )

    async def _resolve_account_scope(self) -> dict[str, Any]:
        """读取 Worker 当前主账户；失败时返回空归属，不影响运行。"""
        backend = self._backend
        if backend is None:
            return {}
        try:
            scope = await backend.get_account_scope()
        except Exception as exc:
            logger.warning("agent.account_scope_failed", error=str(exc))
            return {}
        self._account_scope = dict(scope)
        return self._account_scope

    async def _on_model_call(self, payload: dict[str, Any]) -> None:
        """持久化模型调用（附账户归属），并推送给 Worker 的实时事件总线。"""
        scope = self._account_scope
        record = await self.repository.add_model_call(
            **payload,
            exchange_id=int(scope.get("exchange_id") or 0),
            account_id=int(scope.get("account_id") or 0),
            account_label=str(scope.get("account_label") or ""),
        )
        await self._publish_event(record)

    async def _on_cycle(self, payload: dict[str, Any]) -> None:
        """推送一次 Agent 运行的最终结果或失败原因。"""
        await self._publish_event(payload)

    async def _on_scan_complete(
        self,
        results: list[Any],
        source: str,
        mode: str,
    ) -> None:
        """把本轮机会扫描（定时收盘或手动触发）逐币种摘要推送至实时动态流。"""
        items = [
            {
                "symbol": item.symbol,
                "regime": item.regime.value,
                "signals_created": len(item.persisted_signal_ids),
                "winner": item.winner.setup_type if item.winner is not None else None,
                "direction": item.winner.direction if item.winner is not None else None,
                "score": item.winner.score if item.winner is not None else None,
            }
            for item in results
        ]
        summary = {
            "event": "signal_scan",
            "source": source,
            "mode": mode,
            "scanned": len(results),
            "signals_created": sum(len(item.persisted_signal_ids) for item in results),
            "candidates": sum(1 for item in results if item.winner is not None),
            "items": items,
            "created_at_ms": utc_now_ms(),
        }
        self.last_scan = summary
        await self._publish_event(summary)

    async def _publish_event(self, payload: dict[str, Any]) -> None:
        """实时推送失败只影响动态流，不影响模型审计与交易。"""
        try:
            worker_events_url = ServiceCatalog(self.settings).url_for("worker", "/api/agent/events")
            async with httpx.AsyncClient(timeout=1.0, trust_env=False) as client:
                await client.post(
                    worker_events_url,
                    headers={TOKEN_HEADER: os.environ.get("ASTRA_INTERNAL_TOKEN", "")},
                    json={"event": "ai", "data": payload},
                )
        except Exception as exc:
            logger.warning("agent.event_publish_failed", error=str(exc))

    def _reset(self, error: str) -> None:
        """清空运行状态并记录配置错误。"""
        self.configuration_error = error
        self.agent_config = AgentRuntimeConfig()
        self.provider = None
        self.default_model = None
        self.router = None
        self.symbols = ["BTC-USDT"]
        self.interval_seconds = 300.0
        self.next_run_ms = None
        self.service = None
        self.enabled = False
        self.uses_langgraph = False
        self._backend = None
        self.scanner = None
        self.bar_scheduler = None
        self._account_scope = {}

    def submit_trigger(self, request: AnalysisRequest) -> TriggerSubmitResult:
        """向统一分析队列投递外部触发请求（如舆情异动）。"""
        return self.request_queue.submit(request, enforce_limits=True)

    async def run_once(self) -> AgentRunResult:
        """立即运行一次分析。"""
        if self.service is None:
            reason = (
                self.configuration_error or "未配置可用模型，请先在「模型配置」中添加供应商与模型"
            )
            raise RuntimeError(reason)
        account_scope = await self._resolve_account_scope()
        result = await self.service.run_cycle(
            self.symbols,
            trade_mode=self.agent_config.trade_mode,
            account_scope=account_scope,
            trigger={"reason": "manual"},
        )
        self.last_result = result
        self.last_run_ms = utc_now_ms()
        return result

    async def scan_signals_once(
        self,
        symbols: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """立即手动触发一次全币种（或指定币种）确定性机会扫描。"""
        if self.bar_scheduler is None or self.scanner is None:
            reason = self.configuration_error or "机会扫描器尚未初始化，请先确认 Agent 配置可用"
            raise RuntimeError(reason)
        scope = await self._resolve_account_scope()
        exchange_id = int(scope.get("exchange_id") or 0)
        account_id = int(scope.get("account_id") or 0)
        setup_cfg = await self.signal_repository.get_setup_config(
            exchange_id=exchange_id, account_id=account_id
        )
        mode = str(setup_cfg.get("mode") or "shadow").strip().lower()
        if mode == "off":
            return {
                "ok": False,
                "mode": "off",
                "scanned": 0,
                "signals_created": 0,
                "candidates": 0,
                "items": [],
                "message": "机会引擎当前为关闭模式（off），请先在「Agent 配置」中切换为 shadow 或 live",
            }
        results = await self.bar_scheduler.run_manual_scan(symbols=symbols)
        items = [
            {
                "symbol": item.symbol,
                "regime": item.regime.value,
                "signals_created": len(item.persisted_signal_ids),
                "winner": item.winner.setup_type if item.winner is not None else None,
                "direction": item.winner.direction if item.winner is not None else None,
                "score": item.winner.score if item.winner is not None else None,
            }
            for item in results
        ]
        return {
            "ok": True,
            "mode": mode,
            "scanned": len(results),
            "signals_created": sum(len(item.persisted_signal_ids) for item in results),
            "candidates": sum(1 for item in results if item.winner is not None),
            "items": items,
        }

    async def _loop(self) -> None:
        """按配置间隔运行。

        采用「固定节拍」而不是「固定延迟」：下一轮的开始时刻由本轮开始时刻
        加上配置间隔得出，等待时间要扣掉本轮已经消耗的时长。否则每轮
        实际周期会变成「分析耗时 + 间隔」，配置 180 秒会退化成 200 秒以上。
        """
        assert self.service is not None
        while not self._stop_event.is_set():
            cycle_started_ms = utc_now_ms()
            pending = self.request_queue.pop_pending()
            trigger = (
                {
                    "reason": pending.reason,
                    "symbols": list(pending.symbols),
                    **pending.payload,
                }
                if pending is not None
                else {"reason": "scheduled"}
            )
            try:
                account_scope = await self._resolve_account_scope()
                self.last_result = await self.service.run_cycle(
                    self.symbols,
                    trade_mode=self.agent_config.trade_mode,
                    account_scope=account_scope,
                    trigger=trigger,
                )
                self.last_run_ms = utc_now_ms()
            except Exception:
                # run_cycle 内部已记录异常并降级，这里只拦截它之外的意外。
                logger.exception("agent.loop_unexpected_error")
            if self.request_queue.has_pending():
                # 运行期间有新触发合并入队，立刻让出事件循环后进入下一轮。
                await asyncio.sleep(0)
                continue
            next_start_ms = cycle_started_ms + int(self.interval_seconds * 1000)
            self.next_run_ms = next_start_ms
            delay = max(0.0, (next_start_ms - utc_now_ms()) / 1000)
            if delay <= 0:
                await asyncio.sleep(0)
                continue
            wait_stop = asyncio.create_task(self._stop_event.wait())
            wait_trigger = asyncio.create_task(self.request_queue.wait_for_trigger(timeout=delay))
            try:
                await asyncio.wait(
                    {wait_stop, wait_trigger},
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                for task in (wait_stop, wait_trigger):
                    if not task.done():
                        task.cancel()

    def status(self) -> dict[str, Any]:
        """返回 Agent 状态。"""
        provider = self.provider
        model = self.default_model
        return {
            "enabled": self.enabled,
            "uses_langgraph": self.uses_langgraph,
            "symbols": self.symbols,
            "trade_mode": AgentTradeMode.normalize(self.agent_config.trade_mode).value,
            "interval_seconds": self.interval_seconds,
            "next_run_ms": self.next_run_ms,
            "provider_id": provider.provider_id if provider else None,
            "provider_name": provider.name if provider else "",
            "provider_type": provider.provider_type if provider else "",
            "base_url": provider.base_url if provider else "",
            "model": model.model_name if model else "",
            "task_models": self.router.describe() if self.router else {},
            "agent_enabled": self.agent_config.enabled,
            "configuration_error": self.configuration_error,
            "last_run_ms": self.last_run_ms,
            "last_status": self.last_result.status if self.last_result else None,
            "last_error": self.last_result.error if self.last_result else "",
        }
