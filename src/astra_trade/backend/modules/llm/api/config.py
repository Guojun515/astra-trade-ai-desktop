"""模型服务模块 API 路由：Agent 配置（标准静态 APIRouter）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from astra_trade.backend.infra.http import require_auth
from astra_trade.backend.modules.llm import service as _service
from astra_trade.backend.modules.llm.api.dependencies import reload_agent_from_request
from astra_trade.backend.modules.llm.models.dto import (
    AgentRuntimeConfigDTO,
    AgentRuntimeConfigUpdateRequest,
)

router = APIRouter(prefix="/api/ai/config", tags=["llm"], dependencies=[Depends(require_auth)])


@router.get("", response_model=AgentRuntimeConfigDTO)
async def get_agent_config() -> AgentRuntimeConfigDTO:
    """读取 Agent 配置。"""
    payload = await _service.get_agent_config()
    return AgentRuntimeConfigDTO.model_validate(payload)


@router.put("", response_model=AgentRuntimeConfigDTO)
async def update_agent_config(
    body: AgentRuntimeConfigUpdateRequest,
    request: Request,
) -> AgentRuntimeConfigDTO:
    """更新 Agent 配置。"""
    saved = await _service.update_agent_config(body.model_dump(exclude_unset=True))
    await reload_agent_from_request(request)
    return AgentRuntimeConfigDTO.model_validate(saved)


__all__ = ["router"]
