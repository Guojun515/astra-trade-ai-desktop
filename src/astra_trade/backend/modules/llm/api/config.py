"""模型服务模块 API 路由：Agent 配置。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.llm import service as _service

from .utils import reload_agent


def build_config_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建 Agent 配置路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    @router.get("/api/ai/config", dependencies=[Depends(require_token)])
    async def get_agent_config() -> dict[str, Any]:
        """读取 Agent 配置。"""
        return await _service.get_agent_config()

    @router.put("/api/ai/config", dependencies=[Depends(require_token)])
    async def update_agent_config(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """更新 Agent 配置。"""
        saved = await _service.update_agent_config(body)
        await reload_agent(ctx)
        return saved

    return router
