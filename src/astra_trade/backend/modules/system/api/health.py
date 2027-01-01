"""系统模块 API 路由：存活探测。"""

from __future__ import annotations

from fastapi import APIRouter

from astra_trade import __version__
from astra_trade.backend.modules.system.models.dto import HealthResponse

router = APIRouter(tags=["system"])


@router.get("/api/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """存活探测接口，不需要令牌。"""
    return HealthResponse(status="ok", role="backend", version=__version__)


__all__ = ["router"]
