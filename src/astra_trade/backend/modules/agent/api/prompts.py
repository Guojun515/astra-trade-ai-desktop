"""Agent 提示词管理网关路由（标准静态 APIRouter）。"""

from __future__ import annotations

from contextlib import suppress

from fastapi import APIRouter, Body, Depends, Request

from astra_trade.backend.infra.http import BadRequestError, require_auth
from astra_trade.backend.modules.agent.models.dto import (
    AgentPromptPreviewRequest,
    AgentPromptPreviewResponse,
    AgentPromptResetResponse,
    AgentPromptSaveResponse,
    AgentPromptSectionDTO,
    AgentPromptWriteRequest,
)
from astra_trade.backend.modules.agent.prompts import (
    PromptValidationError,
    list_prompt_sections,
    preview_prompt,
    reset_prompt_override,
    save_prompt_override,
)

router = APIRouter(
    prefix="/api/agent/prompts", tags=["agent"], dependencies=[Depends(require_auth)]
)


async def _reload_prompts(request: Request) -> None:
    """提示词覆盖变更后刷新运行时与提示词中心（失败不影响保存结果）。"""
    with suppress(Exception):
        agent = getattr(request.app.state, "agent_runtime", None)
        if agent is not None and hasattr(agent, "reload"):
            await agent.reload()
    with suppress(Exception):
        provider = getattr(request.app.state, "prompt_provider", None)
        if provider is not None:
            await provider.refresh_overrides()


@router.get("", response_model=list[AgentPromptSectionDTO])
async def list_agent_prompts() -> list[AgentPromptSectionDTO]:
    """列出全部内置提示词片段及用户自定义覆盖状态。"""
    rows = await list_prompt_sections()
    return [AgentPromptSectionDTO.model_validate(row) for row in rows]


@router.put("/{key}", response_model=AgentPromptSaveResponse)
async def save_agent_prompt(
    key: str,
    request: Request,
    body: AgentPromptWriteRequest = Body(default_factory=AgentPromptWriteRequest),
) -> AgentPromptSaveResponse:
    """校验并保存用户自定义提示词覆盖。"""
    try:
        saved = await save_prompt_override(key, body.content, mode=body.mode)
    except PromptValidationError as exc:
        raise BadRequestError(str(exc)) from exc
    await _reload_prompts(request)
    return AgentPromptSaveResponse.model_validate(saved)


@router.delete("/{key}", response_model=AgentPromptResetResponse)
async def reset_agent_prompt(key: str, request: Request) -> AgentPromptResetResponse:
    """删除用户自定义覆盖，恢复内置默认提示词。"""
    result = await reset_prompt_override(key)
    await _reload_prompts(request)
    return AgentPromptResetResponse.model_validate(result)


@router.post("/preview", response_model=AgentPromptPreviewResponse)
async def preview_agent_prompts(
    body: AgentPromptPreviewRequest = Body(default_factory=AgentPromptPreviewRequest),
) -> AgentPromptPreviewResponse:
    """按指定场景预览组合后的完整提示词。"""
    data = await preview_prompt(
        body.target,
        reason=body.reason,
        trade_mode=body.trade_mode,
        present_sections=body.present_sections,
    )
    return AgentPromptPreviewResponse.model_validate(data)


__all__ = ["router"]
