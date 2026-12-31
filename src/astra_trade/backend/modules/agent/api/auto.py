"""Agent 自动模式网关路由（标准静态 APIRouter）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Query

from astra_trade.backend.infra.http import (
    AppError,
    BadRequestError,
    NotFoundError,
    ServiceUnavailableError,
    require_auth,
)
from astra_trade.backend.modules.agent.api.dependencies import get_agent_runtime
from astra_trade.backend.modules.agent.auto import service as _service
from astra_trade.backend.modules.agent.models.dto import (
    AgentDecisionDTO,
    AgentExecutionDTO,
    AgentRunResponse,
    AgentStatusDTO,
    AgentToolCallDTO,
    MarketSignalDTO,
    SetupConfigDTO,
    SetupConfigUpdateRequest,
    SignalPerformanceResponse,
    SignalScanRequest,
)

router = APIRouter(prefix="/api/agent", tags=["agent"], dependencies=[Depends(require_auth)])


@router.get("/status", response_model=AgentStatusDTO)
async def agent_status(runtime: Any = Depends(get_agent_runtime)) -> AgentStatusDTO:
    """Agent 状态。"""
    return AgentStatusDTO.model_validate(runtime.status())


@router.get("/decisions", response_model=list[AgentDecisionDTO])
async def agent_decisions(
    limit: int = Query(default=100, ge=1, le=500),
    before_ms: int | None = Query(default=None),
    before_id: int | None = Query(default=None),
    since_ms: int | None = Query(default=None),
    symbol: str | None = Query(default=None),
    action: str | None = Query(default=None),
    runtime: Any = Depends(get_agent_runtime),
) -> list[AgentDecisionDTO]:
    """AI 决策记录（支持游标分页与筛选）。"""
    rows = await _service.list_decisions(
        runtime,
        limit=limit,
        before_ms=before_ms,
        before_id=before_id,
        since_ms=since_ms,
        symbol=symbol,
        action=action,
    )
    return [AgentDecisionDTO.model_validate(row) for row in rows]


@router.get("/executions", response_model=list[AgentExecutionDTO])
async def agent_executions(
    limit: int = Query(default=100, ge=1, le=1000),
    status: str | None = Query(default=None),
    runtime: Any = Depends(get_agent_runtime),
) -> list[AgentExecutionDTO]:
    """Agent 运行记录（用于呈现失败轮次）。"""
    rows = await _service.list_executions(runtime, limit=limit, status=status)
    return [AgentExecutionDTO.model_validate(row) for row in rows]


@router.get("/tool-calls", response_model=list[AgentToolCallDTO])
async def agent_tool_calls(
    limit: int = Query(default=200, ge=1, le=1000),
    execution_ids: str | None = Query(default=None),
    runtime: Any = Depends(get_agent_runtime),
) -> list[AgentToolCallDTO]:
    """工具调用记录（支持按运行 ID 批量筛选）。"""
    rows = await _service.list_tool_calls(runtime, limit=limit, execution_ids=execution_ids)
    return [AgentToolCallDTO.model_validate(row) for row in rows]


@router.get("/signals", response_model=list[MarketSignalDTO])
async def agent_signals(
    symbol: str | None = Query(default=None),
    status: str | None = Query(default=None),
    setup_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    runtime: Any = Depends(get_agent_runtime),
) -> list[MarketSignalDTO]:
    """波段/多周期候选与被拦截信号流水。"""
    rows = await _service.list_signals(
        runtime,
        symbol=symbol,
        status=status,
        setup_type=setup_type,
        limit=limit,
    )
    return [MarketSignalDTO.model_validate(row) for row in rows]


@router.get("/signals/performance", response_model=SignalPerformanceResponse)
async def agent_signals_performance(
    horizon: str = Query(default="24h"),
    runtime: Any = Depends(get_agent_runtime),
) -> SignalPerformanceResponse:
    """按形态聚合信号事后期望 R、胜率与 LLM 否决归因。"""
    data = await _service.signals_performance(runtime, horizon=horizon)
    return SignalPerformanceResponse.model_validate(data)


@router.post("/signals/scan", response_model=dict[str, object])
async def agent_signals_scan(
    body: SignalScanRequest = Body(default_factory=SignalScanRequest),
    runtime: Any = Depends(get_agent_runtime),
) -> dict[str, object]:
    """手动触发一次全币种（或指定币种）确定性机会扫描。"""
    symbols = [s.strip() for s in (body.symbols or []) if s.strip()] or None
    try:
        result = await _service.scan_signals(runtime, symbols)
    except RuntimeError as exc:
        raise ServiceUnavailableError(str(exc)) from exc
    return dict(result) if isinstance(result, dict) else {"ok": False, "items": []}


@router.get("/signals/{signal_id}", response_model=MarketSignalDTO)
async def agent_signal_detail(
    signal_id: str,
    runtime: Any = Depends(get_agent_runtime),
) -> MarketSignalDTO:
    """单条信号详情（含 13 项闸门明细与多窗口结果）。"""
    try:
        data = await _service.signal_detail(runtime, signal_id)
    except _service.SignalNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    return MarketSignalDTO.model_validate(data)


@router.get("/setup-config", response_model=SetupConfigDTO)
async def get_setup_config(
    exchange_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    runtime: Any = Depends(get_agent_runtime),
) -> SetupConfigDTO:
    """读取机会引擎模式、扫盘周期预设与闸门配置。"""
    data = await _service.get_setup_config(runtime, exchange_id=exchange_id, account_id=account_id)
    return SetupConfigDTO.model_validate(data)


@router.put("/setup-config", response_model=SetupConfigDTO)
async def update_setup_config(
    body: SetupConfigUpdateRequest,
    exchange_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    runtime: Any = Depends(get_agent_runtime),
) -> SetupConfigDTO:
    """更新机会引擎模式、扫盘周期预设与闸门配置。"""
    data = await _service.update_setup_config(
        runtime,
        body.model_dump(exclude_unset=True),
        exchange_id=exchange_id,
        account_id=account_id,
    )
    return SetupConfigDTO.model_validate(data)


@router.post("/run", response_model=AgentRunResponse)
async def agent_run(runtime: Any = Depends(get_agent_runtime)) -> AgentRunResponse:
    """手动触发一次 Agent 分析。"""
    try:
        data = await _service.run_once(runtime)
    except AppError:
        raise
    except Exception as exc:
        raise BadRequestError(str(exc)) from exc
    return AgentRunResponse.model_validate(data)


__all__ = ["router"]
