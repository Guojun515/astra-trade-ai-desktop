"""行情模块 API 路由：衍生品情绪指标。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.market import service as _market_service

from .utils import require_runtime


def build_derivatives_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建衍生品情绪指标路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    @router.get("/api/market/derivatives", dependencies=[Depends(require_token)])
    async def market_derivatives(
        symbol: str = Query(default="BTC-USDT"),
        metric: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=2000),
    ) -> dict[str, Any]:
        """查询衍生品情绪指标与历史曲线。"""
        res = await _market_service.market_derivatives(
            require_runtime(ctx), symbol=symbol, metric=metric, limit=limit
        )
        return dict(res)

    return router
