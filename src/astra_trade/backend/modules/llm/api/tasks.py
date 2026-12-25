"""模型服务模块 API 路由：任务模型绑定。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.llm import service as _service

from .utils import reload_llm_runtimes


def build_tasks_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建任务模型绑定路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    @router.get("/api/ai/tasks", dependencies=[Depends(require_token)])
    async def list_ai_tasks() -> list[dict[str, Any]]:
        """列出固定任务清单及其绑定模型。"""
        return await _service.list_ai_tasks()

    @router.put("/api/ai/tasks/{task}", dependencies=[Depends(require_token)])
    async def bind_ai_task(task: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """绑定任务到模型；``model_id`` 为空时解除绑定。"""
        try:
            binding = await _service.bind_ai_task(task, body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        await reload_llm_runtimes(ctx)
        return binding

    return router
