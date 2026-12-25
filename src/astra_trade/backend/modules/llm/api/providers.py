"""模型服务模块 API 路由：模型供应商管理与连通测试。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.llm import service as _service

from .utils import reload_llm_runtimes


def build_providers_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建模型供应商路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    @router.get("/api/ai/providers", dependencies=[Depends(require_token)])
    async def list_ai_providers() -> list[dict[str, Any]]:
        """列出模型供应商（不返回明文 Key）。"""
        return await _service.list_ai_providers()

    @router.post("/api/ai/providers", dependencies=[Depends(require_token)])
    async def save_ai_provider(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """创建或更新模型供应商。"""
        try:
            payload = await _service.save_ai_provider(body)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await reload_llm_runtimes(ctx)
        return payload

    @router.put("/api/ai/providers/{provider_id}", dependencies=[Depends(require_token)])
    async def update_ai_provider(
        provider_id: str, body: dict[str, Any] = Body(...)
    ) -> dict[str, Any]:
        """更新指定模型供应商。"""
        return await save_ai_provider({**body, "provider_id": provider_id})

    @router.delete(
        "/api/ai/providers/{provider_id}",
        dependencies=[Depends(require_token)],
    )
    async def delete_ai_provider(provider_id: str) -> dict[str, Any]:
        """删除指定供应商及其下属模型与任务绑定。"""
        try:
            await _service.delete_ai_provider(provider_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await reload_llm_runtimes(ctx)
        return {"ok": True}

    @router.post(
        "/api/ai/providers/{provider_id}/test",
        dependencies=[Depends(require_token)],
    )
    async def test_ai_provider(provider_id: str) -> dict[str, Any]:
        """逐个模型发一次最小请求，汇总整个供应商的连通情况。"""
        try:
            return await _service.test_ai_provider(provider_id)
        except (_service.LlmConfigNotFoundError, KeyError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return router
