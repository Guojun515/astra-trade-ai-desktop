"""舆情模块 API 路由：新闻摘要与详情。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Query

from astra_trade.backend.infra.context import GatewayContext


def build_news_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建舆情新闻路由。"""
    router = APIRouter()
    intel = ctx.intel_runtime
    require_token = ctx.require_token

    @router.get("/api/intel/news", dependencies=[Depends(require_token)])
    async def intel_news(
        symbol: str | None = Query(default=None),
        since_hours: int = Query(default=24, ge=1, le=720),
        min_importance: int = Query(default=0, ge=0, le=5),
        limit: int = Query(default=30, ge=1, le=100),
    ) -> dict[str, Any]:
        """查询轻量新闻摘要列表。"""
        if intel is None:
            return {"available": False, "items": []}
        try:
            res = await intel.get_news(
                symbol=symbol,
                since_hours=since_hours,
                min_importance=min_importance,
                limit=limit,
            )
        except Exception:
            return {"available": False, "items": []}
        return (
            {"available": True, **res}
            if isinstance(res, dict)
            else {"available": False, "items": []}
        )

    @router.get("/api/intel/news/{item_id}", dependencies=[Depends(require_token)])
    async def intel_news_detail(item_id: str) -> dict[str, Any]:
        """查询单条新闻详情。"""
        if intel is None:
            return {"error": "舆情服务不可用"}
        try:
            res = await intel.get_news_detail(item_id)
        except Exception as exc:
            return {"error": str(exc)}
        return dict(res) if isinstance(res, dict) else {"error": "invalid_response"}

    return router
