"""Agent 工具中心标准 FastAPI 路由（内置目录 + 外部工具源 CRUD / 测活 / 授权）。"""

from __future__ import annotations

import contextlib
from typing import Any

from fastapi import APIRouter, Body, Depends, Query

from astra_trade.backend.infra.http import (
    BadRequestError,
    NotFoundError,
    OkResponse,
    require_auth,
)
from astra_trade.backend.modules.agent.api.dependencies import get_optional_agent_runtime
from astra_trade.backend.modules.agent.auto import service as _service
from astra_trade.backend.modules.agent.chat.common.skills import SkillIndexError
from astra_trade.backend.modules.agent.models.dto import (
    McpRegistryItemDTO,
    McpRegistryPageResponse,
    ToolCatalogResponse,
    ToolGrantDTO,
    ToolGrantUpdateRequest,
    ToolSourceDTO,
    ToolSourceTestResponse,
    ToolSourceWriteRequest,
)
from astra_trade.backend.modules.agent.tools.service import ExternalToolSourceService

router = APIRouter(tags=["tools"], dependencies=[Depends(require_auth)])


@router.get("/api/agent/tools", response_model=ToolCatalogResponse)
async def list_agent_tools(
    agent_runtime: Any = Depends(get_optional_agent_runtime),
) -> ToolCatalogResponse:
    """返回 Agent 内置工具目录。"""
    return ToolCatalogResponse(
        services={"agent": "online"},
        tools=_service.tool_descriptors(agent_runtime),
    )


@router.get("/api/tools", response_model=ToolCatalogResponse)
async def list_tools(
    agent_runtime: Any = Depends(get_optional_agent_runtime),
) -> ToolCatalogResponse:
    """工具目录统一入口（与 ``/api/agent/tools`` 同源）。"""
    return ToolCatalogResponse(
        services={"agent": "online"},
        tools=_service.tool_descriptors(agent_runtime),
    )


@router.get("/api/tool-sources", response_model=list[ToolSourceDTO])
async def list_tool_sources(
    agent_runtime: Any = Depends(get_optional_agent_runtime),
) -> list[ToolSourceDTO]:
    """工具源清单：汇总内置工具源与数据库中的外部工具源。"""
    items = list(_service.tool_sources(agent_runtime))
    known_ids = {str(s.get("source_id") or "") for s in items}
    with contextlib.suppress(Exception):
        for ext in await ExternalToolSourceService().list_sources():
            if str(ext.get("source_id") or "") not in known_ids:
                items.append(ext)
    return [ToolSourceDTO.model_validate(item) for item in items]


@router.post("/api/tool-sources", response_model=ToolSourceDTO)
async def save_tool_source(
    body: ToolSourceWriteRequest = Body(default_factory=ToolSourceWriteRequest),
) -> ToolSourceDTO:
    """创建或更新外部工具源（敏感凭证 Fernet 加密存储）。"""
    try:
        data = await ExternalToolSourceService().save_source(body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return ToolSourceDTO.model_validate(data)


@router.get(
    "/api/tool-sources/registry",
    response_model=list[McpRegistryItemDTO] | McpRegistryPageResponse,
)
async def browse_mcp_registry_route(
    search: str = Query(default=""),
    cursor: str = Query(default=""),
    limit: int = Query(default=20, ge=1, le=100),
    include_meta: bool = Query(default=False),
) -> list[McpRegistryItemDTO] | McpRegistryPageResponse:
    """只读浏览官方 MCP Registry ``v0.1/servers``（支持游标分页）。"""
    svc = ExternalToolSourceService()
    try:
        if include_meta or cursor:
            page = await svc.browse_registry_page(search=search, cursor=cursor, limit=limit)
            return McpRegistryPageResponse.model_validate(page)
        rows = await svc.browse_registry(search=search, limit=limit)
        return [McpRegistryItemDTO.model_validate(row) for row in rows]
    except SkillIndexError as exc:
        raise BadRequestError(str(exc)) from exc


@router.delete("/api/tool-sources/{source_id}", response_model=OkResponse)
async def delete_tool_source(source_id: str) -> OkResponse:
    """删除指定外部工具源及其授权记录。"""
    ok = await ExternalToolSourceService().delete_source(source_id)
    if not ok:
        raise NotFoundError(f"外部工具源不存在: {source_id}")
    return OkResponse(ok=True, message="外部工具源已删除")


@router.post("/api/tool-sources/{source_id}/test", response_model=ToolSourceTestResponse)
async def test_tool_source(source_id: str) -> ToolSourceTestResponse:
    """测试指定外部工具源连通性。"""
    try:
        data = await ExternalToolSourceService().test_source(source_id)
    except KeyError as exc:
        raise NotFoundError(str(exc)) from exc
    return ToolSourceTestResponse.model_validate(data)


@router.get("/api/tool-sources/{source_id}/grants", response_model=list[ToolGrantDTO])
async def list_tool_grants(source_id: str) -> list[ToolGrantDTO]:
    """列出指定外部工具源下的工具授权记录。"""
    rows = await ExternalToolSourceService().list_grants(source_id=source_id)
    return [ToolGrantDTO.model_validate(row) for row in rows]


@router.put("/api/tool-sources/{source_id}/grants", response_model=ToolGrantDTO)
async def upsert_tool_grant(
    source_id: str,
    body: ToolGrantUpdateRequest = Body(default_factory=ToolGrantUpdateRequest),
) -> ToolGrantDTO:
    """更新外部工具授权策略（描述指纹变化时自动重置为 ``ask``）。"""
    try:
        data = await ExternalToolSourceService().upsert_grant(
            source_id, body.model_dump(exclude_unset=True)
        )
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc
    return ToolGrantDTO.model_validate(data)


__all__ = ["router"]
