"""模型服务模块 API 路由：Token 统计与模型调用日志。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.llm import service as _service


def build_logs_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建 Token 统计与模型调用日志路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    @router.get("/api/ai/token-stats", dependencies=[Depends(require_token)])
    async def ai_token_stats() -> dict[str, Any]:
        """Token 总计、模型、日、月聚合。"""
        summary = ctx.agent_token_summary
        if summary is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入 Agent 查询服务")
        return await summary()

    @router.get("/api/ai/logs", dependencies=[Depends(require_token)])
    async def ai_logs(
        model_id: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        """查看全局或指定模型的逐次调用日志，包含完整入参与结果。"""
        loader = ctx.agent_model_calls
        if loader is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入 Agent 查询服务")
        return await loader(model_id, limit)

    @router.get("/api/ai/models/{model_id}/logs", dependencies=[Depends(require_token)])
    async def ai_model_logs(
        model_id: str,
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:
        """查看模型逐次调用日志，包含完整入参与结果。"""
        try:
            await _service.ensure_ai_model_exists(model_id)
        except _service.LlmConfigNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        loader = ctx.agent_model_calls
        if loader is None:
            raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入 Agent 查询服务")
        return await loader(model_id, limit)

    return router
