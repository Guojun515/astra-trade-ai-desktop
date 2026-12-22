"""系统模块 API 路由：存活探测。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, FastAPI

from astra_trade import __version__
from astra_trade.backend.infra.context import GatewayContext


def build_health_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建存活探测路由。"""
    router = APIRouter()

    @router.get("/api/health")
    async def health() -> dict[str, Any]:
        """存活探测接口，不需要令牌。"""
        return {
            "status": "ok",
            "role": "backend",
            "version": __version__,
        }

    return router
