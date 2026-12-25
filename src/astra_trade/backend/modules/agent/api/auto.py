"""Agent 自动模式网关路由（进程内直调 Agent 运行时）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.agent.auto import service as _service


def build_auto_gateway_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建模块网关路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    def runtime() -> Any:
        """读取 Agent 运行时；未注入时返回 503。"""
        if ctx.agent_runtime is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入 Agent 运行时")
        return ctx.agent_runtime

    @router.get("/api/agent/status", dependencies=[Depends(require_token)])
    async def agent_status() -> Any:
        """Agent 状态。"""
        return runtime().status()

    @router.get("/api/agent/decisions", dependencies=[Depends(require_token)])
    async def agent_decisions(
        limit: int = Query(default=100, ge=1, le=500),
        before_ms: int | None = Query(default=None),
        before_id: int | None = Query(default=None),
        since_ms: int | None = Query(default=None),
        symbol: str | None = Query(default=None),
        action: str | None = Query(default=None),
    ) -> Any:
        """AI 决策记录（支持游标分页与筛选）。"""
        return await _service.list_decisions(
            runtime(),
            limit=limit,
            before_ms=before_ms,
            before_id=before_id,
            since_ms=since_ms,
            symbol=symbol,
            action=action,
        )

    @router.get("/api/agent/executions", dependencies=[Depends(require_token)])
    async def agent_executions(
        limit: int = Query(default=100, ge=1, le=1000),
        status: str | None = Query(default=None),
    ) -> Any:
        """Agent 运行记录（用于呈现失败轮次）。"""
        return await _service.list_executions(runtime(), limit=limit, status=status)

    @router.get("/api/agent/tool-calls", dependencies=[Depends(require_token)])
    async def agent_tool_calls(
        limit: int = Query(default=200, ge=1, le=1000),
        execution_ids: str | None = Query(default=None),
    ) -> Any:
        """工具调用记录（支持按运行 ID 批量筛选）。"""
        return await _service.list_tool_calls(runtime(), limit=limit, execution_ids=execution_ids)

    @router.get("/api/agent/signals", dependencies=[Depends(require_token)])
    async def agent_signals(
        symbol: str | None = Query(default=None),
        status: str | None = Query(default=None),
        setup_type: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> Any:
        """波段/多周期候选与被拦截信号流水。"""
        return await _service.list_signals(
            runtime(),
            symbol=symbol,
            status=status,
            setup_type=setup_type,
            limit=limit,
        )

    @router.get("/api/agent/signals/performance", dependencies=[Depends(require_token)])
    async def agent_signals_performance(horizon: str = Query(default="24h")) -> Any:
        """按形态聚合信号事后期望 R、胜率与 LLM 否决归因。"""
        return await _service.signals_performance(runtime(), horizon=horizon)

    @router.post("/api/agent/signals/scan", dependencies=[Depends(require_token)])
    async def agent_signals_scan(body: dict[str, Any] = Body(default_factory=dict)) -> Any:
        """手动触发一次全币种（或指定币种）确定性机会扫描。"""
        raw_symbols = body.get("symbols") if isinstance(body, dict) else None
        symbols = (
            [str(s).strip() for s in raw_symbols if str(s).strip()]
            if isinstance(raw_symbols, list)
            else None
        )
        try:
            return await _service.scan_signals(runtime(), symbols)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @router.get("/api/agent/signals/{signal_id}", dependencies=[Depends(require_token)])
    async def agent_signal_detail(signal_id: str) -> Any:
        """单条信号详情（含 12 项闸门明细与多窗口结果）。"""
        try:
            return await _service.signal_detail(runtime(), signal_id)
        except _service.SignalNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/agent/setup-config", dependencies=[Depends(require_token)])
    async def get_setup_config(
        exchange_id: int | None = Query(default=None),
        account_id: int | None = Query(default=None),
    ) -> Any:
        """读取机会引擎模式、扫盘周期预设与闸门配置。"""
        return await _service.get_setup_config(
            runtime(), exchange_id=exchange_id, account_id=account_id
        )

    @router.put("/api/agent/setup-config", dependencies=[Depends(require_token)])
    async def update_setup_config(
        body: dict[str, Any] = Body(...),
        exchange_id: int | None = Query(default=None),
        account_id: int | None = Query(default=None),
    ) -> Any:
        """更新机会引擎模式、扫盘周期预设与闸门配置。"""
        return await _service.update_setup_config(
            runtime(), body, exchange_id=exchange_id, account_id=account_id
        )

    @router.post("/api/agent/run", dependencies=[Depends(require_token)])
    async def agent_run() -> Any:
        """手动触发一次 Agent 分析。"""
        try:
            return await _service.run_once(runtime())
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
