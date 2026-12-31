"""行情模块 API 路由：合约规格与行情 K 线查询（标准静态 APIRouter）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from astra_trade.backend.infra.http import ExchangeError, NotFoundError, require_auth
from astra_trade.backend.modules.exchange import service as _exchange_service
from astra_trade.backend.modules.market import service as _market_service
from astra_trade.backend.modules.market.api.dependencies import get_worker_runtime
from astra_trade.backend.modules.market.models.dto import (
    MarketContractDTO,
    MarketQuoteResponse,
)

router = APIRouter(prefix="/api/market", tags=["market"], dependencies=[Depends(require_auth)])


@router.get("/{symbol}/contract", response_model=MarketContractDTO)
async def market_contract(
    symbol: str,
    account_id: int | None = None,
    runtime: Any = Depends(get_worker_runtime),
) -> MarketContractDTO:
    """交易所合约规格（按账户）。"""
    account = await _exchange_service.account_key(account_id)
    try:
        data = await _market_service.market_contract(runtime, symbol=symbol, account=account)
    except _market_service.MarketDataError as exc:
        raise ExchangeError(str(exc)) from exc
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return MarketContractDTO.model_validate(data)


@router.get("/{symbol}", response_model=MarketQuoteResponse)
async def market(
    symbol: str,
    timeframe: str = Query(default="1h"),
    limit: int = Query(default=200, ge=1, le=1000),
    account_id: int | None = None,
    runtime: Any = Depends(get_worker_runtime),
) -> MarketQuoteResponse:
    """行情与 K 线（按账户）。"""
    account = await _exchange_service.account_key(account_id)
    try:
        data = await _market_service.market_data(
            runtime,
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
            account=account,
        )
    except _market_service.MarketDataError as exc:
        raise ExchangeError(str(exc)) from exc
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return MarketQuoteResponse.model_validate(data)


__all__ = ["router"]
