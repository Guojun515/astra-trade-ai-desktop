"""Agent 工具中心网关路由（内置目录 + 外部工具源 CRUD / 测活 / 授权）。"""

from __future__ import annotations

import contextlib
from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.agent.auto import service as _service
from astra_trade.backend.modules.agent.tools.service import ExternalToolSourceService


def build_tools_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建工具中心与外部 MCP 工具源管理路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    @router.get("/api/agent/tools", dependencies=[Depends(require_token)])
    async def list_agent_tools() -> dict[str, Any]:
        """返回 Agent 内置工具目录。"""
        return {
            "services": {"agent": "online"},
            "tools": _service.tool_descriptors(ctx.agent_runtime),
        }

    @router.get("/api/tools", dependencies=[Depends(require_token)])
    async def list_tools() -> dict[str, Any]:
        """工具目录统一入口（与 ``/api/agent/tools`` 同源）。"""
        return {
            "services": {"agent": "online"},
            "tools": _service.tool_descriptors(ctx.agent_runtime),
        }

    @router.get("/api/tool-sources", dependencies=[Depends(require_token)])
    async def list_tool_sources() -> list[dict[str, Any]]:
        """工具源清单：汇总内置工具源与数据库中的外部工具源。"""
        items = list(_service.tool_sources(ctx.agent_runtime))
        known_ids = {str(s.get("source_id") or "") for s in items}
        with contextlib.suppress(Exception):
            for ext in await ExternalToolSourceService().list_sources():
                if str(ext.get("source_id") or "") not in known_ids:
                    items.append(ext)
        return items

    @router.post("/api/tool-sources", dependencies=[Depends(require_token)])
    async def save_tool_source(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        """创建或更新外部工具源（敏感凭证 Fernet 加密存储）。"""
        try:
            return await ExternalToolSourceService().save_source(body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/tool-sources/registry", dependencies=[Depends(require_token)])
    async def browse_mcp_registry_route(
        search: str = Query(default=""),
        cursor: str = Query(default=""),
        limit: int = Query(default=20, ge=1, le=100),
        include_meta: bool = Query(default=False),
    ) -> list[dict[str, Any]] | dict[str, Any]:
        """只读浏览官方 MCP Registry ``v0.1/servers``（支持游标分页）。"""
        from astra_trade.backend.modules.agent.chat.common.skills import SkillIndexError

        svc = ExternalToolSourceService()
        try:
            if include_meta or cursor:
                return await svc.browse_registry_page(search=search, cursor=cursor, limit=limit)
            return await svc.browse_registry(search=search, limit=limit)
        except SkillIndexError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/tool-sources/{source_id}", dependencies=[Depends(require_token)])
    async def delete_tool_source(source_id: str) -> dict[str, Any]:
        """删除指定外部工具源及其授权记录。"""
        ok = await ExternalToolSourceService().delete_source(source_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"外部工具源不存在: {source_id}")
        return {"ok": True}

    @router.post("/api/tool-sources/{source_id}/test", dependencies=[Depends(require_token)])
    async def test_tool_source(source_id: str) -> dict[str, Any]:
        """测试指定外部工具源连通性。"""
        try:
            return await ExternalToolSourceService().test_source(source_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/tool-sources/{source_id}/grants", dependencies=[Depends(require_token)])
    async def list_tool_grants(source_id: str) -> list[dict[str, Any]]:
        """列出指定外部工具源下的工具授权记录。"""
        return await ExternalToolSourceService().list_grants(source_id=source_id)

    @router.put("/api/tool-sources/{source_id}/grants", dependencies=[Depends(require_token)])
    async def upsert_tool_grant(
        source_id: str,
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        """更新外部工具授权策略（描述指纹变化时自动重置为 ``ask``）。"""
        try:
            return await ExternalToolSourceService().upsert_grant(source_id, body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
