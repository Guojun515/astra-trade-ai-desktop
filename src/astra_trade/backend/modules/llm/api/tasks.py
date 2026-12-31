"""模型服务模块 API 路由：任务模型绑定（标准静态 APIRouter）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from astra_trade.backend.infra.http import BadRequestError, NotFoundError, require_auth
from astra_trade.backend.modules.llm import service as _service
from astra_trade.backend.modules.llm.api.dependencies import reload_llm_runtimes_from_request
from astra_trade.backend.modules.llm.models.dto import (
    AITaskBindRequest,
    AITaskBindResponse,
    AITaskDTO,
)

router = APIRouter(prefix="/api/ai/tasks", tags=["llm"], dependencies=[Depends(require_auth)])


@router.get("", response_model=list[AITaskDTO])
async def list_ai_tasks() -> list[AITaskDTO]:
    """列出固定任务清单及其绑定模型。"""
    rows = await _service.list_ai_tasks()
    return [AITaskDTO.model_validate(row) for row in rows]


@router.put("/{task}", response_model=AITaskBindResponse)
async def bind_ai_task(
    task: str,
    body: AITaskBindRequest,
    request: Request,
) -> AITaskBindResponse:
    """绑定任务到模型；``model_id`` 为空时解除绑定。"""
    try:
        binding = await _service.bind_ai_task(task, body.model_dump())
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    await reload_llm_runtimes_from_request(request)
    return AITaskBindResponse.model_validate(binding)


__all__ = ["router"]
