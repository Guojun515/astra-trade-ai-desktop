"""Agent Runtime HTTP 服务与周期任务。"""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any

import httpx
import structlog
from fastapi import Depends, FastAPI, Header, HTTPException, Query

from astra_trade import __version__
from astra_trade.agent.config.agent import AgentRuntimeConfig, AgentTradeMode
from astra_trade.agent.config.models import AI_TASK_CODES, AIModelConfig, AIProviderConfig
from astra_trade.agent.llm.factory import UnsupportedProviderError, create_llm_client
from astra_trade.agent.llm.router import LlmRouter, TaskRoute
from astra_trade.agent.tools.remote import RemoteToolBackend
from astra_trade.agent.runtime.service import AgentRunResult, AgentService
from astra_trade.agent.tools.registry import build_tool_registry
from astra_trade.agent.workflow import LangGraphAgentWorkflow
from astra_trade.common.config import Settings, get_settings
from astra_trade.common.ipc.health import TOKEN_HEADER
from astra_trade.common.time import utc_now_ms
from astra_trade.storage.db import get_sessionmaker
from astra_trade.storage.repositories.agent import AgentRepository
from astra_trade.storage.repositories.ai import (
    AgentConfigRepository,
    AIModelRepository,
    AIProviderRepository,
    AITaskBindingRepository,
)

logger = structlog.get_logger(__name__)


class AgentRuntime:
    """Agent 服务容器，从 SQLite 加载 Provider 与 Agent 配置。"""

    def __init__(self, settings: Settings | None = None) -> None:
        """构建基础仓储与运行状态。"""
        self.settings = settings or get_settings()
        session_factory = get_sessionmaker()
        self.repository = AgentRepository(session_factory)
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

    async def start(self) -> None:
        """加载 SQLite 配置；仅当启用自动调度时启动周期分析任务。"""
        await self._reconcile_stale_executions()
        await self._configure()
        if self.service is None or not self.enabled:
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop())

    async def _reconcile_stale_executions(self) -> None:
        """启动对账：上次进程退出遗留的 running 僵尸运行统一标记为 failed。"""
        try:
            stale = await self.repository.fail_stale_executions(error="服务重启，上次运行未完成")
        except Exception as exc:
            # 对账失败不阻塞启动，只影响历史记录展示的整洁性。
            logger.warning("agent.stale_execution_reconcile_failed", error=str(exc))
            return
        if stale:
            logger.info("agent.stale_executions_reconciled", count=stale)

    async def stop(self) -> None:
        """停止周期任务。"""
        self._stop_event.set()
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
        usable = [
            model
            for model in models
            if model.enabled
            and (provider := provider_map.get(model.provider_id)) is not None
            and provider.enabled
        ]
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

        model_map = {item.model_id: item for item in usable}
        binding_map = {item.task: item.model_id for item in bindings}
        for task in AI_TASK_CODES:
            model = model_map.get(binding_map.get(task, ""))
            route = build_route(model) if model is not None else None
            if route is not None:
                routes[task] = route

        self.router = LlmRouter(routes, default=default_route)
        self.provider = provider_map[default_model.provider_id]
        self.default_model = default_model

        backend = RemoteToolBackend(
            f"http://127.0.0.1:{self.settings.worker_health_port}",
            os.environ.get("ASTRA_INTERNAL_TOKEN", ""),
            timeout_seconds=self.provider.timeout_seconds,
        )
        self._backend = backend
        registry = build_tool_registry(backend, trade_mode=config.trade_mode)
        workflow = LangGraphAgentWorkflow(
            self.router,
            registry,
            max_tool_calls=config.max_tool_calls,
            on_call=self._on_model_call,
        )
        self.enabled = bool(config.enabled)
        self.uses_langgraph = workflow.uses_langgraph
        # 无论自动调度是否开启，只要模型可用即构造 service，以支持手动「立即分析」。
        self.service = AgentService(self.repository, backend, workflow, on_call=self._on_cycle)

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

    async def _publish_event(self, payload: dict[str, Any]) -> None:
        """实时推送失败只影响动态流，不影响模型审计与交易。"""
        try:
            async with httpx.AsyncClient(timeout=1.0, trust_env=False) as client:
                await client.post(
                    f"http://127.0.0.1:{self.settings.worker_health_port}/api/agent/events",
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
        self._account_scope = {}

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
        )
        self.last_result = result
        self.last_run_ms = utc_now_ms()
        return result

    async def _loop(self) -> None:
        """按配置间隔运行。

        采用「固定节拍」而不是「固定延迟」：下一轮的开始时刻由本轮开始时刻
        加上配置间隔得出，等待时间要扣掉本轮已经消耗的时长。否则每轮
        实际周期会变成「分析耗时 + 间隔」，配置 180 秒会退化成 200 秒以上。
        """
        assert self.service is not None
        while not self._stop_event.is_set():
            cycle_started_ms = utc_now_ms()
            try:
                account_scope = await self._resolve_account_scope()
                self.last_result = await self.service.run_cycle(
                    self.symbols,
                    trade_mode=self.agent_config.trade_mode,
                    account_scope=account_scope,
                )
                self.last_run_ms = utc_now_ms()
            except Exception:
                # run_cycle 内部已记录异常并降级，这里只拦截它之外的意外。
                logger.exception("agent.loop_unexpected_error")
            next_start_ms = cycle_started_ms + int(self.interval_seconds * 1000)
            self.next_run_ms = next_start_ms
            delay = max(0.0, (next_start_ms - utc_now_ms()) / 1000)
            if delay <= 0:
                # 本轮耗时已超过间隔：立即进入下一轮，但让出事件循环避免饿死其它任务。
                await asyncio.sleep(0)
                continue
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
            except TimeoutError:
                continue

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


