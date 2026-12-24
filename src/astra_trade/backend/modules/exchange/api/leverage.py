"""交易所模块 API 路由：账户 × 合约杠杆配置与下发同步。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.exchange import service as _service


def build_leverage_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建账户杠杆配置与同步路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    @router.get(
        "/api/exchange-accounts/{account_id}/leverages",
        dependencies=[Depends(require_token)],
    )
    async def exchange_leverages(account_id: int, refresh: bool = False) -> Any:
        """账户-合约杠杆配置；``refresh`` 为真时回读交易所实际值。"""
        if ctx.list_leverage is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入杠杆查询回调")
        selected = await _service.account_key(account_id)
        try:
            return await ctx.list_leverage(selected, refresh)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.put(
        "/api/exchange-accounts/{account_id}/leverages",
        dependencies=[Depends(require_token)],
    )
    async def save_exchange_leverages(account_id: int, body: dict[str, Any] = Body(...)) -> Any:
        """保存期望杠杆；只落库，不下发交易所。"""
        if ctx.save_leverage is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入杠杆保存回调")
        selected = await _service.account_key(account_id)
        try:
            return await ctx.save_leverage(selected, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post(
        "/api/exchange-accounts/{account_id}/leverages/sync",
        dependencies=[Depends(require_token)],
    )
    async def sync_exchange_leverages(account_id: int, body: dict[str, Any] = Body(...)) -> Any:
        """保存并下发杠杆到交易所；逐合约返回结果，耗时较长。"""
        if ctx.sync_leverage is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入杠杆同步回调")
        selected = await _service.account_key(account_id)
        try:
            return await ctx.sync_leverage(selected, body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
