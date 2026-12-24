"""舆情模块 API 路由：数据源配置。"""

from __future__ import annotations

import contextlib
from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.intel import service as _service


def build_sources_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建舆情数据源配置路由。"""
    router = APIRouter()
    intel = ctx.intel_runtime
    require_token = ctx.require_token

    @router.get("/api/intel/sources", dependencies=[Depends(require_token)])
    async def list_intel_sources() -> list[dict[str, Any]]:
        """列出舆情数据源配置（API Key 仅返回脱敏掩码）。"""
        return await _service.list_sentiment_sources()

    @router.put("/api/intel/sources/{source_id}", dependencies=[Depends(require_token)])
    async def save_intel_source(
        source_id: str, body: dict[str, Any] = Body(default_factory=dict)
    ) -> dict[str, Any]:
        """更新舆情数据源配置并通知舆情运行时重载。"""
        updated = await _service.save_sentiment_source(source_id, body)
        with contextlib.suppress(Exception):
            if intel is not None:
                await intel.reload()
        return updated

    return router