def create_agent_app(runtime: AgentRuntime, token: str) -> FastAPI:
    """创建 Agent API 应用。"""
    expected = token

    async def require_token(
        x_astra_token: str | None = Header(default=None, alias=TOKEN_HEADER),
    ) -> None:
        if not x_astra_token or not secrets.compare_digest(x_astra_token, expected):
            raise HTTPException(status_code=401, detail="无效的内部访问令牌")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await runtime.start()
        try:
            yield
        finally:
            await runtime.stop()

    app = FastAPI(
        title="AstraTrade Agent",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @app.get("/health")
    async def health(
        x_astra_token: str | None = Header(default=None, alias=TOKEN_HEADER),
    ) -> dict[str, Any]:
        """健康检查。"""
        if not x_astra_token or not secrets.compare_digest(x_astra_token, token):
            raise HTTPException(status_code=401, detail="无效的内部访问令牌")
        return {
            "status": "ok",
            "role": "agent",
            "version": __version__,
            "pid": os.getpid(),
            "time_ms": utc_now_ms(),
            "enabled": runtime.enabled,
        }

    @app.get("/api/status", dependencies=[Depends(require_token)])
    async def status() -> dict[str, Any]:
        """Agent 运行状态。"""
        return runtime.status()

    @app.post("/api/run", dependencies=[Depends(require_token)])
    async def run_once() -> dict[str, Any]:
        """手动触发一次分析。"""
        try:
            result = await runtime.run_once()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "execution_id": result.execution_id,
            "status": result.status,
            "executed": result.executed,
            "error": result.error,
            "decision": result.decision.model_dump() if result.decision else None,
        }

    @app.post("/api/reload", dependencies=[Depends(require_token)])
    async def reload_config() -> dict[str, Any]:
        """重新加载模型 Provider 与 Agent 配置。"""
        await runtime.reload()
        return runtime.status()

    @app.get("/api/decisions", dependencies=[Depends(require_token)])
    async def decisions(
        limit: int = Query(default=100, ge=1, le=500),
        before_ms: int | None = Query(default=None),
        before_id: int | None = Query(default=None),
        since_ms: int | None = Query(default=None),
        symbol: str | None = Query(default=None),
        action: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        """决策记录（支持游标分页与筛选）。"""
        return await runtime.repository.list_decisions(
            limit=limit,
            before_ms=before_ms,
            before_id=before_id,
            since_ms=since_ms,
            symbol=symbol,
            action=action,
        )

    @app.get("/api/executions", dependencies=[Depends(require_token)])
    async def executions(
        limit: int = Query(default=100, ge=1, le=1000),
        status: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        """运行记录（用于把失败的轮次也呈现在决策流里）。"""
        rows = await runtime.repository.list_executions(limit=limit)
        if status:
            wanted = {item.strip().lower() for item in status.split(",") if item.strip()}
            rows = [row for row in rows if str(row.get("status") or "").lower() in wanted]
        return rows

    @app.get("/api/tool-calls", dependencies=[Depends(require_token)])
    async def tool_calls(
        limit: int = Query(default=200, ge=1, le=1000),
        execution_ids: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        """工具调用记录（支持按运行 ID 批量筛选）。"""
        id_list = (
            [item.strip() for item in execution_ids.split(",") if item.strip()]
            if execution_ids is not None
            else None
        )
        return await runtime.repository.list_tool_calls(
            limit=limit,
            execution_ids=id_list,
        )

    return app


def run_agent_server(runtime: AgentRuntime, token: str, port: int) -> None:
    """阻塞运行 Agent API。"""
    import uvicorn

    uvicorn.run(
        create_agent_app(runtime, token),
        host="127.0.0.1",
        port=port,
        log_level="warning",
        # 沿用到 configure_logging 的 root handlers：开发环境进控制台，文件日志不丢。
        log_config=None,
        # 窗口版没有 stdout，避免 uvicorn 默认格式器探测控制台。
        use_colors=False,
    )


__all__ = ["AgentRuntime", "create_agent_app", "run_agent_server"]
