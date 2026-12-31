"""交易模块 API 路由：账户、持仓、订单、盈亏分析与事件。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from astra_trade.backend.infra.http import BadRequestError, NotFoundError, require_auth
from astra_trade.backend.modules.trading import service as _service
from astra_trade.backend.modules.trading.api.dependencies import (
    get_trading_runtime,
    resolve_account_key,
)
from astra_trade.backend.modules.trading.models.dto import ClosePositionRequest

router = APIRouter(tags=["trading"], dependencies=[Depends(require_auth)])


@router.get("/api/account")
async def account(
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> Any:
    """账户余额。"""
    try:
        return await _service.get_account_snapshot(runtime, selected)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc


@router.get("/api/accounts")
async def accounts(runtime: Any = Depends(get_trading_runtime)) -> Any:
    """已加载的交易所账户。"""
    return _service.list_accounts(runtime)


@router.get("/api/positions")
async def positions(
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> Any:
    """当前持仓。"""
    try:
        return await _service.list_positions(runtime, selected)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc


@router.get("/api/orders")
async def orders(
    limit: int = Query(default=100, ge=1, le=1000),
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> Any:
    """订单列表。"""
    try:
        return await _service.list_orders(runtime, selected, limit=limit)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc


@router.get("/api/analysis/pnl")
async def pnl_analysis(
    days: int = Query(default=30, ge=1, le=365),
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> Any:
    """盈亏分析（按账户）。"""
    try:
        return await _service.get_pnl_analysis(runtime, selected, days)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc


@router.get("/api/events")
async def trade_events(
    limit: int = Query(default=100, ge=1, le=1000),
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> Any:
    """策略执行与关键交易事件。"""
    try:
        return await _service.list_events(runtime, selected, limit=limit)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc


@router.post("/api/orders/{local_order_id}/cancel")
async def cancel_order(
    local_order_id: str,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> Any:
    """撤销订单。"""
    try:
        return await _service.cancel_order(runtime, selected, local_order_id)
    except HTTPException:
        raise
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except Exception as exc:
        raise BadRequestError(str(exc)) from exc


@router.post("/api/positions/close")
async def close_position(
    body: ClosePositionRequest,
    runtime: Any = Depends(get_trading_runtime),
    selected: str | None = Depends(resolve_account_key),
) -> Any:
    """手动平仓。"""
    try:
        return await _service.close_position(runtime, selected, body.model_dump())
    except HTTPException:
        raise
    except Exception as exc:
        raise BadRequestError(str(exc)) from exc


__all__ = ["router"]
