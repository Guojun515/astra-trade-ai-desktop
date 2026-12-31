"""单一后台 FastAPI 应用装配入口。

仅负责创建运行时上下文、注册应用级中间件与生命周期，并把各业务模块的
``api`` 路由汇总挂载；具体业务接口实现在 ``backend/modules/*/api/``。

安全约定：
- ``/api/health`` 不校验令牌，仅用于存活探测；
- 其他 HTTP 接口必须携带 ``X-Astra-Token``；
- WebSocket 通过 ``?token=`` 校验。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from astra_trade import __version__
from astra_trade.backend.bootstrap import BackendBootstrap
from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.infra.events import EventHub
from astra_trade.backend.infra.http import (
    AuthProvider,
    TokenAuthProvider,
    attach_http_middlewares,
    register_exception_handlers,
)
from astra_trade.backend.modules.agent.api import (
    build_auto_gateway_router,
    build_chat_router,
    build_prompts_router,
    gates_router,
    reports_router,
    tools_router,
)
from astra_trade.backend.modules.exchange.api import (
    accounts_router,
    exchanges_router,
    leverage_router,
)
from astra_trade.backend.modules.intel.api import (
    news_router,
    sentiment_router,
    sources_router,
)
from astra_trade.backend.modules.llm.api import (
    config_router,
    logs_router,
    models_router,
    providers_router,
    tasks_router,
)
from astra_trade.backend.modules.market import service as _market_service
from astra_trade.backend.modules.market.api import (
    derivatives_router,
    market_ws_router,
    quotes_router,
    tickers_router,
)
from astra_trade.backend.modules.system.api import (
    build_status_ws_router,
    health_router,
    lifecycle_router,
    settings_router,
    system_router,
)
from astra_trade.backend.modules.trading import service as _trading_service
from astra_trade.backend.modules.trading.api import (
    dashboard_router,
    orders_router,
    risk_router,
    strategies_router,
)
from astra_trade.common.config import get_settings


async def _agent_token_summary() -> dict[str, Any]:
    """延迟调用 Agent 服务读取 Token 统计。"""
    from astra_trade.backend.modules.agent.auto.service import model_token_summary

    return await model_token_summary()


async def _agent_model_calls(model_id: str | None, limit: int) -> list[dict[str, Any]]:
    """延迟调用 Agent 服务读取模型调用日志。"""
    from astra_trade.backend.modules.agent.auto.service import list_model_call_logs

    return await list_model_call_logs(model_id=model_id, limit=limit)


async def _prune_market_history(cutoff_ms: int) -> int:
    """延迟调用行情服务裁剪已收盘 K 线。"""
    return await _market_service.prune_closed_klines(cutoff_ms)


def create_app(
    manager: BackendBootstrap,
    token: str,
    start_runtime: bool = True,
    *,
    bootstrap: BackendBootstrap | None = None,
    worker_runtime: Any | None = None,
    agent_runtime: Any | None = None,
    intel_runtime: Any | None = None,
    chat_runtime: Any | None = None,
    market_relay: Any | None = None,
    auth_provider: AuthProvider | None = None,
) -> FastAPI:
    """创建单一后台 FastAPI 应用。

    Args:
        manager: 运行时管理器（生产为单进程 ``BackendBootstrap``，测试可注入替身）。
        token: 内部访问令牌。
        start_runtime: 应用启动时是否自动启动后台运行时（测试时可关闭）。
        bootstrap: 单进程启动器；传入时复用其中的运行时与行情转发器。
        worker_runtime: 交易运行时；省略时取启动器提供的实例。
        agent_runtime: Agent 运行时；省略时取启动器提供的实例。
        intel_runtime: 舆情运行时；省略时取启动器提供的实例。
        chat_runtime: 对话运行时；省略时取启动器提供的实例。
        market_relay: 行情中继；省略时取启动器提供的实例。
        auth_provider: 可插拔鉴权提供者；省略时默认使用基于 ``token`` 的 ``TokenAuthProvider``。

    Returns:
        配置好 HTTP 与 WebSocket 路由的 FastAPI 应用。
    """
    settings = get_settings()
    prompt_provider: Any = None
    if bootstrap is not None:
        worker_runtime = worker_runtime or getattr(bootstrap, "worker_runtime", None)
        agent_runtime = agent_runtime or getattr(bootstrap, "agent_runtime", None)
        intel_runtime = intel_runtime or getattr(bootstrap, "intel_runtime", None)
        chat_runtime = chat_runtime or getattr(bootstrap, "chat_runtime", None)
        market_relay = market_relay or getattr(bootstrap, "market_relay", None)
        prompt_provider = getattr(bootstrap, "prompt_provider", None)

    worker_cleanup: Callable[[bool], Awaitable[dict[str, Any]]] | None = None
    set_kline_session_mode: Callable[[str], None] | None = None
    reset_agent_scanner_cache: Callable[[], None] | None = None
    test_exchange: Callable[[str | None], Awaitable[Any]] | None = None
    list_leverage: Callable[[str | None, bool], Awaitable[Any]] | None = None
    save_leverage: Callable[[str | None, dict[str, Any]], Awaitable[Any]] | None = None
    sync_leverage: Callable[[str | None, dict[str, Any]], Awaitable[Any]] | None = None
    if worker_runtime is not None:
        worker = worker_runtime

        async def _cleanup_worker(deep: bool) -> dict[str, Any]:
            """清理交易运行时持有的行情残留与过期缓存。"""
            return await _market_service.cleanup_market_state(worker, deep=deep)

        def _apply_session_mode(mode: str) -> None:
            """应用 K 线时区基准并清空行情查询缓存。"""
            _market_service.set_kline_session_mode(worker, mode)

        async def _test_exchange(account: str | None) -> Any:
            """测试指定账户的交易所连接。"""
            return await _trading_service.test_exchange(worker, account)

        async def _list_leverage(account: str | None, refresh: bool) -> Any:
            """读取账户-合约杠杆配置。"""
            return await _trading_service.list_leverage(worker, account, refresh=refresh)

        async def _save_leverage(account: str | None, body: dict[str, Any]) -> Any:
            """保存账户期望杠杆。"""
            return await _trading_service.save_leverage(worker, account, body)

        async def _sync_leverage(account: str | None, body: dict[str, Any]) -> Any:
            """保存并下发账户杠杆到交易所。"""
            return await _trading_service.sync_leverage(worker, account, body)

        worker_cleanup = _cleanup_worker
        set_kline_session_mode = _apply_session_mode
        test_exchange = _test_exchange
        list_leverage = _list_leverage
        save_leverage = _save_leverage
        sync_leverage = _sync_leverage
    if agent_runtime is not None:
        candidate = getattr(agent_runtime, "reset_scanner_cache", None)
        if callable(candidate):
            reset_agent_scanner_cache = candidate

    hub = EventHub()
    ctx = GatewayContext(
        settings=settings,
        manager=manager,
        token=token,
        worker_runtime=worker_runtime,
        agent_runtime=agent_runtime,
        intel_runtime=intel_runtime,
        chat_runtime=chat_runtime,
        hub=hub,
        market_relay=market_relay,
        prompt_provider=prompt_provider,
        agent_token_summary=_agent_token_summary,
        agent_model_calls=_agent_model_calls,
        market_history_pruner=_prune_market_history,
        worker_cleanup=worker_cleanup,
        set_kline_session_mode=set_kline_session_mode,
        reset_agent_scanner_cache=reset_agent_scanner_cache,
        test_exchange=test_exchange,
        list_leverage=list_leverage,
        save_leverage=save_leverage,
        sync_leverage=sync_leverage,
    )
    manager.set_listener(hub.publish)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        """管理应用启动与关闭时的后台运行时生命周期。"""
        if start_runtime:
            await manager.start_all()
            if market_relay is not None:
                market_relay.start()
        try:
            yield
        finally:
            if market_relay is not None:
                await market_relay.stop()
            await manager.stop_all()

    docs_enabled = settings.docs_enabled
    app = FastAPI(
        title="AstraTrade Backend",
        version=__version__,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )

    # 共享运行时与鉴权提供者统一挂载至 app.state，供静态路由通过 Depends() 注入。
    app.state.settings = settings
    app.state.manager = manager
    app.state.worker_runtime = worker_runtime
    app.state.agent_runtime = agent_runtime
    app.state.intel_runtime = intel_runtime
    app.state.chat_runtime = chat_runtime
    app.state.hub = hub
    app.state.market_relay = market_relay
    app.state.prompt_provider = prompt_provider
    app.state.agent_token_summary = _agent_token_summary
    app.state.agent_model_calls = _agent_model_calls
    app.state.market_history_pruner = _prune_market_history
    app.state.worker_cleanup = worker_cleanup
    app.state.set_kline_session_mode = set_kline_session_mode
    app.state.reset_agent_scanner_cache = reset_agent_scanner_cache
    app.state.test_exchange = test_exchange
    app.state.list_leverage = list_leverage
    app.state.save_leverage = save_leverage
    app.state.sync_leverage = sync_leverage
    app.state.auth_provider = auth_provider or TokenAuthProvider(token)

    register_exception_handlers(app)
    attach_http_middlewares(app, settings)

    # 标准化静态路由（基于 app.state + Depends()）
    app.include_router(health_router)
    app.include_router(lifecycle_router)
    app.include_router(system_router)
    app.include_router(settings_router)
    app.include_router(build_status_ws_router(ctx, app))
    app.include_router(dashboard_router)
    app.include_router(orders_router)
    app.include_router(strategies_router)
    app.include_router(risk_router)
    app.include_router(gates_router)
    app.include_router(reports_router)
    app.include_router(tools_router)
    app.include_router(providers_router)
    app.include_router(models_router)
    app.include_router(tasks_router)
    app.include_router(config_router)
    app.include_router(logs_router)
    app.include_router(exchanges_router)
    app.include_router(accounts_router)
    app.include_router(leverage_router)
    app.include_router(sources_router)
    app.include_router(news_router)
    app.include_router(sentiment_router)
    app.include_router(tickers_router)
    app.include_router(derivatives_router)
    app.include_router(quotes_router)
    app.include_router(market_ws_router)

    # 其余尚未迁移的模块路由暂沿用旧工厂挂载，后续分批迁为静态 APIRouter + Depends()。
    for builder in (
        build_auto_gateway_router,
        build_chat_router,
        build_prompts_router,
    ):
        app.include_router(builder(ctx, app))

    return app
