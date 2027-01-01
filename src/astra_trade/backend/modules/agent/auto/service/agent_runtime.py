"""Agent 运行时编排。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Any

import structlog

from astra_trade.backend.infra.db import get_sessionmaker
from astra_trade.backend.modules.agent.auto.job import (
    BarCloseScheduler,
    OutcomeTracker,
    SetupScanner,
)
from astra_trade.backend.modules.agent.auto.service.agent_service import AgentService
from astra_trade.backend.modules.agent.auto.service.capabilities import (
    TRADING_CAPABILITY,
    CapabilityRegistry,
    build_sentiment_capability,
)
from astra_trade.backend.modules.agent.auto.service.result import AgentRunResult
from astra_trade.backend.modules.agent.auto.workflow import LangGraphAgentWorkflow
from astra_trade.backend.modules.agent.common import (
    AnalysisRequest,
    AnalysisRequestQueue,
    TriggerSubmitResult,
)
from astra_trade.backend.modules.agent.prompts import PromptComposer, PromptRegistry
from astra_trade.backend.modules.agent.repository import (
    AgentRepository,
    GateRepository,
    PromptRepository,
    SignalRepository,
)
from astra_trade.backend.modules.agent.tools import build_tool_registry
from astra_trade.backend.modules.agent.tools.common import ToolRegistry
from astra_trade.backend.modules.agent.tools.service import ToolService, ToolSourceService
from astra_trade.backend.modules.llm.adapters import (
    UnsupportedProviderError,
    create_llm_client,
)
from astra_trade.backend.modules.llm.models.dto import AIModelConfig, AIProviderConfig
from astra_trade.backend.modules.llm.service import (
    AgentConfigService,
    LlmRouter,
    ModelConfigService,
    ProviderConfigService,
    TaskBindingConfigService,
    TaskRoute,
    get_ai_task_codes,
)
from astra_trade.common.config import Settings, get_settings
from astra_trade.common.domain.agent import AgentRuntimeConfig, AgentTradeMode
from astra_trade.common.utils.time import utc_now_ms

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.service import TradingAccountService

logger = structlog.get_logger(__name__)


class AgentRuntime:
    """Agent 服务容器，从 SQLite 加载 Provider 与 Agent 配置。"""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        managed_loops: bool = False,
    ) -> None:
        """构建基础仓储与运行状态。"""
        session_factory = get_sessionmaker()
        self._session_factory = session_factory
        self._managed_loops = managed_loops
        self._trading_service_provider: Any = None
        self._intel_service: Any | None = None
        self._event_publisher: Callable[[dict[str, Any]], Awaitable[None]] | None = None
        self.settings = settings or get_settings()
        self.repository = AgentRepository(session_factory)
        self.signal_repository = SignalRepository(session_factory)
        self.gate_repository = GateRepository(session_factory)
        self.agent_config_repository = AgentConfigService(session_factory)
        self.provider_repository = ProviderConfigService(session_factory)
        self.model_repository = ModelConfigService(session_factory)
        self.binding_repository = TaskBindingConfigService(session_factory)
        self.agent_config = AgentRuntimeConfig()
        self.provider: AIProviderConfig | None = None
        self.default_model: AIModelConfig | None = None
        self.router: LlmRouter | None = None
        self.symbols = ["BTC-USDT"]
        self.interval_seconds = 300.0
        self._task: asyncio.Task[None] | None = None
        self._bg_tasks: set[asyncio.Task[Any]] = set()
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
        self._backend: TradingAccountService | None = None
        self.tool_service: ToolService | None = None
        self.tool_source_service = ToolSourceService(self.tool_descriptors)
        self.scanner: SetupScanner | None = None
        self.bar_scheduler: BarCloseScheduler | None = None
        self.last_scan: dict[str, Any] | None = None
        self.capabilities = CapabilityRegistry()
        self.capabilities.register(TRADING_CAPABILITY)
        self.capabilities.register(
            build_sentiment_capability(
                self.settings,
                intel_provider=lambda: self._intel_service,
            )
        )
        self.request_queue = AnalysisRequestQueue()

    def attach_event_publisher(
        self,
        publisher: Callable[[dict[str, Any]], Awaitable[None]] | None,
    ) -> None:
        """注入实时事件发布回调（由单后台启动器连接到行情总线）。"""
        self._event_publisher = publisher

    def attach_services(
        self,
        *,
        trading_service: Any = None,
        intel_runtime: Any | None = None,
    ) -> None:
        """注入进程内交易账户服务与舆情运行时。

        ``trading_service`` 可传入返回当前主账户服务的无参工厂，
        以便运行重载账户后仍指向最新的服务对象。
        """
        self._trading_service_provider = trading_service
        self._intel_service = intel_runtime

    def build_tool_registry(self) -> ToolRegistry:
        """构建 Agent 内置工具注册表（行情 / 交易 / 舆情）。

        Returns:
            含全部已注入服务的工具注册表。
        """
        provider = self._trading_service_provider
        service = provider() if callable(provider) else provider
        return build_tool_registry(
            service,
            trade_mode=self.agent_config.trade_mode,
            intel_runtime=self._intel_service,
        )

    def tool_descriptors(self) -> list[dict[str, Any]]:
        """返回 Agent 内置工具的完整描述（供工具目录 API 使用）。"""
        try:
            service = self.tool_service
            if service is not None:
                return service.descriptors()
            return self.build_tool_registry().descriptors()
        except Exception:
            logger.warning("agent.tool_registry_unavailable")
            return []

    def _ensure_scanner(self) -> None:
        """初始化纯确定性 ``SetupScanner`` 与 ``BarCloseScheduler``（零 LLM 依赖）。"""
        if self._trading_service_provider is None:
            return
        factory = self._trading_service_provider
        service: TradingAccountService = factory() if callable(factory) else factory
        self._backend = service
        self.scanner = SetupScanner(service, self.signal_repository)
        outcome_tracker = OutcomeTracker(self.signal_repository, service)
        self.bar_scheduler = BarCloseScheduler(
            scanner=self.scanner,
            signal_repository=self.signal_repository,
            outcome_tracker=outcome_tracker,
            symbols_provider=lambda: list(self.symbols),
            scope_provider=self._resolve_account_scope,
            on_candidate=self._on_live_candidate,
            on_scan_complete=self._on_scan_complete,
        )

    async def start(self) -> None:
        """加载 SQLite 配置并启动零 LLM 确定性扫盘调度（由各账户 ``setup_config.mode`` 控制）。"""
        await self._reconcile_stale_executions()
        self._stop_event.clear()
        await self._configure()
        if self.bar_scheduler is not None and not self._managed_loops:
            self.bar_scheduler.start()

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

    def notify_bar_closed(self, bar: dict[str, Any]) -> None:
        """动态转发 K 线闭合事件至当前 ``bar_scheduler``（避免重载后监听器泄漏或失联）。"""
        sched = self.bar_scheduler
        if sched is not None:
            sched.notify_bar_closed(bar)

    def _on_live_candidate(self, request: AnalysisRequest) -> None:
        """接收 ``BarCloseScheduler`` 产出的 ``live`` 候选并直接异步投递确定性执行（零 LLM）。"""
        if request.reason != "setup_candidate":
            self.submit_trigger(request)
            return
        task = asyncio.create_task(self._execute_live_candidate(request))
        task.add_done_callback(
            lambda t: (
                logger.warning("agent.live_candidate_task_error", error=str(t.exception()))
                if not t.cancelled() and t.exception() is not None
                else None
            )
        )

    async def _execute_live_candidate(self, request: AnalysisRequest) -> None:
        """纯确定性 ``live`` 直通执行：复检 G10/G12 后直调 ``trading`` 下单（零 LLM、停写旧表/旧列）。"""
        from decimal import Decimal

        from astra_trade.backend.modules.agent.common import (
            _decimal_or_none,
            compute_risk_position_size,
        )
        from astra_trade.backend.modules.trading.service import (
            create_strategy as create_strategy_service,
        )

        backend = self._backend
        signal_id = str(request.payload.get("signal_id") or "").strip()
        if backend is None or not signal_id:
            return
        signal = await self.signal_repository.get_signal(signal_id)
        if signal is None or signal.get("status") != "candidate":
            return
        scope = await self._resolve_account_scope()
        ex_id = int(scope.get("exchange_id") or 0)
        acc_id = int(scope.get("account_id") or 0)
        setup_cfg = await self.signal_repository.get_setup_config(
            exchange_id=ex_id, account_id=acc_id
        )
        if str(setup_cfg.get("mode") or "off").strip().lower() != "live":
            return

        symbol = str(signal.get("symbol") or "").strip().upper()
        direction = str(signal.get("direction") or "").strip().lower()
        is_long = direction == "long"
        entry_low = _decimal_or_none(signal.get("entry_low")) or Decimal("0")
        entry_high = _decimal_or_none(signal.get("entry_high")) or Decimal("0")
        entry = _decimal_or_none(signal.get("suggested_entry")) or entry_high
        stop = _decimal_or_none(signal.get("stop_price")) or Decimal("0")
        target1 = _decimal_or_none(signal.get("target1"))
        target2 = _decimal_or_none(signal.get("target2"))
        if entry <= 0 or stop <= 0:
            return

        await self.gate_repository.ensure_defaults(exchange_id=ex_id, account_id=acc_id)
        gate_rows = await self.gate_repository.list_for_account(
            exchange_id=ex_id, account_id=acc_id
        )
        max_drift_atr = Decimal("0.25")
        g12_cap_mult = Decimal("1.5")
        g12_risk_pct: Decimal | None = Decimal("0.01")
        for grow in gate_rows:
            gcode = str(grow.get("gate_code") or "")
            raw_gp = grow.get("params")
            gparams: dict[str, Any] = raw_gp if isinstance(raw_gp, dict) else {}
            if gcode == "G10_PRICE_DRIFT" and gparams.get("max_drift_atr") is not None:
                max_drift_atr = Decimal(str(gparams["max_drift_atr"]))
            elif gcode == "G12_MIN_LOT_RISK":
                if gparams.get("min_lot_risk_cap_multiple") is not None:
                    g12_cap_mult = Decimal(str(gparams["min_lot_risk_cap_multiple"]))
                if gparams.get("risk_per_trade_pct") is not None:
                    parsed = _decimal_or_none(gparams["risk_per_trade_pct"])
                    g12_risk_pct = parsed if (parsed is not None and parsed > 0) else None
        fee_rate = Decimal(str(setup_cfg.get("fee_rate") or "0.0004"))

        raw_feats = signal.get("features")
        feats: dict[str, Any] = raw_feats if isinstance(raw_feats, dict) else {}
        s_tf = str(setup_cfg.get("structure_timeframe") or "").strip().lower()
        s_atr_val: Decimal | None = None
        for tf_key in dict.fromkeys(k for k in (s_tf, "1h", "4h", "1d") if k):
            bucket = feats.get(tf_key)
            if isinstance(bucket, dict) and bucket.get("atr14") is not None:
                s_atr_val = _decimal_or_none(bucket.get("atr14"))
                break
        drift_buf = (
            (s_atr_val * max_drift_atr)
            if s_atr_val and s_atr_val > 0
            else abs(entry - stop) * max_drift_atr
        )
        drift_ceiling = (entry_high + drift_buf) if is_long else (entry_low - drift_buf)
        try:
            ticker = await backend.get_market_data(symbol)
            live_price = _decimal_or_none(
                ticker.get("last_price") if isinstance(ticker, dict) else None
            )
        except Exception:
            live_price = None
        if live_price is not None and live_price > 0:
            drifted = (
                (live_price <= stop or live_price > drift_ceiling)
                if is_long
                else (live_price >= stop or live_price < drift_ceiling)
            )
            if drifted:
                await self.signal_repository.transition_status(
                    signal_id,
                    new_status="gate_rejected",
                    expected_statuses=["candidate"],
                    reject_code="G10_PRICE_DRIFT",
                )
                return

        account = await backend.get_account_info()
        risk_cfg = await backend.get_risk_config()
        equity = (
            _decimal_or_none(account.get("equity"))
            or _decimal_or_none(account.get("available"))
            or Decimal("0")
        )
        available = _decimal_or_none(account.get("available")) or equity
        max_pos = _decimal_or_none(risk_cfg.get("max_position_amount")) or Decimal("1000")
        max_total = _decimal_or_none(risk_cfg.get("max_total_position_amount")) or max_pos
        contract_size = Decimal("1")
        min_volume = Decimal("1")
        calc_grid = getattr(backend, "calculate_grid", None)
        if callable(calc_grid):
            with suppress(Exception):
                meta = await calc_grid(symbol, quantity_per_grid=1)
                if isinstance(meta, dict):
                    contract_size = _decimal_or_none(meta.get("contract_size")) or contract_size
                    min_volume = _decimal_or_none(meta.get("min_volume")) or min_volume
        lev = int(risk_cfg.get("max_leverage") or 1)
        sizing = compute_risk_position_size(
            equity=equity,
            available=available,
            entry_price=entry,
            stop_price=stop,
            contract_size=contract_size,
            min_volume=min_volume,
            leverage=lev,
            max_position_amount=max_pos,
            remaining_total_notional=max_total,
            risk_per_trade_pct=g12_risk_pct,
            fee_rate=fee_rate,
            min_lot_risk_cap_multiple=g12_cap_mult,
            size_factor=Decimal("1"),
        )
        if not sizing.approved:
            await self.signal_repository.transition_status(
                signal_id,
                new_status="gate_rejected",
                expected_statuses=["candidate"],
                reject_code=sizing.reject_code,
            )
            return

        try:
            created = await create_strategy_service(
                backend,
                {
                    "symbol": symbol,
                    "mode": "DIRECT",
                    "direction": direction,
                    "amount": str(sizing.amount),
                    "leverage": lev,
                    "entry_price": str(entry),
                    "stop_loss_price": str(stop),
                    "take_profit_price": str(target1) if target1 else None,
                    "take_profit_price_2": str(target2) if target2 else None,
                    "trigger_timeframe": str(setup_cfg.get("trigger_timeframe") or "1h"),
                    "source": "quant_direct",
                },
            )
            strategy_id = str(created.get("strategy_id") or "")
            if not strategy_id:
                raise RuntimeError("创建策略未返回 strategy_id")
            exec_res = await backend.execute_trade(
                {
                    "strategy_id": strategy_id,
                    "symbol": symbol,
                    "direction": direction,
                    "amount": str(sizing.amount),
                    "entry_price": str(entry),
                    "stop_loss_price": str(stop),
                    "take_profit_price": str(target1) if target1 else None,
                    "trigger_timeframe": str(setup_cfg.get("trigger_timeframe") or "1h"),
                }
            )
            st_text = str(exec_res.get("status") or "").lower()
            next_status = "pending_entry" if "pending" in st_text else "filled"
            await self.signal_repository.transition_status(
                signal_id,
                new_status=next_status,
                expected_statuses=["candidate"],
                strategy_id=strategy_id,
            )
            logger.info(
                "agent.live_candidate_executed",
                signal_id=signal_id,
                symbol=symbol,
                strategy_id=strategy_id,
                status=next_status,
            )
        except Exception as exc:
            logger.warning(
                "agent.live_candidate_failed",
                signal_id=signal_id,
                symbol=symbol,
                error=str(exc),
            )
            await self.signal_repository.transition_status(
                signal_id,
                new_status="failed",
                expected_statuses=["candidate"],
                reject_code="START_FAILED",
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
        # 确定性扫盘不依赖大模型或 agent_config.enabled，优先装配。
        self._ensure_scanner()

        provider_map = {item.provider_id: item for item in providers}
        usable: list[AIModelConfig] = []
        for model in models:
            provider = provider_map.get(model.provider_id)
            if model.enabled and provider is not None and provider.enabled:
                usable.append(model)
        if not usable:
            self._reset("未配置可用模型，请先在 AI 管理中添加供应商与模型", keep_scanner=True)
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
                reasoning_effort=model.default_reasoning_effort,
            )
            cache[model.model_id] = route
            return route

        default_route = build_route(default_model)
        if default_route is None:
            self._reset(errors[0] if errors else "默认模型不可用", keep_scanner=True)
            return

        self.capabilities.register_ai_tasks(self.settings)
        prompt_registry = PromptRegistry()
        self.capabilities.register_prompts(prompt_registry, self.settings)
        # 从主库加载用户提示词覆盖（必须在能力片段注册之后）；单条非法覆盖跳过并告警。
        try:
            overrides = await PromptRepository(self._session_factory).list_overrides()
        except Exception as exc:
            logger.warning("agent.prompt_overrides_load_failed", error=str(exc))
        else:
            for key, reason in prompt_registry.apply_overrides(overrides):
                logger.warning("agent.prompt_override_invalid", key=key, error=reason)
        composer = PromptComposer(prompt_registry)

        model_map = {item.model_id: item for item in usable}
        binding_map = {item.task: item.model_id for item in bindings}
        for task in get_ai_task_codes():
            selected_model = model_map.get(binding_map.get(task, ""))
            route = build_route(selected_model) if selected_model is not None else None
            if route is not None:
                routes[task] = route

        self.router = LlmRouter(routes, default=default_route)
        self.provider = provider_map[default_model.provider_id]

        assert self.router is not None  # 上面已赋值，帮助类型检查器缩窄
        self.default_model = default_model

        if self._trading_service_provider is not None:
            factory = self._trading_service_provider
            service: TradingAccountService = factory() if callable(factory) else factory
        else:
            # 单后台模式下交易服务由 bootstrap 注入进程内对象；
            # 缺失说明装配不完整，直接失败。
            raise RuntimeError("未注入交易服务，无法启动 Agent")
        self._backend = service
        if not self.settings.intel_enabled:
            intel_runtime = None
        elif self._intel_service is not None:
            intel_runtime = self._intel_service
        else:
            raise RuntimeError("未注入舆情运行时，无法启动 Agent 工具层")
        registry = build_tool_registry(
            service,
            trade_mode=config.trade_mode,
            intel_runtime=intel_runtime,
        )
        self._tool_registry = registry
        self.tool_service = ToolService(registry)
        workflow = LangGraphAgentWorkflow(
            self.router,
            self.tool_service,
            max_tool_calls=config.max_tool_calls,
            on_call=self._on_model_call,
            composer=composer,
        )
        self.enabled = bool(config.enabled)
        self.uses_langgraph = workflow.uses_langgraph
        if self.scanner is None or self.bar_scheduler is None:
            self._ensure_scanner()
        # 无论自动调度是否开启，只要模型可用即构造 service，以支持手动「立即分析」。
        self.service = AgentService(
            self.repository,
            service,
            workflow,
            on_call=self._on_cycle,
            section_collector=lambda syms: self.capabilities.collect_sections(syms, self.settings),
            signal_repository=self.signal_repository,
            scanner=self.scanner,
        )

    async def _resolve_account_scope(self) -> dict[str, Any]:
        """读取交易运行时当前主账户；失败时返回空归属，不影响运行。"""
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

    async def record_model_call(self, payload: dict[str, Any]) -> None:
        """供外部运行时（如舆情打标与总结）记录模型调用审计并推送实时事件。"""
        await self._on_model_call(payload)

    async def _on_model_call(self, payload: dict[str, Any]) -> None:
        """持久化模型调用（附账户归属），并推送给交易运行时的实时事件总线。"""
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
        publisher = self._event_publisher
        if publisher is None:
            logger.warning("agent.event_publish_skipped")
            return
        try:
            await publisher(payload)
        except Exception as exc:
            logger.warning("agent.event_publish_failed", error=str(exc))

    def _reset(self, error: str, *, keep_scanner: bool = False) -> None:
        """清空运行状态并记录配置错误（``keep_scanner=True`` 时保留零 LLM 扫盘器）。"""
        self.configuration_error = error
        self.provider = None
        self.default_model = None
        self.router = None
        self.next_run_ms = None
        self.service = None
        self.enabled = False
        self.uses_langgraph = False
        self.tool_service = None
        if not keep_scanner:
            self.agent_config = AgentRuntimeConfig()
            self.symbols = ["BTC-USDT"]
            self.interval_seconds = 300.0
            self._backend = None
            self.scanner = None
            self.bar_scheduler = None
            self._account_scope = {}

    def submit_trigger(
        self,
        request: AnalysisRequest,
        *,
        enforce_limits: bool | None = None,
    ) -> TriggerSubmitResult:
        """向统一分析队列投递分析请求；确定性候选信号免受外部事件冷却与日配额限制。"""
        effective_limits = (
            request.reason != "setup_candidate" if enforce_limits is None else enforce_limits
        )
        res = self.request_queue.submit(request, enforce_limits=effective_limits)
        if not res.accepted:
            logger.warning(
                "agent.trigger_rejected",
                reason=request.reason,
                symbols=list(request.symbols),
                reject_reason=res.reject_reason,
                signal_id=request.payload.get("signal_id"),
            )
        return res

    async def submit_external_trigger(self, body: dict[str, Any]) -> dict[str, Any]:
        """接收外部事件触发请求：高危新闻直接写入 ``G8_NEWS_COOL`` 冷却缓存并触发 ``risk_anomaly``。"""
        reason = str(body.get("reason") or "external").strip() or "external"
        raw_symbols = body.get("symbols") or []
        symbols = tuple(str(item).strip().upper() for item in raw_symbols if str(item).strip())
        if reason == "sentiment_event" and self.scanner is not None and symbols:
            self.scanner.record_high_impact_news(symbols)
            logger.info("agent.news_cooldown_recorded", symbols=list(symbols))
            with suppress(Exception):
                from astra_trade.backend.modules.agent.chat.service import (
                    ReportService,
                    build_report_repository,
                    send_report_webhook,
                )

                repo = build_report_repository(self)
                if repo is not None:

                    async def _notify_webhook(event: dict[str, Any]) -> None:
                        await send_report_webhook(event)

                    svc = ReportService(repo, runtime=self, webhook_notifier=_notify_webhook)
                    tasks = await svc.list_tasks()
                    for t in tasks:
                        if t.get("enabled") and t.get("template_type") == "risk_anomaly":
                            bg = asyncio.create_task(
                                svc.execute_task(str(t["task_id"]), trigger_source="event")
                            )
                            self._bg_tasks.add(bg)
                            bg.add_done_callback(self._bg_tasks.discard)
            return {"accepted": True, "merged": False, "reject_reason": ""}
        if not self.enabled or self.service is None:
            return {"accepted": False, "merged": False, "reject_reason": "Agent 未启用或未就绪"}
        priority = int(body.get("priority") or 5)
        payload = body.get("payload")
        request = AnalysisRequest(
            reason=reason,
            symbols=symbols,
            priority=priority,
            payload=dict(payload) if isinstance(payload, dict) else {},
        )
        res = self.submit_trigger(request)
        return {
            "accepted": res.accepted,
            "merged": res.merged,
            "reject_reason": res.reject_reason,
        }

    def reset_scanner_cache(self) -> None:
        """清空机会扫描器的多周期 K 线内存缓存（切换 K 线时区基准后调用）。"""
        scanner = self.scanner
        if scanner is not None and hasattr(scanner, "_frame_cache"):
            scanner._frame_cache.clear()

    async def list_watched_symbols(self) -> list[str]:
        """汇总所有账户 ``setup_config.symbols`` 的并集，为空时回退内存默认列表。"""
        syms = await self.signal_repository.list_watched_symbols()
        return syms or list(self.symbols)

    async def run_once(self) -> AgentRunResult:
        """立即运行一次分析（优先使用当前账户 ``setup_config.symbols``）。"""
        if self.service is None:
            reason = (
                self.configuration_error or "未配置可用模型，请先在「模型配置」中添加供应商与模型"
            )
            raise RuntimeError(reason)
        account_scope = await self._resolve_account_scope()
        setup_cfg = await self.signal_repository.get_setup_config(
            exchange_id=int(account_scope.get("exchange_id") or 0),
            account_id=int(account_scope.get("account_id") or 0),
        )
        acct_symbols = [
            str(s).strip().upper() for s in (setup_cfg.get("symbols") or []) if str(s).strip()
        ]
        result = await self.service.run_cycle(
            acct_symbols or self.symbols,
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
        mode = str(setup_cfg.get("mode") or "off").strip().lower()
        if mode != "live":
            return {
                "ok": False,
                "mode": "off",
                "scanned": 0,
                "signals_created": 0,
                "candidates": 0,
                "items": [],
                "message": "机会引擎当前为关闭模式（off），请先在「信号配置」中切换为 live",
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

    async def run_agent_loop(self, stop_event: asyncio.Event) -> None:
        """受管 ``agent.loop`` job：0.2.3 已撤出周期 LLM 交易巡检，仅保持空闲托管。"""
        logger.info("agent.loop_idle_mode_quant_direct")
        await stop_event.wait()

    async def run_bar_scheduler_loop(self, stop_event: asyncio.Event) -> None:
        """受管 ``agent.bar_scheduler`` job：响应 K 线收盘事件即时扫描，并保留 3s 定时兜底。"""
        while not stop_event.is_set():
            scheduler = self.bar_scheduler
            if scheduler is None or self._stop_event.is_set():
                await self._wait_managed(stop_event, 0.5, wake_on_reload=False)
                continue
            scheduler._bar_wake_event.clear()
            try:
                await scheduler.run_due_scan()
            except Exception:
                logger.exception("scheduler.unexpected_error")
            delay = min(3.0, await scheduler.next_sleep_seconds())
            await self._wait_managed(stop_event, delay, extra_wake=scheduler._bar_wake_event)

    async def _wait_managed(
        self,
        stop_event: asyncio.Event,
        seconds: float,
        *,
        wake_on_reload: bool = True,
        extra_wake: asyncio.Event | None = None,
    ) -> None:
        """等待指定秒数，期间响应受管 job 停止、重载或 K 线收盘事件即时唤醒。"""
        if not wake_on_reload and extra_wake is None:
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=max(0.0, seconds))
            return
        waiters = [asyncio.create_task(stop_event.wait())]
        if wake_on_reload:
            waiters.append(asyncio.create_task(self._stop_event.wait()))
        if extra_wake is not None:
            waiters.append(asyncio.create_task(extra_wake.wait()))
        try:
            await asyncio.wait(
                waiters,
                timeout=max(0.0, seconds),
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for task in waiters:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*waiters, return_exceptions=True)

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
