"""行情模块 API 路由：衍生品情绪指标（标准静态 APIRouter）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from astra_trade.backend.infra.http import require_auth
from astra_trade.backend.modules.market import service as _market_service
from astra_trade.backend.modules.market.api.dependencies import get_worker_runtime
from astra_trade.backend.modules.market.models.dto import MarketDerivativesResponse

router = APIRouter(prefix="/api/market", tags=["market"], dependencies=[Depends(require_auth)])


@router.get("/derivatives", response_model=MarketDerivativesResponse)
async def market_derivatives(
    symbol: str = Query(default="BTC-USDT"),
    metric: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=2000),
    runtime: Any = Depends(get_worker_runtime),
) -> MarketDerivativesResponse:
    """查询衍生品情绪指标与历史曲线。"""
    res = await _market_service.market_derivatives(
        runtime, symbol=symbol, metric=metric, limit=limit
    )
    return MarketDerivativesResponse.model_validate(dict(res))


__all__ = ["router"]
