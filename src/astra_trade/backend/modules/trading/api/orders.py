"""交易模块 API 路由：账户、持仓、订单、盈亏分析与事件（标准静态 APIRouter）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from astra_trade.backend.infra.http import AppError, BadRequestError, NotFoundError, require_auth
from astra_trade.backend.modules.trading import service as _service
from astra_trade.backend.modules.trading.api.dependencies import (
    get_trading_runtime,
    resolve_account_key,
)
from astra_trade.backend.modules.trading.models.dto import (
    AccountSnapshotDTO,
    AccountSummaryDTO,
    ClosePositionRequest,
    ClosePositionResponse,
    OrderCancelResponse,
    OrderDTO,
    PnlAnalysisResponse,
    PositionDTO,
    TradeEventDTO,
)

router = APIRouter(tags=["trading"], dependencies=[Depends(require_auth)])


@router.get("/api/account", response_model=AccountSnapshotDTO)
async def account(
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> AccountSnapshotDTO:
    """账户余额。"""
    try:
        data = await _service.get_account_snapshot(runtime, selected)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return AccountSnapshotDTO.model_validate(data)


@router.get("/api/accounts", response_model=list[AccountSummaryDTO])
async def accounts(runtime: Any = Depends(get_trading_runtime)) -> list[AccountSummaryDTO]:
    """已加载的交易所账户。"""
    rows = _service.list_accounts(runtime)
    return [AccountSummaryDTO.model_validate(row) for row in rows]


@router.get("/api/positions", response_model=list[PositionDTO])
async def positions(
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> list[PositionDTO]:
    """当前持仓。"""
    try:
        rows = await _service.list_positions(runtime, selected)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return [PositionDTO.model_validate(row) for row in rows]


@router.get("/api/orders", response_model=list[OrderDTO])
async def orders(
    limit: int = Query(default=100, ge=1, le=1000),
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> list[OrderDTO]:
    """订单列表。"""
    try:
        rows = await _service.list_orders(runtime, selected, limit=limit)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return [OrderDTO.model_validate(row) for row in rows]


@router.get("/api/analysis/pnl", response_model=PnlAnalysisResponse)
async def pnl_analysis(
    days: int = Query(default=30, ge=1, le=365),
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> PnlAnalysisResponse:
    """盈亏分析（按账户）。"""
    try:
        data = await _service.get_pnl_analysis(runtime, selected, days)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return PnlAnalysisResponse.model_validate(data)


@router.get("/api/events", response_model=list[TradeEventDTO])
async def trade_events(
    limit: int = Query(default=100, ge=1, le=1000),
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> list[TradeEventDTO]:
    """策略执行与关键交易事件。"""
    try:
        rows = await _service.list_events(runtime, selected, limit=limit)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return [TradeEventDTO.model_validate(row) for row in rows]


@router.post("/api/orders/{local_order_id}/cancel", response_model=OrderCancelResponse)
async def cancel_order(
    local_order_id: str,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> OrderCancelResponse:
    """撤销订单。"""
    try:
        data = await _service.cancel_order(runtime, selected, local_order_id)
    except AppError:
        raise
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except Exception as exc:
        raise BadRequestError(str(exc)) from exc
    return OrderCancelResponse.model_validate(data)


@router.post("/api/positions/close", response_model=ClosePositionResponse)
async def close_position(
    body: ClosePositionRequest,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> ClosePositionResponse:
    """手动平仓。"""
    try:
        data = await _service.close_position(runtime, selected, body.model_dump())
    except AppError:
        raise
    except Exception as exc:
        raise BadRequestError(str(exc)) from exc
    return ClosePositionResponse.model_validate(data)


__all__ = ["router"]
