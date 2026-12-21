"""Supervisor 本地 HTTP / WebSocket API。

安全约定：
- ``/api/health`` 不校验令牌，仅用于存活探测；
- 其他 HTTP 接口必须携带 ``X-Astra-Token``；
- WebSocket 通过 ``?token=`` 校验。
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import os
import secrets
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import (
    Body,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)

from astra_trade import __version__
from astra_trade.apps.supervisor.client import InternalApiClient
from astra_trade.apps.supervisor.events import EventHub
from astra_trade.apps.supervisor.manager import ProcessManager
from astra_trade.apps.supervisor.market_relay import MarketRelay
from astra_trade.libs.common.config import get_settings
from astra_trade.libs.common.contracts import (
    ProcessActionResponse,
    SupervisorStatusDTO,
)
from astra_trade.libs.common.ids import new_request_id
from astra_trade.libs.common.ipc.health import TOKEN_HEADER
from astra_trade.libs.common.memory import own_rss, process_rss
from astra_trade.libs.common.security.secrets import SecretBox
from astra_trade.libs.common.services import ServiceCatalog
from astra_trade.libs.common.symbols import DEFAULT_EXCHANGE_SYMBOLS
from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.domain.agent import AgentRuntimeConfig, AgentTradeMode
from astra_trade.libs.llm.errors import LlmError
from astra_trade.libs.llm.factory import UnsupportedProviderError, create_llm_client
from astra_trade.libs.llm.models import AIModelConfig, AIProviderConfig
from astra_trade.libs.llm.tasks import get_ai_tasks
from astra_trade.libs.prompts import PromptComposer, PromptRegistry, PromptValidationError
from astra_trade.libs.storage.db import get_sessionmaker
from astra_trade.libs.storage.repositories.agent import AgentRepository
from astra_trade.libs.storage.repositories.ai import (
    AgentConfigRepository,
    AIModelRepository,
    AIProviderRepository,
    AITaskBindingRepository,
)
from astra_trade.libs.storage.repositories.exchange import ExchangeRepository
from astra_trade.libs.storage.repositories.market import MarketKlineRepository
from astra_trade.libs.storage.repositories.prompt import PromptRepository
from astra_trade.libs.storage.repositories.sentiment_source import SentimentSourceRepository
from astra_trade.libs.storage.repositories.system import SystemConfigRepository

# 行情请求需要 Worker 实时拉取交易所 K 线，limit 较大时耗时远超默认 3 秒，
# 因此单独放宽 Supervisor -> Worker 的超时时间。
_MARKET_TIMEOUT_SECONDS = 15.0

# 策略创建与编辑会读取交易所合约规则；启动/平仓还会串行执行风控、下单与止损，
# 不能沿用普通内部请求的 3 秒默认超时。
_STRATEGY_WRITE_TIMEOUT_SECONDS = 15.0
_STRATEGY_ACTION_TIMEOUT_SECONDS = 60.0

# 连通测试的 max_tokens：推理模型会先把预算花在 reasoning_content 上，
# 取值太小时正文必然为空（finish_reason=length），会被误判成不可用。
PROBE_MAX_TOKENS = 512

# 系统清理支持的动作：内存残留 / K 线历史。
_CLEANUP_SCOPES = ("memory", "market_history")

# 裁剪 K 线历史时，保留天数必须落在合理区间，避免手误把当天数据删光。
_KEEP_DAYS_MIN = 1
_KEEP_DAYS_MAX = 3650

# 上次清理时间存 sys_config，重启后设置页仍能显示。
_LAST_CLEANUP_KEY = "system.last_cleanup_ms"


def _system_config_repository() -> SystemConfigRepository:
    """延迟创建系统配置仓储，避免测试启动即连接数据库。"""
    from astra_trade.libs.storage.db import get_sessionmaker

    return SystemConfigRepository(get_sessionmaker())


def _agent_repository() -> AgentRepository:
    """延迟创建 Agent 审计仓储。"""
    from astra_trade.libs.storage.db import get_sessionmaker

    return AgentRepository(get_sessionmaker())


def _ai_provider_repository() -> AIProviderRepository:
    """延迟创建模型供应商仓储。"""
    from astra_trade.libs.storage.db import get_sessionmaker

    return AIProviderRepository(get_sessionmaker())


def _ai_model_repository() -> AIModelRepository:
    """延迟创建模型仓储。"""
    from astra_trade.libs.storage.db import get_sessionmaker

    return AIModelRepository(get_sessionmaker())


async def _probe_model(provider: AIProviderConfig, model: AIModelConfig) -> dict[str, Any]:
    """对「供应商 + 模型」发一次最小请求，返回单模型连通结果。

    单模型测试与整供应商测试共用本函数，避免两处口径再度走偏。

    Args:
        provider: 已解密 API Key 的供应商配置。
        model: 待测试模型。

    Returns:
        含 ``model_id`` / ``model_name`` / ``ok`` 的结果；成功时额外带
        ``latency_ms`` 与提示文案，失败时带可读原因。
    """
    item: dict[str, Any] = {
        "model_id": model.model_id,
        "model_name": model.model_name,
    }
    try:
        client = create_llm_client(provider, model)
    except UnsupportedProviderError as exc:
        return {**item, "ok": False, "message": str(exc)}
    started = time.perf_counter()
    try:
        await client.complete(
            [{"role": "user", "content": "ping"}],
            max_tokens=PROBE_MAX_TOKENS,
            response_format=False,
            allow_empty=True,
        )
    except LlmError as exc:
        return {**item, "ok": False, "message": str(exc)}
    latency_ms = int((time.perf_counter() - started) * 1000)
    return {
        **item,
        "ok": True,
        "latency_ms": latency_ms,
        "message": f"连通正常（{latency_ms} ms）",
    }


def _ai_task_repository() -> AITaskBindingRepository:
    """延迟创建任务绑定仓储。"""
    from astra_trade.libs.storage.db import get_sessionmaker

    return AITaskBindingRepository(get_sessionmaker())


def _agent_config_repository() -> AgentConfigRepository:
    """延迟创建 Agent 配置仓储。"""
    from astra_trade.libs.storage.db import get_sessionmaker

    return AgentConfigRepository(get_sessionmaker())


def _market_repository() -> MarketKlineRepository:
    """延迟创建 K 线仓储（与 Worker 共用同一 SQLite 文件）。"""
    from astra_trade.libs.storage.db import get_sessionmaker

    return MarketKlineRepository(get_sessionmaker())


def _file_size(path: Any) -> int:
    """读取文件字节数；文件不存在或无权限时返回 0。"""
    try:
        return path.stat().st_size if path.exists() else 0
    except OSError:
        return 0


def _released_bytes(before: dict[str, int | None], after: dict[str, int | None]) -> int:
    """汇总前后两次内存快照中减少的字节数。

    只累加正向差值：清理后内存反而上涨（如日志缓冲重建）不计入释放量，
    避免界面出现负数这种没意义的指标。

    Args:
        before: 清理前的进程名到字节数映射。
        after: 清理后的同口径映射。

    Returns:
        释放的总字节数。
    """
    released = 0
    for name, previous in before.items():
        current = after.get(name)
        if previous is None or current is None:
            continue
        released += max(previous - current, 0)
    return released


async def _read_last_cleanup_ms() -> int | None:
    """读取上次内存清理时间（UTC 毫秒）。

    Returns:
        从未清理过或读取失败时返回 ``None``，由界面显示为「尚未执行」。
    """
    with contextlib.suppress(Exception):
        raw = await _system_config_repository().get(_LAST_CLEANUP_KEY)
        if raw is not None:
            return int(raw)
    return None


async def _save_last_cleanup_ms(now_ms: int) -> None:
    """把清理时间写入 ``sys_config``。

    写库失败（如数据库只读）不应让清理整体失败，因此这里吞掉异常，
    界面退回显示本次时间。

    Args:
        now_ms: 本次清理的 UTC 毫秒时间戳。
    """
    with contextlib.suppress(Exception):
        await _system_config_repository().set(
            _LAST_CLEANUP_KEY,
            str(now_ms),
            description="上次内存清理时间（UTC 毫秒）",
        )


def _exchange_repository() -> ExchangeRepository:
    """延迟创建交易所与账户仓储。"""
    from astra_trade.libs.storage.db import get_sessionmaker

    return ExchangeRepository(get_sessionmaker())


async def _account_key(account_id: int | None) -> str | None:
    """把账户主键解析为 Worker 运行时键；未指定账户时返回 ``None``。

    桌面端只持有 ``account_id``，而 Worker 运行时按
    ``exchange_no:account_code`` 索引账户，这里统一做一次映射。

    Raises:
        HTTPException: 账户不存在。
    """
    if not account_id:
        return None
    item = await _exchange_repository().get_account(int(account_id), include_secret=False)
    if item is None:
        raise HTTPException(status_code=404, detail=f"账户不存在: {account_id}")
    return item.key


def _worker_params(account: str | None, **extra: Any) -> dict[str, Any]:
    """构造转发给 Worker 的查询参数；未指定账户时不附带 ``account``。"""
    params = dict(extra)
    if account:
        params["account"] = account
    return params


def _provider_payload(provider: Any) -> dict[str, Any]:
    """序列化模型供应商，不输出 API Key。"""
    return {
        "provider_id": provider.provider_id,
        "name": provider.name,
        "provider_type": provider.provider_type,
        "base_url": provider.base_url,
        "timeout_seconds": provider.timeout_seconds,
        "enabled": provider.enabled,
        "has_api_key": bool(provider.api_key_hint),
        "api_key_hint": provider.api_key_hint,
        "extra": provider.extra,
    }


def _model_payload(item: Any, *, provider_name: str = "") -> dict[str, Any]:
    """序列化模型。"""
    return {
        "model_id": item.model_id,
        "provider_id": item.provider_id,
        "provider_name": provider_name,
        "model_name": item.model_name,
        "display_name": item.display_name,
        "label": item.label,
        "max_tokens": item.max_tokens,
        # 用浮点数：Decimal 直转字符串会输出 0.200000000000000000 这一串小数。
        "temperature": float(item.temperature),
        "enabled": item.enabled,
        "is_default": item.is_default,
        "extra": item.extra,
    }


def _exchange_payload(item: Any) -> dict[str, Any]:
    """序列化交易所对接，不输出明文凭证。"""
    return {
        "exchange_id": item.id,
        "exchange_code": item.exchange_code,
        "exchange_no": item.exchange_no,
        "exchange_name": item.exchange_name,
        "rest_host": item.rest_host,
        "ws_public_url": item.ws_public_url,
        "ws_private_url": item.ws_private_url,
        "request_timeout_seconds": item.request_timeout_seconds,
        "rate_limit_enabled": item.rate_limit_enabled,
        "read_rate_limit": item.read_rate_limit,
        "trade_rate_limit": item.trade_rate_limit,
        "public_rate_limit": item.public_rate_limit,
        "rate_limit_period_seconds": item.rate_limit_period_seconds,
        "max_retries": item.max_retries,
        "retry_backoff_seconds": item.retry_backoff_seconds,
        "enabled": item.enabled,
        "is_default": item.is_default,
        "demo": item.demo,
        "symbols": list(getattr(item, "symbols", DEFAULT_EXCHANGE_SYMBOLS)),
        "has_credentials": bool(item.api_key_hint),
        "api_key_hint": item.api_key_hint,
        "extra": item.extra,
    }


def _account_payload(item: Any) -> dict[str, Any]:
    """序列化交易所账户，并附带所属交易所摘要。"""
    return {
        "account_id": item.id,
        "exchange_id": item.exchange_id,
        "account_code": item.account_code,
        "account_name": item.account_name,
        "account_type": item.account_type,
        "margin_mode": item.margin_mode,
        "position_mode": item.position_mode,
        "demo": item.demo,
        "demo_balance": str(item.demo_balance),
        "enabled": item.enabled,
        "trading_enabled": item.trading_enabled,
        "is_default": item.is_default,
        "extra": item.extra,
        "exchange_code": item.exchange.exchange_code,
        "exchange_no": item.exchange.exchange_no,
        "exchange_name": item.exchange.exchange_name,
        "exchange_enabled": item.exchange.enabled,
        "exchange_is_default": item.exchange.is_default,
        "symbols": list(getattr(item.exchange, "symbols", DEFAULT_EXCHANGE_SYMBOLS)),
        "has_credentials": bool(item.exchange.api_key_hint),
        "api_key_hint": item.exchange.api_key_hint,
    }


def _token_dependency(expected: str) -> Any:
    """创建校验内部令牌的 FastAPI 依赖。

    Args:
        expected: 期望的内部访问令牌。

    Returns:
        可交给 ``Depends`` 使用的异步校验函数。
    """

    async def require_token(
        x_astra_token: str | None = Header(default=None, alias=TOKEN_HEADER),
    ) -> None:
        """校验请求头中的内部访问令牌。

        Args:
            x_astra_token: 请求头中的令牌。

        Raises:
            HTTPException: 令牌缺失或不匹配。
        """
        if not x_astra_token or not secrets.compare_digest(x_astra_token, expected):
            raise HTTPException(status_code=401, detail="无效的内部访问令牌")

    return require_token


def create_app(
    manager: ProcessManager,
    token: str,
    start_processes: bool = True,
    *,
    worker_client: InternalApiClient | None = None,
    agent_client: InternalApiClient | None = None,
    intel_client: InternalApiClient | None = None,
) -> FastAPI:
    """创建 Supervisor FastAPI 应用。

    Args:
        manager: 进程管理器。
        token: 内部访问令牌。
        start_processes: 应用启动时是否自动拉起子进程（测试时可关闭）。
        worker_client: Worker 内部 API 客户端；省略时按配置端口创建。
        agent_client: Agent 内部 API 客户端；省略时按配置端口创建。
        intel_client: Intel 内部 API 客户端；省略时按配置端口创建。

    Returns:
        配置好 HTTP 与 WebSocket 路由的 FastAPI 应用。
    """
    settings = get_settings()
    catalog = ServiceCatalog(settings)
    worker = worker_client or InternalApiClient(catalog.url_for("worker"), token)
    agent = agent_client or InternalApiClient(catalog.url_for("agent"), token)
    intel = intel_client or InternalApiClient(catalog.url_for("intel"), token)
    hub = EventHub()
    market_relay = MarketRelay(catalog.ws_url_for("worker", "/ws/market"), token)
    manager.set_listener(hub.publish)
    expected_token = token
    require_token = _token_dependency(token)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        """管理应用启动与关闭时的子进程生命周期。

        Args:
            _: FastAPI 应用实例，未使用。

        Yields:
            应用运行期间的控制权。
        """
        # 应用启动：拉起所有受管进程。
        if start_processes:
            await manager.start_all()
            market_relay.start()
        try:
            yield
        finally:
            # 应用关闭：停止所有子进程，避免残留。
            await market_relay.stop()
            await manager.stop_all()
            for client in {id(worker): worker, id(agent): agent, id(intel): intel}.values():
                close = getattr(client, "aclose", None)
                if close is not None:
                    await close()

    app = FastAPI(
        title="AstraTrade Supervisor",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def attach_request_id(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """为每个 HTTP 请求补充唯一 ID，并在响应头回传。"""
        request_id = request.headers.get("X-Request-ID") or new_request_id()
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        """存活探测接口，不需要令牌。"""
        return {
            "status": "ok",
            "role": "supervisor",
            "version": __version__,
        }

    @app.get("/api/status", dependencies=[Depends(require_token)])
    async def status() -> SupervisorStatusDTO:
        """获取 Supervisor 与所有子进程状态。"""
        return manager.snapshot()

    @app.post(
        "/api/processes/{name}/start",
        dependencies=[Depends(require_token)],
    )
    async def start_process(name: str) -> ProcessActionResponse:
        """启动指定子进程。

        Args:
            name: 进程名称。

        Returns:
            启动后的进程状态与提示信息。
        """
        try:
            await manager.start(name)
            process = manager.get_status(name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return ProcessActionResponse(process=process, message=f"进程 {name} 已启动")

    @app.post(
        "/api/processes/{name}/stop",
        dependencies=[Depends(require_token)],
    )
    async def stop_process(name: str) -> ProcessActionResponse:
        """停止指定子进程。

        Args:
            name: 进程名称。

        Returns:
            停止后的进程状态与提示信息。
        """
        try:
            await manager.stop(name)
            process = manager.get_status(name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return ProcessActionResponse(process=process, message=f"进程 {name} 已停止")

    @app.post(
        "/api/processes/{name}/restart",
        dependencies=[Depends(require_token)],
    )
    async def restart_process(name: str) -> ProcessActionResponse:
        """重启指定子进程。

        Args:
            name: 进程名称。

        Returns:
            重启后的进程状态与提示信息。
        """
        try:
            await manager.restart(name)
            process = manager.get_status(name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return ProcessActionResponse(process=process, message=f"进程 {name} 已重启")

    @app.get(
        "/api/processes/{name}/logs",
        dependencies=[Depends(require_token)],
    )
    async def process_logs(
        name: str,
        lines: int = Query(default=200, ge=1, le=5000),
    ) -> dict[str, str]:
        """读取指定子进程日志尾部。

        Args:
            name: 进程名称。
            lines: 读取行数，范围 1..5000。

        Returns:
            包含进程名称与日志内容的字典。
        """
        try:
            content = manager.tail_log(name, lines=lines)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"name": name, "content": content}

    # ------------------------------------------------------------------
    # 业务数据代理：UI 只连接 Supervisor，不直连 Worker/数据库。
    # ------------------------------------------------------------------

    async def _forward(
        client: InternalApiClient,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """把请求转发到子进程内部 API，并统一错误响应。"""
        try:
            return await client.request(
                method,
                path,
                json=json,
                params=params,
                timeout=timeout,
            )
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:500]
            status_code = 503 if exc.response.status_code >= 500 else exc.response.status_code
            raise HTTPException(status_code=status_code, detail=detail) from exc
        except httpx.TimeoutException as exc:
            # 超时异常的 str() 通常为空，这里补上类型名便于排查。
            effective_timeout = (
                timeout if timeout is not None else getattr(client, "_timeout", None)
            )
            timeout_text = effective_timeout if effective_timeout is not None else "默认"
            raise HTTPException(
                status_code=504,
                detail=(f"后台服务响应超时（{timeout_text} 秒）: {type(exc).__name__}"),
            ) from exc
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=503,
                detail=f"后台服务暂不可用: {str(exc) or type(exc).__name__}",
            ) from exc

    async def _reload_agent() -> None:
        """配置变更后尽力通知 Agent 重新加载。"""
        with contextlib.suppress(Exception):
            await _forward(agent, "POST", "/api/reload")

    async def _reload_worker() -> None:
        """配置变更后尽力通知 Worker 重新加载账户。"""
        with contextlib.suppress(Exception):
            await _forward(worker, "POST", "/api/reload")

    def _memory_snapshot() -> dict[str, int | None]:
        """采集 Supervisor 与各子进程的常驻内存（字节）。

        子进程未运行时 ``pid`` 为空，对应值直接给 ``None``，
        由界面显示为 ``--``，不参与释放量统计。
        """
        snapshot: dict[str, int | None] = {"supervisor": own_rss()}
        for process in manager.snapshot().processes:
            snapshot[process.name] = process_rss(process.pid)
        return snapshot

    async def _prune_market_history(keep_days: int) -> dict[str, Any]:
        """删除超过保留期的已收盘 K 线，并归还 SQLite 页缓存。

        Args:
            keep_days: 保留最近多少天的 K 线。

        Returns:
            含删除行数、保留截止时间与清理后库大小的结果。
        """
        from astra_trade.libs.storage.db import shrink_memory

        cutoff_ms = utc_now_ms() - keep_days * 86_400_000
        deleted = await _market_repository().prune_closed(cutoff_ms)
        # 删完立刻截断 WAL，否则磁盘空间要等下次检查点才回落。
        await shrink_memory()
        database = settings.database_path
        return {
            "deleted_rows": deleted,
            "cutoff_ms": cutoff_ms,
            "keep_days": keep_days,
            "database_size": _file_size(database),
            "database_wal_size": _file_size(database.parent / f"{database.name}-wal"),
        }

    @app.get("/api/dashboard", dependencies=[Depends(require_token)])
    async def dashboard(
        account_id: int | None = None,
        start_ms: int | None = Query(default=None, ge=0),
    ) -> dict[str, Any]:
        """仪表盘聚合：账户、持仓、策略、事件、风控与 Agent 状态。

        并行请求 Worker/Agent，避免单个子服务超时拖慢整个 UI；
        指定 ``account_id`` 时按该账户聚合，未指定时使用 Worker 主账户。
        """
        params = _worker_params(await _account_key(account_id)) or None
        targets = (
            ("account", worker, "/api/account"),
            ("pnl", worker, "/api/account/pnl"),
            ("positions", worker, "/api/positions"),
            ("strategies", worker, "/api/strategies"),
            ("events", worker, "/api/events"),
            ("risk", worker, "/api/risk/config"),
            ("worker", worker, "/api/status"),
            ("agent", agent, "/api/status"),
        )

        async def fetch(key: str, client: InternalApiClient, path: str) -> tuple[str, Any]:
            request_params = params
            if key == "pnl":
                # 累计盈亏取全历史成交，与区间无关；缺 start_ms 时用 0 兜底，
                # 再把区间盈亏置空，避免把「全历史区间」当成用户选的区间。
                request_params = {**(params or {}), "start_ms": start_ms or 0}
            elif key == "events":
                request_params = {**(params or {}), "limit": 100}
            try:
                forwarded = await _forward(client, "GET", path, params=request_params)
            except HTTPException as exc:
                return key, {"error": exc.detail}
            if key == "pnl" and start_ms is None and isinstance(forwarded, dict):
                # 未指定区间时累计盈亏照常返回，区间盈亏留空由前端显示占位符。
                return key, {**forwarded, "range_pnl": None}
            return key, forwarded

        payload = dict(await asyncio.gather(*(fetch(*item) for item in targets)))
        payload["supervisor"] = manager.snapshot().model_dump()
        return payload

    @app.get("/api/account", dependencies=[Depends(require_token)])
    async def account(account_id: int | None = None) -> Any:
        """账户余额。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(worker, "GET", "/api/account", params=params)

    @app.get("/api/accounts", dependencies=[Depends(require_token)])
    async def accounts() -> Any:
        """已加载的交易所账户。"""
        return await _forward(worker, "GET", "/api/accounts")

    @app.get("/api/positions", dependencies=[Depends(require_token)])
    async def positions(account_id: int | None = None) -> Any:
        """当前持仓。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(worker, "GET", "/api/positions", params=params)

    @app.get("/api/orders", dependencies=[Depends(require_token)])
    async def orders(
        limit: int = Query(default=100, ge=1, le=1000),
        account_id: int | None = None,
    ) -> Any:
        """订单列表。"""
        params = _worker_params(await _account_key(account_id), limit=limit)
        return await _forward(worker, "GET", "/api/orders", params=params)

    @app.get("/api/analysis/pnl", dependencies=[Depends(require_token)])
    async def pnl_analysis(
        days: int = Query(default=30, ge=1, le=365),
        account_id: int | None = None,
    ) -> Any:
        """盈亏分析（按账户）。"""
        params = _worker_params(await _account_key(account_id), days=days)
        return await _forward(worker, "GET", "/api/analysis/pnl", params=params)

    @app.get("/api/events", dependencies=[Depends(require_token)])
    async def trade_events(
        limit: int = Query(default=100, ge=1, le=1000),
        account_id: int | None = None,
    ) -> Any:
        """策略执行与关键交易事件。"""
        params = _worker_params(await _account_key(account_id), limit=limit)
        return await _forward(worker, "GET", "/api/events", params=params)

    @app.post("/api/orders/{local_order_id}/cancel", dependencies=[Depends(require_token)])
    async def cancel_order(local_order_id: str, account_id: int | None = None) -> Any:
        """撤销订单。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(
            worker,
            "POST",
            f"/api/orders/{local_order_id}/cancel",
            params=params,
        )

    @app.post("/api/positions/close", dependencies=[Depends(require_token)])
    async def close_position(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """手动平仓。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(worker, "POST", "/api/positions/close", json=body, params=params)

    @app.get("/api/strategies", dependencies=[Depends(require_token)])
    async def strategies(account_id: int | None = None) -> Any:
        """策略列表。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(worker, "GET", "/api/strategies", params=params)

    @app.get("/api/strategies/{strategy_id}", dependencies=[Depends(require_token)])
    async def strategy_detail(strategy_id: str, account_id: int | None = None) -> Any:
        """策略详情。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(worker, "GET", f"/api/strategies/{strategy_id}", params=params)

    @app.put("/api/strategies/{strategy_id}", dependencies=[Depends(require_token)])
    async def edit_strategy(
        strategy_id: str,
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """编辑未启动策略；策略归属于所选账户。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(
            worker,
            "PUT",
            f"/api/strategies/{strategy_id}",
            json=body,
            params=params,
            timeout=_STRATEGY_WRITE_TIMEOUT_SECONDS,
        )

    @app.post("/api/strategies", dependencies=[Depends(require_token)])
    async def create_strategy(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """创建策略；策略归属于所选账户。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(
            worker,
            "POST",
            "/api/strategies",
            json=body,
            params=params,
            timeout=_STRATEGY_WRITE_TIMEOUT_SECONDS,
        )

    @app.post(
        "/api/strategies/{strategy_id}/{action}",
        dependencies=[Depends(require_token)],
    )
    async def strategy_action(
        strategy_id: str,
        action: str,
        account_id: int | None = None,
    ) -> Any:
        """策略启动/暂停/恢复/停止/平仓。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(
            worker,
            "POST",
            f"/api/strategies/{strategy_id}/{action}",
            params=params,
            timeout=_STRATEGY_ACTION_TIMEOUT_SECONDS,
        )

    @app.get("/api/risk/config", dependencies=[Depends(require_token)])
    async def risk_config(account_id: int | None = None) -> Any:
        """风控配置（按账户）。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(worker, "GET", "/api/risk/config", params=params)

    @app.put("/api/risk/config", dependencies=[Depends(require_token)])
    async def update_risk_config(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """更新风控配置（按账户）。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(worker, "PUT", "/api/risk/config", json=body, params=params)

    @app.put("/api/risk/overrides/{symbol}", dependencies=[Depends(require_token)])
    async def save_risk_override(
        symbol: str,
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """保存某个币种的风控覆盖（按账户）。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(
            worker,
            "PUT",
            f"/api/risk/overrides/{symbol}",
            json=body,
            params=params,
        )

    @app.delete("/api/risk/overrides/{symbol}", dependencies=[Depends(require_token)])
    async def delete_risk_override(
        symbol: str,
        account_id: int | None = None,
    ) -> Any:
        """删除某个币种的风控覆盖（按账户）。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(
            worker,
            "DELETE",
            f"/api/risk/overrides/{symbol}",
            params=params,
        )

    @app.post("/api/risk/kill-switch", dependencies=[Depends(require_token)])
    async def kill_switch(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """停止新开仓（按账户）。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(worker, "POST", "/api/risk/kill-switch", json=body, params=params)

    @app.get("/api/risk/records", dependencies=[Depends(require_token)])
    async def risk_records(
        strategy_id: str | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
        account_id: int | None = None,
    ) -> Any:
        """风控记录（按账户）。"""
        extra: dict[str, Any] = {}
        if strategy_id:
            extra["strategy_id"] = strategy_id
        params = _worker_params(await _account_key(account_id), limit=limit, **extra)
        return await _forward(worker, "GET", "/api/risk/records", params=params)

    @app.get("/api/market/tickers", dependencies=[Depends(require_token)])
    async def market_tickers(
        symbols: str = Query(default=""),
        account_id: int | None = None,
    ) -> Any:
        """批量行情快照。

        Args:
            symbols: 逗号分隔的合约代码。
            account_id: 账户主键；为空时使用 Worker 主账户行情。
        """
        params = _worker_params(await _account_key(account_id), symbols=symbols)
        return await _forward(
            worker,
            "GET",
            "/api/market/tickers",
            params=params,
            timeout=_MARKET_TIMEOUT_SECONDS,
        )

    @app.get("/api/market/derivatives", dependencies=[Depends(require_token)])
    async def market_derivatives(
        symbol: str = Query(default="BTC-USDT"),
        metric: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=2000),
    ) -> dict[str, Any]:
        """转发查询 Worker 采集的 HTX 衍生品情绪指标与历史曲线。"""
        params: dict[str, Any] = {"symbol": symbol, "limit": limit}
        if metric:
            params["metric"] = metric
        res = await _forward(worker, "GET", "/api/market/derivatives", params=params)
        return dict(res) if isinstance(res, dict) else {}

    @app.get("/api/market/{symbol}/contract", dependencies=[Depends(require_token)])
    async def market_contract(symbol: str, account_id: int | None = None) -> Any:
        """交易所合约规格（按账户）。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(
            worker,
            "GET",
            f"/api/market/{symbol}/contract",
            params=params,
            timeout=_MARKET_TIMEOUT_SECONDS,
        )

    @app.get("/api/market/{symbol}", dependencies=[Depends(require_token)])
    async def market(
        symbol: str,
        timeframe: str = Query(default="1h"),
        limit: int = Query(default=200, ge=1, le=1000),
        account_id: int | None = None,
    ) -> Any:
        """行情与 K 线（按账户）。"""
        params = _worker_params(await _account_key(account_id), timeframe=timeframe, limit=limit)
        return await _forward(
            worker,
            "GET",
            f"/api/market/{symbol}",
            params=params,
            timeout=_MARKET_TIMEOUT_SECONDS,
        )

    @app.get("/api/agent/status", dependencies=[Depends(require_token)])
    async def agent_status() -> Any:
        """Agent 状态。"""
        return await _forward(agent, "GET", "/api/status")

    @app.get("/api/agent/decisions", dependencies=[Depends(require_token)])
    async def agent_decisions(
        limit: int = Query(default=100, ge=1, le=500),
        before_ms: int | None = Query(default=None),
        before_id: int | None = Query(default=None),
        since_ms: int | None = Query(default=None),
        symbol: str | None = Query(default=None),
        action: str | None = Query(default=None),
    ) -> Any:
        """AI 决策记录（支持游标分页与筛选）。"""
        params: dict[str, Any] = {"limit": limit}
        if before_ms is not None:
            params["before_ms"] = before_ms
        if before_id is not None:
            params["before_id"] = before_id
        if since_ms is not None:
            params["since_ms"] = since_ms
        if symbol:
            params["symbol"] = symbol
        if action:
            params["action"] = action
        return await _forward(agent, "GET", "/api/decisions", params=params)

    @app.get("/api/agent/executions", dependencies=[Depends(require_token)])
    async def agent_executions(
        limit: int = Query(default=100, ge=1, le=1000),
        status: str | None = Query(default=None),
    ) -> Any:
        """Agent 运行记录（用于呈现失败轮次）。"""
        params: dict[str, Any] = {"limit": limit}
        if status:
            params["status"] = status
        return await _forward(agent, "GET", "/api/executions", params=params)

    @app.get("/api/agent/tool-calls", dependencies=[Depends(require_token)])
    async def agent_tool_calls(
        limit: int = Query(default=200, ge=1, le=1000),
        execution_ids: str | None = Query(default=None),
    ) -> Any:
        """工具调用记录（支持按运行 ID 批量筛选）。"""
        params: dict[str, Any] = {"limit": limit}
        if execution_ids is not None:
            params["execution_ids"] = execution_ids
        return await _forward(agent, "GET", "/api/tool-calls", params=params)

    @app.get("/api/agent/signals", dependencies=[Depends(require_token)])
    async def agent_signals(
        symbol: str | None = Query(default=None),
        status: str | None = Query(default=None),
        setup_type: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> Any:
        """波段/多周期候选与被拦截信号流水。"""
        params: dict[str, Any] = {"limit": limit}
        if symbol:
            params["symbol"] = symbol
        if status:
            params["status"] = status
        if setup_type:
            params["setup_type"] = setup_type
        return await _forward(agent, "GET", "/api/signals", params=params)

    @app.get("/api/agent/signals/performance", dependencies=[Depends(require_token)])
    async def agent_signals_performance(horizon: str = Query(default="24h")) -> Any:
        """按形态聚合信号事后期望 R、胜率与 LLM 否决归因。"""
        return await _forward(agent, "GET", "/api/signals/performance", params={"horizon": horizon})

    @app.post("/api/agent/signals/scan", dependencies=[Depends(require_token)])
    async def agent_signals_scan(body: dict[str, Any] = Body(default_factory=dict)) -> Any:
        """手动触发一次全币种（或指定币种）确定性机会扫描。"""
        return await _forward(agent, "POST", "/api/signals/scan", json=body, timeout=120.0)

    @app.get("/api/agent/signals/{signal_id}", dependencies=[Depends(require_token)])
    async def agent_signal_detail(signal_id: str) -> Any:
        """单条信号详情（含 12 项闸门明细与多窗口结果）。"""
        return await _forward(agent, "GET", f"/api/signals/{signal_id}")

    @app.get("/api/agent/setup-config", dependencies=[Depends(require_token)])
    async def get_setup_config() -> Any:
        """读取机会引擎模式、扫盘周期预设与闸门配置。"""
        return await _forward(agent, "GET", "/api/setup-config")

    @app.put("/api/agent/setup-config", dependencies=[Depends(require_token)])
    async def update_setup_config(body: dict[str, Any] = Body(...)) -> Any:
        """更新机会引擎模式、扫盘周期预设与闸门配置。"""
        return await _forward(agent, "PUT", "/api/setup-config", json=body)

    @app.post("/api/agent/run", dependencies=[Depends(require_token)])
    async def agent_run() -> Any:
        """手动触发一次 Agent 分析。

        一轮分析可能包含多个币种子运行，模型推理与工具调用远超普通接口耗时，
        转发超时放宽到 300 秒，避免 Supervisor 先返回 504。
        """
        return await _forward(agent, "POST", "/api/run", timeout=300.0)

    @app.get("/api/exchange/status", dependencies=[Depends(require_token)])
    async def exchange_status() -> dict[str, Any]:
        """交易所连接配置摘要，不返回任何密钥。"""
        try:
            default = await _exchange_repository().get_default_account(include_secret=False)
        except Exception:
            default = None
        if default is not None:
            return {
                "exchange_id": default.exchange_id,
                "account_id": default.account_id,
                "exchange_code": default.exchange.exchange_code,
                "exchange_no": default.exchange.exchange_no,
                "account_code": default.account_code,
                "account_type": default.account_type,
                "rest_host": default.exchange.rest_host or settings.htx_rest_host,
                "margin_mode": default.margin_mode,
                "position_mode": default.position_mode,
                "trading_enabled": default.trading_enabled,
                "demo": default.demo,
                "demo_balance": str(default.demo_balance),
                # 模拟交易所不需要 API 凭证，配置完整即视为可用。
                "configured": bool(default.exchange.api_key_hint) or default.demo,
            }
        return {
            "exchange_id": 0,
            "account_id": 0,
            "exchange_code": "htx",
            "exchange_no": "",
            "account_code": "",
            "account_type": "futures",
            "rest_host": settings.htx_rest_host,
            "margin_mode": settings.htx_margin_mode,
            "position_mode": settings.htx_position_mode,
            "trading_enabled": False,
            "demo": settings.htx_demo,
            "demo_balance": "0",
            "configured": False,
        }

    @app.post("/api/exchange/test", dependencies=[Depends(require_token)])
    async def exchange_test(account_id: int | None = None) -> Any:
        """测试指定账户的交易所连接；未指定时使用主账户。"""
        params = _worker_params(await _account_key(account_id)) or None
        return await _forward(worker, "POST", "/api/exchange/test", params=params)

    @app.get("/api/system/info", dependencies=[Depends(require_token)])
    async def system_info() -> dict[str, Any]:
        """系统与数据库信息。"""
        database = settings.database_path
        return {
            "version": __version__,
            "environment": settings.environment,
            "data_dir": str(settings.data_dir),
            "logs_dir": str(settings.logs_dir),
            "database_path": str(database),
            "database_exists": database.exists(),
            "database_size": _file_size(database),
            # WAL 不截断时会持续占用磁盘，单独暴露便于排查。
            "database_wal_size": _file_size(database.parent / f"{database.name}-wal"),
            "pid": os.getpid(),
            # 各进程常驻内存，供设置页展示与清理前后对比。
            "memory": _memory_snapshot(),
            # 上次内存清理时间（UTC 毫秒）持久化在 sys_config，重启后仍可回显。
            "last_cleanup_ms": await _read_last_cleanup_ms(),
            "processes": [item.model_dump() for item in manager.snapshot().processes],
        }

    @app.post("/api/system/cleanup", dependencies=[Depends(require_token)])
    async def system_cleanup(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        """释放内存残留或裁剪 K 线历史。

        ``scope=memory`` 只清订阅退订后残留的行情快照与缓存，不动当前
        订阅品种，避免界面闪烁；``scope=market_history`` 按保留天数删除
        已收盘 K 线并截断 WAL，属于不可逆操作，由界面二次确认。

        Args:
            body: ``{"scope", "deep", "keep_days"}``。

        Returns:
            含释放字节数、清理前后进程内存快照、本次清理时间与细则的结果。
        """
        scope = str(body.get("scope") or "memory")
        if scope not in _CLEANUP_SCOPES:
            raise HTTPException(
                status_code=400,
                detail=f"不支持的清理类型: {scope}（可选 {'/'.join(_CLEANUP_SCOPES)}）",
            )

        if scope == "market_history":
            # 0 是合法输入（用于验证拦截），不能用 ``or`` 兼底成默认值。
            raw_days = body.get("keep_days")
            try:
                keep_days = int(90 if raw_days is None else raw_days)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="keep_days 必须是整数") from exc
            if not _KEEP_DAYS_MIN <= keep_days <= _KEEP_DAYS_MAX:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"keep_days 超出范围（{_KEEP_DAYS_MIN}..{_KEEP_DAYS_MAX}）: {keep_days}"
                    ),
                )
            details = await _prune_market_history(keep_days)
            return {
                "scope": scope,
                "released_bytes": 0,
                "before": {},
                "after": {},
                "details": details,
            }

        from astra_trade.libs.storage.db import shrink_memory

        deep = bool(body.get("deep", False))
        before = _memory_snapshot()
        cleanup_details: dict[str, Any] = {}
        # Worker 持有行情快照与 TTL 缓存，是内存残留的主要来源。
        # 子进程不可用时仍要继续清 Supervisor 自己，因此这里吞掉异常。
        try:
            cleanup_details["worker"] = await _forward(
                worker,
                "POST",
                "/api/system/cleanup",
                json={"deep": deep},
                timeout=20.0,
            )
        except HTTPException as exc:
            cleanup_details["worker"] = {"error": str(exc.detail)}

        for _ in range(2):
            gc.collect()
        await shrink_memory()
        after = _memory_snapshot()
        # 清理成功后落盘，重启后设置页仍能显示上次清理时间。
        cleaned_at_ms = utc_now_ms()
        await _save_last_cleanup_ms(cleaned_at_ms)
        return {
            "scope": scope,
            "released_bytes": _released_bytes(before, after),
            "before": before,
            "after": after,
            "last_cleanup_ms": cleaned_at_ms,
            "details": cleanup_details,
        }

    @app.get("/api/ai/providers", dependencies=[Depends(require_token)])
    async def list_ai_providers() -> list[dict[str, Any]]:
        """列出模型供应商（不返回明文 Key）。"""
        repository = _ai_provider_repository()
        return [_provider_payload(item) for item in await repository.list()]

    @app.post("/api/ai/providers", dependencies=[Depends(require_token)])
    async def save_ai_provider(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """创建或更新模型供应商。"""
        try:
            repository = _ai_provider_repository()
            provider = await repository.save(
                provider_id=body.get("provider_id"),
                name=str(body.get("name") or "Custom Provider"),
                provider_type=str(body.get("provider_type") or "openai_compatible"),
                base_url=str(body.get("base_url") or ""),
                api_key=body.get("api_key"),
                timeout_seconds=float(body.get("timeout_seconds") or 30.0),
                extra=body.get("extra") if isinstance(body.get("extra"), dict) else {},
                enabled=bool(body.get("enabled", True)),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await _reload_agent()
        return _provider_payload(provider)

    @app.put("/api/ai/providers/{provider_id}", dependencies=[Depends(require_token)])
    async def update_ai_provider(
        provider_id: str, body: dict[str, Any] = Body(...)
    ) -> dict[str, Any]:
        """更新指定模型供应商。"""
        body["provider_id"] = provider_id
        return await save_ai_provider(body)

    @app.delete(
        "/api/ai/providers/{provider_id}",
        dependencies=[Depends(require_token)],
    )
    async def delete_ai_provider(provider_id: str) -> dict[str, Any]:
        """删除指定供应商及其下属模型与任务绑定。"""
        try:
            await _ai_provider_repository().delete(provider_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await _reload_agent()
        return {"ok": True}

    @app.get("/api/ai/models", dependencies=[Depends(require_token)])
    async def list_ai_models(provider_id: str | None = None) -> list[dict[str, Any]]:
        """列出模型；可按供应商过滤。"""
        models = await _ai_model_repository().list(provider_id=provider_id)
        providers = {item.provider_id: item.name for item in await _ai_provider_repository().list()}
        return [
            _model_payload(item, provider_name=providers.get(item.provider_id, ""))
            for item in models
        ]

    @app.post("/api/ai/models", dependencies=[Depends(require_token)])
    async def save_ai_model(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """创建或更新模型。"""
        try:
            model = await _ai_model_repository().save(
                model_id=body.get("model_id"),
                provider_id=str(body.get("provider_id") or ""),
                model_name=str(body.get("model_name") or ""),
                display_name=str(body.get("display_name") or ""),
                max_tokens=int(body.get("max_tokens") or 2048),
                # temperature=0 是合法值，不能用 ``or`` 兼底成 0.2。
                temperature=(
                    0.2 if body.get("temperature") is None else float(body["temperature"])
                ),
                extra=body.get("extra") if isinstance(body.get("extra"), dict) else {},
                enabled=bool(body.get("enabled", True)),
                is_default=bool(body.get("is_default", False)),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await _reload_agent()
        return _model_payload(model)

    @app.put("/api/ai/models/{model_id}", dependencies=[Depends(require_token)])
    async def update_ai_model(model_id: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """更新指定模型。"""
        body["model_id"] = model_id
        return await save_ai_model(body)

    @app.post(
        "/api/ai/models/{model_id}/test",
        dependencies=[Depends(require_token)],
    )
    async def test_ai_model(model_id: str) -> dict[str, Any]:
        """用该模型发一次最小请求，验证「供应商 + 模型」组合是否可用。

        直接读本地存储并解密 Key，不依赖 Agent 运行时是否已重载；
        失败也不抛 500，而是返回 ``ok=false`` 与可读原因，便于界面直接提示。
        """
        model = await _ai_model_repository().get(model_id)
        if model is None:
            raise HTTPException(status_code=404, detail=f"模型不存在: {model_id}")
        provider = await _ai_provider_repository().get(model.provider_id, include_secret=True)
        if provider is None:
            raise HTTPException(status_code=404, detail=f"Provider 不存在: {model.provider_id}")
        return {"provider_name": provider.name, **await _probe_model(provider, model)}

    @app.post(
        "/api/ai/providers/{provider_id}/test",
        dependencies=[Depends(require_token)],
    )
    async def test_ai_provider(provider_id: str) -> dict[str, Any]:
        """逐个模型发一次最小请求，汇总整个供应商的连通情况。

        与单模型测试同口径（读库解密 Key、直连），只是把该供应商下的模型
        全部跑一遍；只查 Agent 配置状态会误报“连通正常”。
        """
        provider = await _ai_provider_repository().get(provider_id, include_secret=True)
        if provider is None:
            raise HTTPException(status_code=404, detail=f"Provider 不存在: {provider_id}")
        models = await _ai_model_repository().list(provider_id=provider_id)
        result: dict[str, Any] = {
            "provider_id": provider.provider_id,
            "provider_name": provider.name,
            "total": len(models),
            "passed": 0,
            "results": [],
        }
        if not models:
            return {
                **result,
                "ok": False,
                "message": "该供应商下还没有模型，请先新增模型",
            }
        details: list[dict[str, Any]] = []
        for model in models:
            details.append(await _probe_model(provider, model))
        passed = sum(1 for item in details if item["ok"])
        failed = [item for item in details if not item["ok"]]
        if failed:
            summary = "；".join(f"{item['model_name']}：{item['message']}" for item in failed[:2])
            message = f"{passed}/{len(details)} 个模型连通正常，失败：{summary}"
        else:
            message = f"{passed}/{len(details)} 个模型连通正常"
        return {
            **result,
            "passed": passed,
            "ok": not failed,
            "message": message,
            "results": details,
        }

    @app.post(
        "/api/ai/models/{model_id}/default",
        dependencies=[Depends(require_token)],
    )
    async def default_ai_model(model_id: str) -> dict[str, Any]:
        """设置默认模型。"""
        try:
            model = await _ai_model_repository().set_default(model_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await _reload_agent()
        return _model_payload(model)

    @app.delete(
        "/api/ai/models/{model_id}",
        dependencies=[Depends(require_token)],
    )
    async def delete_ai_model(model_id: str) -> dict[str, Any]:
        """删除指定模型及其任务绑定。"""
        try:
            await _ai_model_repository().delete(model_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await _reload_agent()
        return {"ok": True}

    @app.get("/api/ai/token-stats", dependencies=[Depends(require_token)])
    async def ai_token_stats() -> dict[str, Any]:
        """Token 总计、模型、日、月聚合。"""
        return await _agent_repository().token_summary()

    @app.get("/api/ai/logs", dependencies=[Depends(require_token)])
    async def ai_logs(
        model_id: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        """查看全局或指定模型的逐次调用日志，包含完整入参与结果。"""
        return await _agent_repository().list_model_calls(model_id=model_id, limit=limit)

    @app.get("/api/ai/models/{model_id}/logs", dependencies=[Depends(require_token)])
    async def ai_model_logs(
        model_id: str,
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        """查看模型逐次调用日志，包含完整入参与结果。

        只按模型 ID 匹配：网关返回的模型名常与配置名不一致（中转、别名、版本后缀），
        再叠加模型名过滤会把有 Token 消耗的调用全部漏掉。
        """
        model = await _ai_model_repository().get(model_id)
        if model is None:
            raise HTTPException(status_code=404, detail=f"模型不存在: {model_id}")
        return await _agent_repository().list_model_calls(model_id=model_id, limit=limit)

    @app.get("/api/ai/tasks", dependencies=[Depends(require_token)])
    async def list_ai_tasks() -> list[dict[str, Any]]:
        """列出固定任务清单及其绑定模型。"""
        bindings = {item.task: item.model_id for item in await _ai_task_repository().list()}
        models = {item.model_id: item for item in await _ai_model_repository().list()}
        providers = {item.provider_id: item.name for item in await _ai_provider_repository().list()}
        payload: list[dict[str, Any]] = []
        for task, label in get_ai_tasks():
            model = models.get(bindings.get(task, ""))
            payload.append(
                {
                    "task": task,
                    "label": label,
                    "model_id": model.model_id if model else None,
                    "model_name": model.model_name if model else "",
                    "model_label": model.label if model else "",
                    "provider_name": providers.get(model.provider_id, "") if model else "",
                }
            )
        return payload

    @app.put("/api/ai/tasks/{task}", dependencies=[Depends(require_token)])
    async def bind_ai_task(task: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """绑定任务到模型；``model_id`` 为空时解除绑定。"""
        model_id = body.get("model_id")
        try:
            binding = await _ai_task_repository().bind(task, str(model_id) if model_id else None)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await _reload_agent()
        return {"task": task, "model_id": binding.model_id if binding else None}

    @app.get("/api/ai/config", dependencies=[Depends(require_token)])
    async def get_agent_config() -> dict[str, Any]:
        """读取 Agent 配置。"""
        config = await _agent_config_repository().get()
        return {
            "enabled": config.enabled,
            "interval_seconds": config.interval_seconds,
            "symbols": list(config.symbols),
            "max_tool_calls": config.max_tool_calls,
            "trade_mode": config.trade_mode.value,
        }

    @app.put("/api/ai/config", dependencies=[Depends(require_token)])
    async def update_agent_config(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """更新 Agent 配置。"""
        current = await _agent_config_repository().get()
        symbols = body.get("symbols", list(current.symbols))
        if not isinstance(symbols, list):
            symbols = list(current.symbols)
        config = AgentRuntimeConfig(
            enabled=bool(body.get("enabled", current.enabled)),
            interval_seconds=float(body.get("interval_seconds", current.interval_seconds)),
            symbols=tuple(str(item) for item in symbols),
            max_tool_calls=int(body.get("max_tool_calls", current.max_tool_calls)),
            trade_mode=AgentTradeMode.normalize(body.get("trade_mode", current.trade_mode)),
        )
        saved = await _agent_config_repository().save(config)
        await _reload_agent()
        return {
            "enabled": saved.enabled,
            "interval_seconds": saved.interval_seconds,
            "symbols": list(saved.symbols),
            "max_tool_calls": saved.max_tool_calls,
            "trade_mode": saved.trade_mode.value,
        }

    # ------------------------------------------------------------------
    # 交易所对接（UID 级）
    # ------------------------------------------------------------------
    @app.get("/api/exchanges", dependencies=[Depends(require_token)])
    async def list_exchanges() -> list[dict[str, Any]]:
        """列出交易所对接（不返回明文凭证）。"""
        repository = _exchange_repository()
        return [_exchange_payload(item) for item in await repository.list_exchanges()]

    @app.post("/api/exchanges", dependencies=[Depends(require_token)])
    async def save_exchange(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """创建或更新交易所对接。"""
        try:
            exchange_id = body.get("exchange_id")
            item = await _exchange_repository().save_exchange(
                exchange_id=int(exchange_id) if exchange_id else None,
                exchange_code=str(body.get("exchange_code") or "htx").lower(),
                exchange_name=str(body.get("exchange_name") or ""),
                rest_host=str(body.get("rest_host") or ""),
                ws_public_url=str(body.get("ws_public_url") or ""),
                ws_private_url=str(body.get("ws_private_url") or ""),
                request_timeout_seconds=float(body.get("request_timeout_seconds") or 10.0),
                rate_limit_enabled=bool(body.get("rate_limit_enabled", True)),
                read_rate_limit=int(body.get("read_rate_limit") or 72),
                trade_rate_limit=int(body.get("trade_rate_limit") or 72),
                public_rate_limit=int(body.get("public_rate_limit") or 240),
                rate_limit_period_seconds=float(body.get("rate_limit_period_seconds") or 3.0),
                max_retries=int(body.get("max_retries") or 2),
                retry_backoff_seconds=float(body.get("retry_backoff_seconds") or 0.5),
                enabled=bool(body.get("enabled", True)),
                is_default=bool(body.get("is_default", False)),
                demo=bool(body.get("demo", False)),
                symbols=body.get("symbols") if "symbols" in body else None,
                extra=body.get("extra") if isinstance(body.get("extra"), dict) else {},
                api_key=body.get("api_key"),
                api_secret=body.get("api_secret"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await _reload_worker()
        return _exchange_payload(item)

    @app.put("/api/exchanges/{exchange_id}", dependencies=[Depends(require_token)])
    async def update_exchange(exchange_id: int, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """更新指定交易所对接。"""
        body["exchange_id"] = exchange_id
        return await save_exchange(body)

    @app.post(
        "/api/exchanges/{exchange_id}/default",
        dependencies=[Depends(require_token)],
    )
    async def default_exchange(exchange_id: int) -> dict[str, Any]:
        """设置默认交易所对接。"""
        try:
            item = await _exchange_repository().set_default_exchange(exchange_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await _reload_worker()
        return _exchange_payload(item)

    @app.delete("/api/exchanges/{exchange_id}", dependencies=[Depends(require_token)])
    async def delete_exchange(exchange_id: int) -> dict[str, Any]:
        """删除交易所对接及其下属账户与加密凭证。"""
        try:
            await _exchange_repository().delete_exchange(exchange_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await _reload_worker()
        return {"ok": True}

    # ------------------------------------------------------------------
    # 交易所账户（资金池级）
    # ------------------------------------------------------------------
    @app.get("/api/exchange-accounts", dependencies=[Depends(require_token)])
    async def list_exchange_accounts(exchange_id: int | None = None) -> list[dict[str, Any]]:
        """列出交易所账户。"""
        repository = _exchange_repository()
        items = await repository.list_accounts(exchange_id=exchange_id)
        return [_account_payload(item) for item in items]

    @app.post("/api/exchange-accounts", dependencies=[Depends(require_token)])
    async def save_exchange_account(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """创建或更新交易所账户。"""
        try:
            account_id = body.get("account_id")
            item = await _exchange_repository().save_account(
                exchange_id=int(body.get("exchange_id") or 0),
                account_id=int(account_id) if account_id else None,
                account_type=str(body.get("account_type") or "futures"),
                account_name=str(body.get("account_name") or ""),
                margin_mode=str(body.get("margin_mode") or "cross"),
                position_mode=str(body.get("position_mode") or "single_side"),
                demo_balance=body.get("demo_balance"),
                enabled=bool(body.get("enabled", True)),
                trading_enabled=bool(body.get("trading_enabled", False)),
                is_default=bool(body.get("is_default", False)),
                extra=body.get("extra") if isinstance(body.get("extra"), dict) else {},
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await _reload_worker()
        return _account_payload(item)

    @app.put(
        "/api/exchange-accounts/{account_id}",
        dependencies=[Depends(require_token)],
    )
    async def update_exchange_account(
        account_id: int, body: dict[str, Any] = Body(...)
    ) -> dict[str, Any]:
        """更新指定交易所账户。"""
        body["account_id"] = account_id
        return await save_exchange_account(body)

    @app.post(
        "/api/exchange-accounts/{account_id}/default",
        dependencies=[Depends(require_token)],
    )
    async def default_exchange_account(account_id: int) -> dict[str, Any]:
        """设置交易所内默认账户。"""
        try:
            item = await _exchange_repository().set_default_account(account_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await _reload_worker()
        return _account_payload(item)

    @app.post(
        "/api/exchange-accounts/{account_id}/deposit",
        dependencies=[Depends(require_token)],
    )
    async def deposit_exchange_account(
        account_id: int, body: dict[str, Any] = Body(...)
    ) -> dict[str, Any]:
        """给模拟交易所的账户充入虚拟资金。

        余额由适配器每次直接读库，因此这里无需重载 Worker，避免打断策略循环。
        """
        try:
            amount = body.get("amount")
            if amount is None:
                raise ValueError("缺少充入金额")
            item = await _exchange_repository().deposit_demo_funds(account_id, amount)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _account_payload(item)

    @app.get(
        "/api/exchange-accounts/{account_id}/cash-flows",
        dependencies=[Depends(require_token)],
    )
    async def list_exchange_account_cash_flows(
        account_id: int, limit: int = 200
    ) -> list[dict[str, Any]]:
        """列出账户的资金流水（充入 / 划出），按时间倒序。"""
        try:
            return await _exchange_repository().list_cash_flows(account_id, limit=limit)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get(
        "/api/exchange-accounts/{account_id}/leverages",
        dependencies=[Depends(require_token)],
    )
    async def exchange_leverages(account_id: int, refresh: bool = False) -> Any:
        """账户-合约杠杆配置；``refresh`` 为真时回读交易所实际值。"""
        params = _worker_params(await _account_key(account_id), refresh=refresh)
        return await _forward(worker, "GET", "/api/leverage", params=params, timeout=30.0)

    @app.put(
        "/api/exchange-accounts/{account_id}/leverages",
        dependencies=[Depends(require_token)],
    )
    async def save_exchange_leverages(account_id: int, body: dict[str, Any] = Body(...)) -> Any:
        """保存期望杠杆；只落库，不下发交易所。"""
        params = _worker_params(await _account_key(account_id))
        return await _forward(worker, "PUT", "/api/leverage", json=body, params=params)

    @app.post(
        "/api/exchange-accounts/{account_id}/leverages/sync",
        dependencies=[Depends(require_token)],
    )
    async def sync_exchange_leverages(account_id: int, body: dict[str, Any] = Body(...)) -> Any:
        """保存并下发杠杆到交易所；逐合约返回结果，耗时较长。"""
        params = _worker_params(await _account_key(account_id))
        return await _forward(
            worker,
            "POST",
            "/api/leverage/sync",
            json=body,
            params=params,
            timeout=60.0,
        )

    @app.delete(
        "/api/exchange-accounts/{account_id}",
        dependencies=[Depends(require_token)],
    )
    async def delete_exchange_account(account_id: int) -> dict[str, Any]:
        """删除交易所账户，并清理其名下的历史数据与模拟盘状态文件。"""
        try:
            await _exchange_repository().delete_account(account_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await _reload_worker()
        # 模拟盘适配器把持仓/订单/已实现盈亏持久化在按账户主键命名的独立 JSON
        # 文件里；若不删除，新建账户复用同一主键时旧的模拟持仓会被重新加载。
        # 上面的 reload 已停掉该账户的适配器（账户已不在库中，不会再建），此刻
        # 删文件不会被回写。
        state_file = settings.data_dir / "demo" / f"account_{account_id}.json"
        with contextlib.suppress(OSError):
            state_file.unlink(missing_ok=True)
        return {"ok": True}

    # ------------------------------------------------------------------
    # 顶部栏账户切换
    # ------------------------------------------------------------------
    @app.get("/api/accounts/selectable", dependencies=[Depends(require_token)])
    async def selectable_accounts() -> list[dict[str, Any]]:
        """列出可切换的账户：已启用，且已配置凭证或属于模拟交易所。"""
        try:
            items = await _exchange_repository().list_selectable()
        except Exception:
            return []
        return [_account_payload(item) for item in items]

    @app.post("/api/accounts/switch", dependencies=[Depends(require_token)])
    async def switch_account(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """切换全局默认账户；跨交易所时同时切换默认交易所。"""
        account_id = int(body.get("account_id") or 0)
        if account_id <= 0:
            raise HTTPException(status_code=400, detail="account_id 必须大于 0")
        try:
            item = await _exchange_repository().switch_account(account_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await _reload_worker()
        return _account_payload(item)

    @app.get("/api/ui/settings", dependencies=[Depends(require_token)])
    async def ui_settings() -> dict[str, Any]:
        """读取 UI 设置（持久化在 ``sys_config``）。"""
        repository = _system_config_repository()
        values = await repository.get_prefix("ui.")
        prompt = values.get("ui.close_prompt", "true").lower()
        tray_notify = values.get("ui.tray_notify", "true").lower()
        collapsed = values.get("ui.sidebar_collapsed", "false").lower()
        market_collapsed = values.get("ui.market_side_collapsed", "false").lower()
        from astra_trade.libs.market.kline_session import normalize_kline_session_mode

        kline_session_mode = normalize_kline_session_mode(
            values.get("market.kline_session_mode", "utc_8")
        ).value
        if "market.kline_session_mode" not in values:
            saved_mode = await repository.get("market.kline_session_mode")
            if saved_mode:
                kline_session_mode = normalize_kline_session_mode(saved_mode).value
        return {
            "theme": values.get("ui.theme", "light"),
            "close_action": values.get("ui.close_action", "background"),
            "close_prompt": prompt not in {"false", "0", "no"},
            "tray_notify": tray_notify not in {"false", "0", "no"},
            "depth_color": values.get("ui.depth_color", "cn"),
            "kline_session_mode": kline_session_mode,
            "sidebar_collapsed": collapsed not in {"false", "0", "no"},
            "market_side_collapsed": market_collapsed not in {"false", "0", "no"},
        }

    @app.put("/api/ui/settings", dependencies=[Depends(require_token)])
    async def update_ui_settings(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """更新 UI 设置；写入 ``sys_config``。"""
        repository = _system_config_repository()
        if "theme" in body:
            theme = str(body["theme"]).lower()
            if theme not in {"light", "dark"}:
                raise HTTPException(status_code=400, detail="theme 必须是 light 或 dark")
            await repository.set("ui.theme", theme, description="AstraTrade UI theme")
        if "close_action" in body:
            action = str(body["close_action"]).lower()
            if action not in {"background", "exit"}:
                raise HTTPException(
                    status_code=400,
                    detail="close_action 必须是 background 或 exit",
                )
            await repository.set("ui.close_action", action, description="AstraTrade close action")
        if "depth_color" in body:
            depth_color = str(body["depth_color"]).lower()
            if depth_color not in {"cn", "intl"}:
                raise HTTPException(
                    status_code=400,
                    detail="depth_color 必须是 cn 或 intl",
                )
            await repository.set(
                "ui.depth_color",
                depth_color,
                description="AstraTrade depth color scheme",
            )
        if "close_prompt" in body:
            raw_prompt = body["close_prompt"]
            prompt = (
                str(raw_prompt).lower() not in {"false", "0", "no"}
                if isinstance(raw_prompt, str)
                else bool(raw_prompt)
            )
            await repository.set(
                "ui.close_prompt",
                "true" if prompt else "false",
                description="AstraTrade show close prompt",
            )
        if "tray_notify" in body:
            raw_notify = body["tray_notify"]
            tray_notify = (
                str(raw_notify).lower() not in {"false", "0", "no"}
                if isinstance(raw_notify, str)
                else bool(raw_notify)
            )
            await repository.set(
                "ui.tray_notify",
                "true" if tray_notify else "false",
                description="AstraTrade show tray minimize notification",
            )
        if "kline_session_mode" in body:
            from astra_trade.libs.market.kline_session import KlineSessionMode

            raw_mode = str(body["kline_session_mode"]).strip().lower()
            valid_modes = {item.value for item in KlineSessionMode}
            if raw_mode not in valid_modes:
                raise HTTPException(
                    status_code=400,
                    detail="kline_session_mode 必须是 rolling_24h、utc_0 或 utc_8",
                )
            await repository.set(
                "market.kline_session_mode",
                raw_mode,
                description="AstraTrade kline session & change% baseline mode",
            )
            from contextlib import suppress

            with suppress(Exception):
                await _forward(
                    worker,
                    "POST",
                    "/api/market/session-mode",
                    json={"kline_session_mode": raw_mode},
                )
            with suppress(Exception):
                await _forward(agent, "POST", "/api/scanner/reset-cache")
        if "sidebar_collapsed" in body:
            raw_collapsed = body["sidebar_collapsed"]
            collapsed = (
                str(raw_collapsed).lower() not in {"false", "0", "no"}
                if isinstance(raw_collapsed, str)
                else bool(raw_collapsed)
            )
            await repository.set(
                "ui.sidebar_collapsed",
                "true" if collapsed else "false",
                description="AstraTrade sidebar collapsed",
            )
        if "market_side_collapsed" in body:
            raw_market_collapsed = body["market_side_collapsed"]
            market_collapsed = (
                str(raw_market_collapsed).lower() not in {"false", "0", "no"}
                if isinstance(raw_market_collapsed, str)
                else bool(raw_market_collapsed)
            )
            await repository.set(
                "ui.market_side_collapsed",
                "true" if market_collapsed else "false",
                description="AstraTrade market side panel collapsed",
            )
        return await ui_settings()

    @app.post("/api/shutdown", dependencies=[Depends(require_token)])
    async def shutdown() -> dict[str, str]:
        """停止全部子进程并退出 Supervisor。"""

        async def _shutdown() -> None:
            await asyncio.sleep(0.3)
            await manager.stop_all()
            os._exit(0)

        app.state.shutdown_task = asyncio.create_task(_shutdown())
        return {"status": "shutting_down"}

    @app.get("/api/agent/prompts", dependencies=[Depends(require_token)])
    async def list_agent_prompts() -> list[dict[str, Any]]:
        """列出全部内置提示词片段及用户自定义覆盖状态。"""
        base_registry = PromptRegistry()
        merged_registry = PromptRegistry()
        prompt_repo = PromptRepository(get_sessionmaker())
        overrides = await prompt_repo.list_overrides()
        merged_registry.apply_overrides(overrides)
        override_map = {item["key"]: item for item in overrides}
        result: list[dict[str, Any]] = []
        for base in base_registry.all_sections():
            cur = merged_registry.get(base.key)
            ov = override_map.get(base.key)
            result.append(
                {
                    "key": base.key,
                    "title": base.title or base.key,
                    "description": base.description,
                    "target": base.target,
                    "kind": base.kind.value,
                    "order": base.order,
                    "when": base.when,
                    "locked": base.locked,
                    "editable_mode": base.editable_mode.value,
                    "required_vars": list(base.required_vars),
                    "version": cur.version,
                    "customized": cur.customized,
                    "mode": str(ov["mode"]) if ov else base.editable_mode.value,
                    "content": cur.template,
                    "default_content": base.template,
                }
            )
        return result

    @app.put("/api/agent/prompts/{key}", dependencies=[Depends(require_token)])
    async def save_agent_prompt(
        key: str, body: dict[str, Any] = Body(default_factory=dict)
    ) -> dict[str, Any]:
        """校验并保存用户自定义提示词覆盖。"""
        content = str(body.get("content") or "")
        mode = str(body.get("mode") or "replace")
        registry = PromptRegistry()
        try:
            updated = registry.apply_override(key, content, mode=mode)
        except PromptValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        prompt_repo = PromptRepository(get_sessionmaker())
        saved = await prompt_repo.upsert_override(key, content, mode=mode)
        await _reload_agent()
        return {**saved, "rendered_content": updated.template}

    @app.delete("/api/agent/prompts/{key}", dependencies=[Depends(require_token)])
    async def reset_agent_prompt(key: str) -> dict[str, Any]:
        """删除用户自定义覆盖，恢复内置默认提示词。"""
        prompt_repo = PromptRepository(get_sessionmaker())
        deleted = await prompt_repo.delete_override(key)
        await _reload_agent()
        return {"key": key, "reset": deleted}

    @app.post("/api/agent/prompts/preview", dependencies=[Depends(require_token)])
    async def preview_agent_prompts(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        """按指定场景预览组合后的完整提示词。"""
        target = str(body.get("target") or "agent.decision")
        reason = str(body.get("reason") or "scheduled")
        trade_mode = str(body.get("trade_mode") or "AUTO")
        present = [str(s) for s in (body.get("present_sections") or [])]
        registry = PromptRegistry()
        prompt_repo = PromptRepository(get_sessionmaker())
        registry.apply_overrides(await prompt_repo.list_overrides())
        composed = PromptComposer(registry).compose(
            target,
            reason=reason,
            trade_mode=trade_mode,
            present_sections=present,
            variables={"tool_specs": "[]", "items_block": "(示例)", "context_block": "(示例)"},
        )
        return {
            "content": composed.content,
            "prompt_hash": composed.prompt_hash,
            "versions": list(composed.versions),
        }

    @app.get("/api/agent/tools", dependencies=[Depends(require_token)])
    async def list_agent_tools() -> dict[str, Any]:
        """汇总各后台服务动态上报的工具目录。"""
        items: list[dict[str, Any]] = []
        services: dict[str, str] = {}
        for svc_name, client in (("worker", worker), ("intel", intel)):
            try:
                data = await _forward(client, "GET", "/api/tools")
                tools = data.get("tools") or []
                for t in tools:
                    if isinstance(t, dict):
                        items.append({**t, "service": svc_name})
                services[svc_name] = "online"
            except HTTPException:
                services[svc_name] = "offline"
        return {"services": services, "tools": items}

    @app.get("/api/intel/sources", dependencies=[Depends(require_token)])
    async def list_intel_sources() -> list[dict[str, Any]]:
        """列出舆情数据源配置（API Key 仅返回脱敏掩码）。"""
        repo = SentimentSourceRepository(get_sessionmaker(), secret_box=SecretBox.from_settings())
        await repo.ensure_defaults()
        items = await repo.list_sources(decrypt=False)
        return [
            {
                "source_id": s.source_id,
                "provider": s.provider,
                "kind": s.kind,
                "enabled": s.enabled,
                "interval_seconds": s.interval_seconds,
                "api_key_hint": s.api_key_hint,
                "options": s.options,
                "monthly_budget": s.monthly_budget,
                "daily_budget": s.daily_budget,
                "retention_raw_days": s.retention_raw_days,
                "retention_summary_days": s.retention_summary_days,
            }
            for s in items
        ]

    @app.put("/api/intel/sources/{source_id}", dependencies=[Depends(require_token)])
    async def save_intel_source(
        source_id: str, body: dict[str, Any] = Body(default_factory=dict)
    ) -> dict[str, Any]:
        """更新舆情数据源配置并通知 Intel Worker 重载。"""
        repo = SentimentSourceRepository(get_sessionmaker(), secret_box=SecretBox.from_settings())
        updated = await repo.upsert_source(
            source_id,
            provider=str(body.get("provider") or "rss"),
            kind=str(body.get("kind") or "news"),
            enabled=bool(body.get("enabled", True)),
            interval_seconds=int(body.get("interval_seconds", 120)),
            api_key=body.get("api_key") if "api_key" in body else None,
            options=body.get("options") if isinstance(body.get("options"), dict) else None,
            monthly_budget=int(body.get("monthly_budget", 0)),
            daily_budget=int(body.get("daily_budget", 0)),
            retention_raw_days=int(body.get("retention_raw_days", 3)),
            retention_summary_days=int(body.get("retention_summary_days", 30)),
        )
        with contextlib.suppress(Exception):
            await _forward(intel, "POST", "/api/reload")
        return {
            "source_id": updated.source_id,
            "provider": updated.provider,
            "kind": updated.kind,
            "enabled": updated.enabled,
            "interval_seconds": updated.interval_seconds,
            "api_key_hint": updated.api_key_hint,
            "options": updated.options,
            "monthly_budget": updated.monthly_budget,
            "daily_budget": updated.daily_budget,
            "retention_raw_days": updated.retention_raw_days,
            "retention_summary_days": updated.retention_summary_days,
        }

    @app.get("/api/intel/snapshot", dependencies=[Depends(require_token)])
    async def intel_snapshot(symbols: str = Query(default="BTC-USDT")) -> dict[str, Any]:
        """转发查询舆情快照；Intel 未启用时优雅降级返回空结果。"""
        try:
            res = await _forward(intel, "GET", "/api/snapshot", params={"symbols": symbols})
            return {"available": True, **res} if isinstance(res, dict) else {"available": False, "items": {}}
        except HTTPException:
            return {"available": False, "items": {}}

    @app.get("/api/intel/news", dependencies=[Depends(require_token)])
    async def intel_news(
        symbol: str | None = Query(default=None),
        since_hours: int = Query(default=24, ge=1, le=720),
        min_importance: int = Query(default=0, ge=0, le=5),
        limit: int = Query(default=30, ge=1, le=100),
    ) -> dict[str, Any]:
        """转发查询轻量新闻摘要列表。"""
        params: dict[str, Any] = {
            "since_hours": since_hours,
            "min_importance": min_importance,
            "limit": limit,
        }
        if symbol:
            params["symbol"] = symbol
        try:
            res = await _forward(intel, "GET", "/api/news", params=params)
            return {"available": True, **res} if isinstance(res, dict) else {"available": False, "items": []}
        except HTTPException:
            return {"available": False, "items": []}

    @app.get("/api/intel/news/{item_id}", dependencies=[Depends(require_token)])
    async def intel_news_detail(item_id: str) -> dict[str, Any]:
        """转发查询单条新闻详情。"""
        try:
            res = await _forward(intel, "GET", f"/api/news/{item_id}")
            return dict(res) if isinstance(res, dict) else {"error": "invalid_response"}
        except HTTPException as exc:
            return {"error": exc.detail}

    @app.get("/api/intel/history", dependencies=[Depends(require_token)])
    async def intel_history(
        symbol: str = Query(default="MARKET"),
        metric: str = Query(default="fng"),
        window: str = Query(default="7d"),
    ) -> dict[str, Any]:
        """转发查询情绪指标序列。"""
        try:
            res = await _forward(
                intel,
                "GET",
                "/api/history",
                params={"symbol": symbol, "metric": metric, "window": window},
            )
            return {"available": True, **res} if isinstance(res, dict) else {"available": False, "items": []}
        except HTTPException:
            return {"available": False, "items": []}

    @app.websocket("/ws/status")
    async def websocket_status(
        websocket: WebSocket,
        token: str | None = None,
        request_id: str | None = None,
    ) -> None:
        """推送 Supervisor 状态变化。"""
        if not token or not secrets.compare_digest(token, expected_token):
            # 令牌不匹配时直接关闭连接。
            await websocket.close(code=4401)
            return

        await websocket.accept()
        queue = hub.subscribe()
        try:
            # 连接建立后先发送一次完整快照，后续只推送增量事件。
            await websocket.send_json(
                {
                    "type": "snapshot",
                    "request_id": request_id or new_request_id(),
                    "status": manager.snapshot().model_dump(),
                }
            )
            while True:
                event = await queue.get()
                await websocket.send_json(event)
        except WebSocketDisconnect:
            pass
        finally:
            hub.unsubscribe(queue)

    @app.websocket("/ws/market")
    async def websocket_market(
        websocket: WebSocket,
        token: str | None = None,
    ) -> None:
        """行情推送流：把 Worker /ws/market 的聚合行情转发给桌面端。

        桌面端发送 ``{"op": "sub"|"unsub", "channel": ..., ...}`` 管理订阅；
        中继聚合所有连接的兴趣后映射为一路上游订阅。
        """
        if not token or not secrets.compare_digest(token, expected_token):
            await websocket.close(code=4401)
            return

        await websocket.accept()
        client_id = uuid.uuid4().hex
        queue = market_relay.subscribe()

        async def pump() -> None:
            """把中继事件转发到这条连接。"""
            while True:
                event = await queue.get()
                try:
                    await websocket.send_json(event)
                except Exception:
                    # 连接已断开；由外层 receive 循环感知并清理。
                    return

        pump_task = asyncio.create_task(pump())
        try:
            await websocket.send_json({"channel": "state", "connected": market_relay.connected})
            while True:
                try:
                    message = await websocket.receive_json()
                except ValueError:
                    await websocket.send_json({"channel": "error", "message": "消息不是 JSON 对象"})
                    continue
                failure = await market_relay.apply_interest(client_id, message)
                if failure is not None:
                    await websocket.send_json({"channel": "error", "message": failure})
        except WebSocketDisconnect:
            pass
        finally:
            pump_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pump_task
            await market_relay.drop_client(client_id)
            market_relay.unsubscribe(queue)

    return app
