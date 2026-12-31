"""行情模块 API 路由：批量行情快照（标准静态 APIRouter）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from astra_trade.backend.infra.http import (
    BadRequestError,
    ExchangeError,
    NotFoundError,
    require_auth,
)
from astra_trade.backend.modules.exchange import service as _exchange_service
from astra_trade.backend.modules.market import service as _market_service
from astra_trade.backend.modules.market.api.dependencies import get_worker_runtime
from astra_trade.backend.modules.market.models.dto import MarketTickersResponse

router = APIRouter(prefix="/api/market", tags=["market"], dependencies=[Depends(require_auth)])


@router.get("/tickers", response_model=MarketTickersResponse)
async def market_tickers(
    symbols: str = Query(default=""),
    account_id: int | None = None,
    runtime: Any = Depends(get_worker_runtime),
) -> MarketTickersResponse:
    """批量行情快照。"""
    wanted = [item.strip().upper() for item in symbols.split(",") if item.strip()]
    if not wanted:
        raise BadRequestError("symbols 不能为空")
    account = await _exchange_service.account_key(account_id)
    try:
        snapshot = await _market_service.market_tickers(runtime, wanted=wanted, account=account)
    except _market_service.MarketDataError as exc:
        raise ExchangeError(str(exc)) from exc
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return MarketTickersResponse(tickers=snapshot)


__all__ = ["router"]
