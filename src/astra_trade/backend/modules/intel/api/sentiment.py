"""舆情模块 API 路由：舆情快照与情绪指标历史。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Query

from astra_trade.backend.infra.context import GatewayContext


def build_sentiment_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建舆情快照与情绪指标路由。"""
    router = APIRouter()
    intel = ctx.intel_runtime
    require_token = ctx.require_token

    @router.get("/api/intel/snapshot", dependencies=[Depends(require_token)])
    async def intel_snapshot(symbols: str = Query(default="BTC-USDT")) -> dict[str, Any]:
        """查询舆情快照；Intel 未启用或不可用时优雅降级返回空结果。"""
        if intel is None:
            return {"available": False, "items": {}}
        try:
            sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
            items: dict[str, Any] = {}
            for sym in sym_list:
                items[sym] = await intel.get_sentiment_snapshot(sym)
        except Exception:
            return {"available": False, "items": {}}
        return {"available": True, "items": items}

    @router.get("/api/intel/history", dependencies=[Depends(require_token)])
    async def intel_history(
        symbol: str = Query(default="MARKET"),
        metric: str = Query(default="fng"),
        window: str = Query(default="7d"),
    ) -> dict[str, Any]:
        """查询情绪指标序列。"""
        if intel is None:
            return {"available": False, "items": []}
        try:
            res = await intel.get_sentiment_history(symbol, metric, window)
        except Exception:
            return {"available": False, "items": []}
        return (
            {"available": True, **res}
            if isinstance(res, dict)
            else {"available": False, "items": []}
        )

    return router
