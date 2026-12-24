"""行情模块 API 路由：批量行情快照。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.exchange import service as _exchange_service
from astra_trade.backend.modules.market import service as _market_service

from .utils import require_runtime


def build_tickers_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建批量行情快照路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    @router.get("/api/market/tickers", dependencies=[Depends(require_token)])
    async def market_tickers(
        symbols: str = Query(default=""),
        account_id: int | None = None,
    ) -> Any:
        """批量行情快照。

        Args:
            symbols: 逗号分隔的合约代码。
            account_id: 账户主键；为空时使用交易主账户行情。
        """
        wanted = [item.strip().upper() for item in symbols.split(",") if item.strip()]
        if not wanted:
            raise HTTPException(status_code=400, detail="symbols 不能为空")
        account = await _exchange_service.account_key(account_id)
        try:
            snapshot = await _market_service.market_tickers(
                require_runtime(ctx), wanted=wanted, account=account
            )
        except _market_service.MarketDataError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"tickers": snapshot}

    return router
