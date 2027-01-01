"""单一后台进程内的运行时启动器。

职责：
1. 构建各业务模块运行时（worker / agent / intel）并完成进程内依赖注入；
2. 管理各模块运行时的启动、停止、重启、状态快照与日志读取；
3. 不拉起子进程、不创建内部 HTTP 子应用，模块间调用全部在进程内完成。
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from typing import Any

import structlog

from astra_trade import __version__
from astra_trade.backend.jobs import JobManager
from astra_trade.common.config import Settings
from astra_trade.common.contracts import BackendStatusDTO, RuntimeStatusDTO
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

# 状态变化监听器：状态 API 用它把事件推送到 WebSocket。
StateListener = Callable[[dict[str, Any]], Awaitable[None]]

# 受管 job 名称（bootstrap 统一托管各模块后台循环）。
TRADING_CYCLE_JOB_NAME = "trading.cycle"
MARKET_DERIVATIVE_COLLECTOR_JOB_NAME = "market.derivative_collector"
AGENT_LOOP_JOB_NAME = "agent.loop"
AGENT_BAR_SCHEDULER_JOB_NAME = "agent.bar_scheduler"
INTEL_SCHEDULER_JOB_NAME = "intel.scheduler"
INTEL_AGGREGATE_JOB_NAME = "intel.aggregate"
INTEL_RETENTION_JOB_NAME = "intel.retention"


class BackendBootstrap:
    """单一后台进程内的运行时与行情总线生命周期管理。

    所有模块 runtime 均运行在同一进程与同一事件循环中，模块之间直接通过
    进程内服务对象与回调协作，不再通过 HTTP/ASGI 子应用转发。
    """

    _RUNTIME_NAMES = ("worker", "agent", "intel", "chat")

    def __init__(
        self,
        settings: Settings,
        token: str,
        listener: StateListener | None = None,
    ) -> None:
        """构建所有模块运行时并完成进程内注入。"""
        from astra_trade.backend.infra.events import InProcessMarketRelay
        from astra_trade.backend.modules.agent.auto.service import (
            AgentRuntime,
            register_gate_rollback_handler,
        )
        from astra_trade.backend.modules.agent.chat.job import (
            CHAT_RETENTION_JOB_NAME,
            CHAT_SCHEDULER_JOB_NAME,
            ChatRetentionJob,
            ChatSchedulerJob,
        )
        from astra_trade.backend.modules.agent.chat.service import (
            ChatRuntime,
            register_proposal_rollback_handler,
        )
        from astra_trade.backend.modules.agent.prompts import PromptService
        from astra_trade.backend.modules.intel.service import IntelRuntime
        from astra_trade.backend.modules.market.job import MarketInterestRouter
        from astra_trade.backend.modules.system.job import (
            SYSTEM_CLEANUP_JOB_NAME,
            SystemCleanupJob,
        )
        from astra_trade.backend.modules.system.service import (
            register_default_rollback_handlers,
            save_last_cleanup_ms,
        )
        from astra_trade.backend.modules.trading.service import build_default_runtime

        self._settings = settings
        self._token = token
        self._listener = listener
        self._lifecycle_lock = asyncio.Lock()
        self._started: set[str] = set()
        self._states: dict[str, str] = {"worker": "stopped", "agent": "stopped", "chat": "stopped"}
        self._states["intel"] = "stopped" if settings.intel_enabled else "disabled"
        self._errors: dict[str, str] = {}
        self._started_at_ms: int | None = None

        self.prompt_provider = PromptService()
        self.agent_runtime = AgentRuntime(settings, managed_loops=True)
        # 交易侧需要读取 AI 决策明细并在平仓/止损后回写信号状态，复用 Agent 仓储实现端口。
        self.worker_runtime = build_default_runtime(
            settings,
            managed_loops=True,
            decision_lookup=self.agent_runtime.repository,
            signal_status=self.agent_runtime.signal_repository,
        )
        self.intel_runtime = IntelRuntime(
            settings,
            prompt_provider=self.prompt_provider,
            trigger_callback=self.agent_runtime.submit_external_trigger,
            on_model_call=self.agent_runtime.record_model_call,
            watched_symbols_provider=self.agent_runtime.list_watched_symbols,
            managed_loops=True,
        )
        self.agent_runtime.attach_services(
            trading_service=self.worker_runtime.account_service_for,
            intel_runtime=self.intel_runtime if settings.intel_enabled else None,
        )
        self.agent_runtime.attach_event_publisher(self._publish_agent_event)
        register_default_rollback_handlers()
        register_gate_rollback_handler(self.agent_runtime)
        register_proposal_rollback_handler(self.agent_runtime)
        self.chat_runtime = ChatRuntime(settings, prompt_provider=self.prompt_provider)
        self.chat_runtime.attach_services(
            trading_service=self.worker_runtime.account_service_for,
            intel_runtime=self.intel_runtime if settings.intel_enabled else None,
        )
        self.market_relay = InProcessMarketRelay(
            self.worker_runtime.market_hub,
            router_factory=MarketInterestRouter,
        )
        self.jobs = JobManager()
        self.system_cleanup_job = SystemCleanupJob(
            worker_cleanup=self._cleanup_worker_caches,
            market_history_archiver=self._archive_market_history,
            market_history_pruner=self._prune_market_history,
            save_last_cleanup=save_last_cleanup_ms,
        )
        self.jobs.register_runner(
            SYSTEM_CLEANUP_JOB_NAME,
            self._run_system_cleanup_job,
        )
        # 各业务模块的长驻循环统一由 JobManager 托管：独立异常捕获、退避重启与状态上报。
        self.jobs.register_runner(
            TRADING_CYCLE_JOB_NAME,
            self.worker_runtime.run_cycle_loop,
        )
        self.jobs.register_runner(
            MARKET_DERIVATIVE_COLLECTOR_JOB_NAME,
            self.worker_runtime.run_derivative_collector_loop,
        )
        self.jobs.register_runner(
            AGENT_LOOP_JOB_NAME,
            self.agent_runtime.run_agent_loop,
        )
        self.jobs.register_runner(
            AGENT_BAR_SCHEDULER_JOB_NAME,
            self.agent_runtime.run_bar_scheduler_loop,
        )
        if hasattr(self.worker_runtime.market_hub, "add_bar_closed_listener"):
            self.worker_runtime.market_hub.add_bar_closed_listener(
                self.agent_runtime.notify_bar_closed
            )
        if settings.intel_enabled:
            self.jobs.register_runner(
                INTEL_SCHEDULER_JOB_NAME,
                self.intel_runtime.run_sources_loop,
            )
            self.jobs.register_runner(
                INTEL_AGGREGATE_JOB_NAME,
                self.intel_runtime.run_aggregate_loop,
            )
            self.jobs.register_runner(
                INTEL_RETENTION_JOB_NAME,
                self.intel_runtime.run_retention_loop,
            )

        def _get_report_service() -> Any:
            from astra_trade.backend.modules.agent.chat.service import (
                ReportService,
                build_report_repository,
                send_report_webhook,
            )

            repo = build_report_repository(self.agent_runtime)
            if repo is None:
                return None

            async def _notify_all(event: dict[str, Any]) -> None:
                await self._publish_agent_event(event)
                await send_report_webhook(event)

            return ReportService(repo, runtime=self.agent_runtime, webhook_notifier=_notify_all)

        self.chat_scheduler_job = ChatSchedulerJob(
            notify=self._publish_agent_event,
            report_service_provider=_get_report_service,
        )
        self.chat_retention_job = ChatRetentionJob(
            attachments_dir=self.chat_runtime.attachments_dir,
            datasets_dir=self.chat_runtime.datasets_dir,
            exports_dir=self.chat_runtime.exports_dir,
        )
        self.jobs.register_runner(
            CHAT_SCHEDULER_JOB_NAME,
            self.chat_scheduler_job.run_loop,
        )
        self.jobs.register_runner(
            CHAT_RETENTION_JOB_NAME,
            self.chat_retention_job.run_loop,
        )

    async def _cleanup_worker_caches(self, deep: bool) -> dict[str, Any]:
        """清理交易运行时持有的行情残留与过期缓存（供系统清理 job 调用）。"""
        from astra_trade.backend.modules.market import service as market_service

        return await market_service.cleanup_market_state(self.worker_runtime, deep=deep)

    async def _archive_market_history(self, cutoff_ms: int) -> tuple[bool, int, str]:
        """裁剪前将历史已收盘 K 线归档并校验至 Parquet 研究冷湖。"""
        from astra_trade.backend.modules.market import service as market_service

        return await market_service.archive_closed_klines(cutoff_ms)

    async def _prune_market_history(self, cutoff_ms: int) -> int:
        """裁剪截止时间之前的已收盘 K 线（供系统清理 job 调用）。"""
        from astra_trade.backend.modules.market import service as market_service

        return await market_service.prune_closed_klines(cutoff_ms)

    async def _run_system_cleanup_job(self, stop_event: asyncio.Event) -> None:
        """运行系统定期清理 job，异常由受管 job 统一捕获并退避重启。"""
        await self.system_cleanup_job.run_loop(stop_event)

    async def _publish_agent_event(self, payload: dict[str, Any]) -> None:
        """把 Agent 事件直接写入交易运行时的行情事件总线。"""
        await self.worker_runtime.publish_agent_event(payload)

    def set_listener(self, listener: StateListener | None) -> None:
        """设置状态变化监听器。"""
        self._listener = listener

    async def _start_runtime_locked(self, name: str) -> None:
        """在生命周期锁内启动单个模块运行时（失败记录为 error 而不抛出）。"""
        if name in self._started or self._states.get(name) in {"running", "starting"}:
            return
        runtime: Any = {
            "worker": self.worker_runtime,
            "agent": self.agent_runtime,
            "intel": self.intel_runtime,
            "chat": self.chat_runtime,
        }.get(name)
        if runtime is None:
            return
        self._states[name] = "starting"
        try:
            await runtime.start()
        except Exception as exc:
            self._states[name] = "error"
            self._errors[name] = str(exc)
            logger.exception("backend.runtime_start_failed", runtime=name)
            return
        self._started.add(name)
        self._states[name] = "running"
        self._errors.pop(name, None)
        logger.info("backend.runtime_started", runtime=name)

    async def _stop_runtime_locked(self, name: str) -> None:
        """在生命周期锁内停止单个模块运行时。"""
        state = self._states.get(name, "stopped")
        if state in {"stopped", "disabled"} and name not in self._started:
            return
        runtime: Any = {
            "worker": self.worker_runtime,
            "agent": self.agent_runtime,
            "intel": self.intel_runtime,
            "chat": self.chat_runtime,
        }.get(name)
        if runtime is not None:
            self._states[name] = "stopping"
            try:
                await runtime.stop()
            except Exception as exc:
                self._errors[name] = str(exc)
                logger.exception("backend.runtime_stop_failed", runtime=name)
        self._started.discard(name)
        self._states[name] = (
            "disabled" if name == "intel" and not self._settings.intel_enabled else "stopped"
        )

    async def start_all(self) -> None:
        """启动全部已启用的进程内模块运行时。"""
        async with self._lifecycle_lock:
            self._started_at_ms = utc_now_ms()
            # 启动前把用户提示词覆盖同步给提示词中心，避免运行时沿用内置默认值。
            try:
                await self.prompt_provider.refresh_overrides()
            except Exception as exc:
                logger.warning("backend.prompt_overrides_refresh_failed", error=str(exc))
            for name in self._RUNTIME_NAMES:
                if name == "intel" and not self._settings.intel_enabled:
                    logger.info("backend.runtime_skip_disabled", runtime=name)
                    continue
                await self._start_runtime_locked(name)
            self.jobs.start_all()
            await self._publish_status()

    async def stop_all(self) -> None:
        """按逆序停止全部进程内模块运行时。"""
        async with self._lifecycle_lock:
            await self.jobs.stop_all()
            for name in reversed(self._RUNTIME_NAMES):
                await self._stop_runtime_locked(name)
            self._started_at_ms = None
            await self._publish_status()

    async def restart_all(self) -> None:
        """按逆序停止后重新启动全部运行时与受管 job。"""
        await self.stop_all()
        await self.start_all()

    def _backend_state(self) -> str:
        """聚合进程内运行时状态，生成单一后台服务状态。"""
        names = [n for n in self._RUNTIME_NAMES if n != "intel" or self._settings.intel_enabled]
        states = [self._states.get(n, "stopped") for n in names]
        if any(s == "error" for s in states):
            return "error"
        if states and all(s == "running" for s in states):
            return "healthy"
        if any(s in {"running", "starting"} for s in states):
            return "starting"
        return "stopped"

    def status(self) -> BackendStatusDTO:
        """获取后台服务及其模块运行时状态快照。"""
        errors = "; ".join(
            f"{name}: {error}" for name, error in sorted(self._errors.items()) if error
        )
        runtimes = tuple(
            RuntimeStatusDTO(
                name=name,
                state=self._states.get(name, "stopped"),
                started_at_ms=(
                    self._started_at_ms if self._states.get(name) == "running" else None
                ),
                last_error=self._errors.get(name),
            )
            for name in self._RUNTIME_NAMES
        )
        return BackendStatusDTO(
            pid=os.getpid(),
            version=__version__,
            state=self._backend_state(),
            started_at_ms=self._started_at_ms,
            last_error=errors or None,
            runtimes=runtimes,
        )

    def register_job(
        self,
        name: str,
        runner: Callable[[asyncio.Event], Awaitable[None]],
        *,
        backoff_initial_seconds: float = 1.0,
        backoff_max_seconds: float = 60.0,
        stable_after_seconds: float = 60.0,
        stop_timeout_seconds: float = 5.0,
    ) -> None:
        """注册受管 job（供模块 job 与测试使用）。"""
        self.jobs.register_runner(
            name,
            runner,
            backoff_initial_seconds=backoff_initial_seconds,
            backoff_max_seconds=backoff_max_seconds,
            stable_after_seconds=stable_after_seconds,
            stop_timeout_seconds=stop_timeout_seconds,
        )

    def job_statuses(self) -> list[dict[str, Any]]:
        """返回全部受管 job 状态快照（供健康状态上报）。"""
        return self.jobs.snapshot()

    async def start_job(self, name: str) -> None:
        """启动指定受管 job。"""
        await self.jobs.start(name)

    async def stop_job(self, name: str) -> None:
        """优雅停止指定受管 job。"""
        await self.jobs.stop(name)

    async def restart_job(self, name: str) -> None:
        """重启指定受管 job。"""
        await self.jobs.restart(name)

    async def aclose(self) -> None:
        """停止后台 job、模块运行时与行情中继，释放启动器持有的资源。"""
        await self.stop_all()
        relay = getattr(self, "market_relay", None)
        if relay is not None:
            await relay.stop()

    async def _publish_status(self) -> None:
        """向监听器广播后台状态变化事件。"""
        if self._listener is None:
            return
        event = {
            "type": "backend_status",
            "status": self.status().model_dump(),
        }
        try:
            await self._listener(event)
        except Exception:
            logger.exception("backend.emit_failed")
