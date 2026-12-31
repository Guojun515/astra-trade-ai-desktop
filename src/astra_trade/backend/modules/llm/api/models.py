"""模型服务模块 API 路由：模型配置与连通测试。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.llm import service as _service

from .utils import reload_llm_runtimes


def build_models_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建模型配置路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    @router.get("/api/ai/models", dependencies=[Depends(require_token)])
    async def list_ai_models(provider_id: str | None = None) -> list[dict[str, Any]]:
        """列出模型；可按供应商过滤。"""
        return await _service.list_ai_models(provider_id=provider_id)

    @router.post("/api/ai/models", dependencies=[Depends(require_token)])
    async def save_ai_model(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """创建或更新模型。"""
        try:
            payload = await _service.save_ai_model(body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await reload_llm_runtimes(ctx)
        return payload

    @router.put("/api/ai/models/{model_id}", dependencies=[Depends(require_token)])
    async def update_ai_model(model_id: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """更新指定模型。"""
        return await save_ai_model({**body, "model_id": model_id})

    @router.post(
        "/api/ai/models/{model_id}/test",
        dependencies=[Depends(require_token)],
    )
    async def test_ai_model(model_id: str) -> dict[str, Any]:
        """用该模型发一次最小请求，验证「供应商 + 模型」组合是否可用。"""
        try:
            return await _service.test_ai_model(model_id)
        except (_service.LlmConfigNotFoundError, KeyError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post(
        "/api/ai/models/{model_id}/default",
        dependencies=[Depends(require_token)],
    )
    async def default_ai_model(model_id: str) -> dict[str, Any]:
        """设置默认模型。"""
        try:
            payload = await _service.set_default_ai_model(model_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await reload_llm_runtimes(ctx)
        return payload

    @router.delete(
        "/api/ai/models/{model_id}",
        dependencies=[Depends(require_token)],
    )
    async def delete_ai_model(model_id: str) -> dict[str, Any]:
        """删除指定模型及其任务绑定。"""
        try:
            await _service.delete_ai_model(model_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await reload_llm_runtimes(ctx)
        return {"ok": True}

    return router
