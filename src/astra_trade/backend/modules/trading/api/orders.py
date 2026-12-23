"""交易模块 API 路由：账户、持仓、订单、盈亏分析与事件。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.exchange import service as _exchange_service
from astra_trade.backend.modules.trading import service as _service


def build_orders_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建账户、持仓、订单、盈亏分析与事件路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    def runtime() -> Any:
        """读取交易运行时；未注入时返回 503。"""
        if ctx.worker_runtime is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入交易运行时")
        return ctx.worker_runtime

    async def account_key(account_id: int | None) -> str | None:
        """把账户主键解析为运行时键。"""
        return await _exchange_service.account_key(account_id)

    @router.get("/api/account", dependencies=[Depends(require_token)])
    async def account(account_id: int | None = None) -> Any:
        """账户余额。"""
        selected = await account_key(account_id)
        try:
            return await _service.get_account_snapshot(runtime(), selected)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/accounts", dependencies=[Depends(require_token)])
    async def accounts() -> Any:
        """已加载的交易所账户。"""
        return _service.list_accounts(runtime())

    @router.get("/api/positions", dependencies=[Depends(require_token)])
    async def positions(account_id: int | None = None) -> Any:
        """当前持仓。"""
        selected = await account_key(account_id)
        try:
            return await _service.list_positions(runtime(), selected)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/orders", dependencies=[Depends(require_token)])
    async def orders(
        limit: int = Query(default=100, ge=1, le=1000),
        account_id: int | None = None,
    ) -> Any:
        """订单列表。"""
        selected = await account_key(account_id)
        try:
            return await _service.list_orders(runtime(), selected, limit=limit)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/analysis/pnl", dependencies=[Depends(require_token)])
    async def pnl_analysis(
        days: int = Query(default=30, ge=1, le=365),
        account_id: int | None = None,
    ) -> Any:
        """盈亏分析（按账户）。"""
        selected = await account_key(account_id)
        try:
            return await _service.get_pnl_analysis(runtime(), selected, days)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/events", dependencies=[Depends(require_token)])
    async def trade_events(
        limit: int = Query(default=100, ge=1, le=1000),
        account_id: int | None = None,
    ) -> Any:
        """策略执行与关键交易事件。"""
        selected = await account_key(account_id)
        try:
            return await _service.list_events(runtime(), selected, limit=limit)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/orders/{local_order_id}/cancel", dependencies=[Depends(require_token)])
    async def cancel_order(local_order_id: str, account_id: int | None = None) -> Any:
        """撤销订单。"""
        selected = await account_key(account_id)
        try:
            return await _service.cancel_order(runtime(), selected, local_order_id)
        except HTTPException:
            raise
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/positions/close", dependencies=[Depends(require_token)])
    async def close_position(
        body: dict[str, Any] = Body(...),
        account_id: int | None = None,
    ) -> Any:
        """手动平仓。"""
        selected = await account_key(account_id)
        try:
            return await _service.close_position(runtime(), selected, body)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
