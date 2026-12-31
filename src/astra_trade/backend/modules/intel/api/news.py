"""舆情模块 API 路由：新闻摘要与详情（标准静态 APIRouter）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from astra_trade.backend.infra.http import require_auth
from astra_trade.backend.modules.intel.api.dependencies import get_intel_runtime
from astra_trade.backend.modules.intel.models.dto import (
    IntelNewsDetailResponse,
    IntelNewsListResponse,
)

router = APIRouter(prefix="/api/intel/news", tags=["intel"], dependencies=[Depends(require_auth)])


@router.get("", response_model=IntelNewsListResponse)
async def intel_news(
    symbol: str | None = Query(default=None),
    since_hours: int = Query(default=24, ge=1, le=720),
    min_importance: int = Query(default=0, ge=0, le=5),
    limit: int = Query(default=30, ge=1, le=100),
    intel: Any = Depends(get_intel_runtime),
) -> IntelNewsListResponse:
    """查询轻量新闻摘要列表。"""
    if intel is None:
        return IntelNewsListResponse(available=False, items=[])
    try:
        res = await intel.get_news(
            symbol=symbol,
            since_hours=since_hours,
            min_importance=min_importance,
            limit=limit,
        )
    except Exception:
        return IntelNewsListResponse(available=False, items=[])
    if not isinstance(res, dict):
        return IntelNewsListResponse(available=False, items=[])
    return IntelNewsListResponse.model_validate({"available": True, **res})


@router.get("/{item_id}", response_model=IntelNewsDetailResponse)
async def intel_news_detail(
    item_id: str,
    intel: Any = Depends(get_intel_runtime),
) -> IntelNewsDetailResponse:
    """查询单条新闻详情。"""
    if intel is None:
        return IntelNewsDetailResponse.model_validate({"error": "舆情服务不可用"})
    try:
        res = await intel.get_news_detail(item_id)
    except Exception as exc:
        return IntelNewsDetailResponse.model_validate({"error": str(exc)})
    payload = dict(res) if isinstance(res, dict) else {"error": "invalid_response"}
    return IntelNewsDetailResponse.model_validate(payload)


__all__ = ["router"]
