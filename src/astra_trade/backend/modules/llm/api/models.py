"""模型服务模块 API 路由：模型配置与连通测试（标准静态 APIRouter）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from astra_trade.backend.infra.http import (
    BadRequestError,
    NotFoundError,
    OkResponse,
    require_auth,
)
from astra_trade.backend.modules.llm import service as _service
from astra_trade.backend.modules.llm.api.dependencies import reload_llm_runtimes_from_request
from astra_trade.backend.modules.llm.models.dto import (
    AIModelDTO,
    AIModelTestResponse,
    AIModelWriteRequest,
)

router = APIRouter(prefix="/api/ai/models", tags=["llm"], dependencies=[Depends(require_auth)])


@router.get("", response_model=list[AIModelDTO])
async def list_ai_models(provider_id: str | None = None) -> list[AIModelDTO]:
    """列出模型；可按供应商过滤。"""
    rows = await _service.list_ai_models(provider_id=provider_id)
    return [AIModelDTO.model_validate(row) for row in rows]


@router.post("", response_model=AIModelDTO)
async def save_ai_model(
    body: AIModelWriteRequest,
    request: Request,
) -> AIModelDTO:
    """创建或更新模型。"""
    try:
        payload = await _service.save_ai_model(body.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    await reload_llm_runtimes_from_request(request)
    return AIModelDTO.model_validate(payload)


@router.put("/{model_id}", response_model=AIModelDTO)
async def update_ai_model(
    model_id: str,
    body: AIModelWriteRequest,
    request: Request,
) -> AIModelDTO:
    """更新指定模型。"""
    data = body.model_dump(exclude_unset=True)
    data["model_id"] = model_id
    try:
        payload = await _service.save_ai_model(data)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    await reload_llm_runtimes_from_request(request)
    return AIModelDTO.model_validate(payload)


@router.post("/{model_id}/test", response_model=AIModelTestResponse)
async def test_ai_model(model_id: str) -> AIModelTestResponse:
    """用该模型发一次最小请求，验证「供应商 + 模型」组合是否可用。"""
    try:
        payload = await _service.test_ai_model(model_id)
    except (_service.LlmConfigNotFoundError, KeyError) as exc:
        raise NotFoundError(str(exc)) from exc
    return AIModelTestResponse.model_validate(payload)


@router.post("/{model_id}/default", response_model=AIModelDTO)
async def default_ai_model(model_id: str, request: Request) -> AIModelDTO:
    """设置默认模型。"""
    try:
        payload = await _service.set_default_ai_model(model_id)
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    await reload_llm_runtimes_from_request(request)
    return AIModelDTO.model_validate(payload)


@router.delete("/{model_id}", response_model=OkResponse)
async def delete_ai_model(model_id: str, request: Request) -> OkResponse:
    """删除指定模型及其任务绑定。"""
    try:
        await _service.delete_ai_model(model_id)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    await reload_llm_runtimes_from_request(request)
    return OkResponse(ok=True)


__all__ = ["router"]
