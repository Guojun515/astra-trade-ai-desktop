"""模型服务模块 API 路由：模型供应商管理与连通测试（标准静态 APIRouter）。"""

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
    AIProviderDTO,
    AIProviderTestResponse,
    AIProviderWriteRequest,
)

router = APIRouter(prefix="/api/ai/providers", tags=["llm"], dependencies=[Depends(require_auth)])


@router.get("", response_model=list[AIProviderDTO])
async def list_ai_providers() -> list[AIProviderDTO]:
    """列出模型供应商（不返回明文 Key）。"""
    rows = await _service.list_ai_providers()
    return [AIProviderDTO.model_validate(row) for row in rows]


@router.post("", response_model=AIProviderDTO)
async def save_ai_provider(
    body: AIProviderWriteRequest,
    request: Request,
) -> AIProviderDTO:
    """创建或更新模型供应商。"""
    try:
        payload = await _service.save_ai_provider(body.model_dump(exclude_unset=True))
    except (KeyError, _service.LlmConfigNotFoundError) as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    await reload_llm_runtimes_from_request(request)
    return AIProviderDTO.model_validate(payload)


@router.put("/{provider_id}", response_model=AIProviderDTO)
async def update_ai_provider(
    provider_id: str,
    body: AIProviderWriteRequest,
    request: Request,
) -> AIProviderDTO:
    """更新指定模型供应商。"""
    data = body.model_dump(exclude_unset=True)
    data["provider_id"] = provider_id
    try:
        payload = await _service.save_ai_provider(data)
    except (KeyError, _service.LlmConfigNotFoundError) as exc:
        raise NotFoundError(str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    await reload_llm_runtimes_from_request(request)
    return AIProviderDTO.model_validate(payload)


@router.delete("/{provider_id}", response_model=OkResponse)
async def delete_ai_provider(provider_id: str, request: Request) -> OkResponse:
    """删除指定供应商及其下属模型与任务绑定。"""
    try:
        await _service.delete_ai_provider(provider_id)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    await reload_llm_runtimes_from_request(request)
    return OkResponse(ok=True)


@router.post("/{provider_id}/test", response_model=AIProviderTestResponse)
async def test_ai_provider(provider_id: str) -> AIProviderTestResponse:
    """逐个模型发一次最小请求，汇总整个供应商的连通情况。"""
    try:
        payload = await _service.test_ai_provider(provider_id)
    except (_service.LlmConfigNotFoundError, KeyError) as exc:
        raise NotFoundError(str(exc)) from exc
    return AIProviderTestResponse.model_validate(payload)


__all__ = ["router"]
