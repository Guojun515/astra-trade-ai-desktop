"""Agent Runtime HTTP 服务入口。"""

from __future__ import annotations

import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query

from astra_trade import __version__
from astra_trade.apps.agent.runtime.agent_runtime import AgentRuntime
from astra_trade.apps.agent.runtime.request_queue import AnalysisRequest
from astra_trade.libs.common.ipc.health import TOKEN_HEADER
from astra_trade.libs.common.time import utc_now_ms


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
            "results": [
                {
                    "symbol": item.symbol,
                    "execution_id": item.execution_id,
                    "status": item.status,
                    "executed": item.executed,
                    "error": item.error,
                    "decision": item.decision.model_dump() if item.decision else None,
                }
                for item in result.results
            ],
        }

    @app.post("/api/trigger", dependencies=[Depends(require_token)])
    async def trigger_analysis(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        """接收外部事件触发请求（如舆情异动）并投递到统一分析队列。"""
        if not runtime.enabled or runtime.service is None:
            return {"accepted": False, "merged": False, "reject_reason": "Agent 未启用或未就绪"}
        reason = str(body.get("reason") or "external").strip() or "external"
        raw_symbols = body.get("symbols") or []
        symbols = tuple(str(item) for item in raw_symbols if str(item).strip())
        priority = int(body.get("priority") or 5)
        payload = body.get("payload")
        req = AnalysisRequest(
            reason=reason,
            symbols=symbols,
            priority=priority,
            payload=dict(payload) if isinstance(payload, dict) else {},
        )
        res = runtime.submit_trigger(req)
        return {
            "accepted": res.accepted,
            "merged": res.merged,
            "reject_reason": res.reject_reason,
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

    @app.get("/api/signals", dependencies=[Depends(require_token)])
    async def list_signals(
        symbol: str | None = Query(default=None),
        status: str | None = Query(default=None),
        setup_type: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, Any]]:
        """查询波段/多周期候选与被拦截信号流水。"""
        return await runtime.signal_repository.list_signals(
            symbol=symbol, status=status, setup_type=setup_type, limit=limit
        )

    @app.get("/api/signals/performance", dependencies=[Depends(require_token)])
    async def signals_performance(
        horizon: str = Query(default="24h"),
    ) -> dict[str, Any]:
        """按形态聚合事后期望 R、胜率与 LLM 否决/闸门拦截归因统计。"""
        return await runtime.signal_repository.summarize_performance(horizon=horizon)

    @app.post("/api/signals/scan", dependencies=[Depends(require_token)])
    async def scan_signals_now(
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """手动立即触发一次确定性机会扫描。"""
        raw_symbols = body.get("symbols") if isinstance(body, dict) else None
        symbols = (
            [str(s).strip() for s in raw_symbols if str(s).strip()]
            if isinstance(raw_symbols, list)
            else None
        )
        try:
            return await runtime.scan_signals_once(symbols=symbols)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/signals/{signal_id}", dependencies=[Depends(require_token)])
    async def signal_detail(signal_id: str) -> dict[str, Any]:
        """查询单条信号完整详情（含 12 项闸门明细与多窗口结果追踪）。"""
        item = await runtime.signal_repository.get_signal(signal_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"信号不存在: {signal_id}")
        outcomes = await runtime.signal_repository.list_outcomes(signal_id)
        return {**item, "outcomes": outcomes}

    async def _current_scope() -> tuple[int, int]:
        resolver = getattr(runtime, "_resolve_account_scope", None)
        if not callable(resolver):
            return 0, 0
        scope = await resolver()
        if not isinstance(scope, dict):
            return 0, 0
        return int(scope.get("exchange_id") or 0), int(scope.get("account_id") or 0)

    @app.get("/api/setup-config", dependencies=[Depends(require_token)])
    async def get_setup_config() -> dict[str, Any]:
        """读取当前主账户的机会引擎模式、扫盘周期预设、最近扫盘摘要与下次扫盘时间。"""
        exchange_id, account_id = await _current_scope()
        cfg = await runtime.signal_repository.get_setup_config(
            exchange_id=exchange_id,
            account_id=account_id,
        )
        last_scan = getattr(runtime, "last_scan", None)
        if last_scan is not None:
            cfg["last_scan"] = last_scan
        scheduler = getattr(runtime, "bar_scheduler", None)
        if scheduler is not None and hasattr(scheduler, "next_scan_ms"):
            cfg["next_scan_ms"] = await scheduler.next_scan_ms()
        return cfg

    @app.put("/api/setup-config", dependencies=[Depends(require_token)])
    async def update_setup_config(
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """更新当前主账户的机会引擎模式、扫盘周期预设与闸门参数。"""
        exchange_id, account_id = await _current_scope()
        return await runtime.signal_repository.update_setup_config(
            dict(body or {}),
            exchange_id=exchange_id,
            account_id=account_id,
        )

    @app.post("/api/scanner/reset-cache", dependencies=[Depends(require_token)])
    async def reset_scanner_cache() -> dict[str, Any]:
        """清空机会扫描器的多周期 K 线内存缓存（切换 K 线时区基准后调用）。"""
        scanner = getattr(runtime, "scanner", None)
        if scanner is not None and hasattr(scanner, "_frame_cache"):
            scanner._frame_cache.clear()
        return {"ok": True}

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
