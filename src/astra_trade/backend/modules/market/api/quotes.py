"""行情模块 API 路由：合约规格与行情 K 线查询。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.exchange import service as _exchange_service
from astra_trade.backend.modules.market import service as _market_service

from .utils import require_runtime


def build_quotes_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建合约规格与行情查询路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    @router.get("/api/market/{symbol}/contract", dependencies=[Depends(require_token)])
    async def market_contract(symbol: str, account_id: int | None = None) -> Any:
        """交易所合约规格（按账户）。"""
        account = await _exchange_service.account_key(account_id)
        try:
            return await _market_service.market_contract(
                require_runtime(ctx), symbol=symbol, account=account
            )
        except _market_service.MarketDataError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/market/{symbol}", dependencies=[Depends(require_token)])
    async def market(
        symbol: str,
        timeframe: str = Query(default="1h"),
        limit: int = Query(default=200, ge=1, le=1000),
        account_id: int | None = None,
    ) -> Any:
        """行情与 K 线（按账户）。"""
        account = await _exchange_service.account_key(account_id)
        try:
            return await _market_service.market_data(
                require_runtime(ctx),
                symbol=symbol,
                timeframe=timeframe,
                limit=limit,
                account=account,
            )
        except _market_service.MarketDataError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return router
