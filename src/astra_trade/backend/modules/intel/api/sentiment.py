"""舆情模块 API 路由：舆情快照与情绪指标历史（标准静态 APIRouter）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from astra_trade.backend.infra.http import require_auth
from astra_trade.backend.modules.intel.api.dependencies import get_intel_runtime
from astra_trade.backend.modules.intel.models.dto import (
    IntelHistoryResponse,
    IntelSnapshotResponse,
)

router = APIRouter(prefix="/api/intel", tags=["intel"], dependencies=[Depends(require_auth)])


@router.get("/snapshot", response_model=IntelSnapshotResponse)
async def intel_snapshot(
    symbols: str = Query(default="BTC-USDT"),
    intel: Any = Depends(get_intel_runtime),
) -> IntelSnapshotResponse:
    """查询舆情快照；Intel 未启用或不可用时优雅降级返回空结果。"""
    if intel is None:
        return IntelSnapshotResponse(available=False, items={})
    try:
        sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
        items: dict[str, Any] = {}
        for sym in sym_list:
            items[sym] = await intel.get_sentiment_snapshot(sym)
    except Exception:
        return IntelSnapshotResponse(available=False, items={})
    return IntelSnapshotResponse(available=True, items=items)


@router.get("/history", response_model=IntelHistoryResponse)
async def intel_history(
    symbol: str = Query(default="MARKET"),
    metric: str = Query(default="fng"),
    window: str = Query(default="7d"),
    intel: Any = Depends(get_intel_runtime),
) -> IntelHistoryResponse:
    """查询情绪指标序列。"""
    if intel is None:
        return IntelHistoryResponse(available=False, items=[])
    try:
        res = await intel.get_sentiment_history(symbol, metric, window)
    except Exception:
        return IntelHistoryResponse(available=False, items=[])
    if not isinstance(res, dict):
        return IntelHistoryResponse(available=False, items=[])
    return IntelHistoryResponse.model_validate({"available": True, **res})


__all__ = ["router"]
