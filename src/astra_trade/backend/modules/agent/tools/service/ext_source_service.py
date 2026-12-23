"""外部工具源持久化与授权管理服务（封装仓储与 MCP 适配器测活）。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from astra_trade.backend.infra.db import get_sessionmaker
from astra_trade.backend.modules.agent.chat.common.skills import (
    DEFAULT_MCP_REGISTRY_URL,
    browse_mcp_registry,
    browse_mcp_registry_page,
)
from astra_trade.backend.modules.agent.repository import ToolSourceRepository
from astra_trade.backend.modules.agent.tools.adapters.mcp import McpSourceConfig, McpToolAdapter


class ExternalToolSourceService:
    """外部工具源 CRUD、测活与工具级授权管理。"""

    def __init__(self, session_factory: Any | None = None) -> None:
        """绑定会话工厂与仓储。"""
        factory = session_factory or get_sessionmaker()
        self._repo = ToolSourceRepository(factory)

    async def list_sources(self) -> list[dict[str, Any]]:
        """列出全部已持久化的外部工具源（无明文凭证）。"""
        return await self._repo.list_sources()

    async def save_source(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """创建或更新外部工具源（默认仅对 ``chat`` 开放，固定 ``trust='external'``）。"""
        name = str(body.get("name") or "").strip()
        if not name:
            raise ValueError("外部工具源名称不能为空")
        kind = str(body.get("kind") or "mcp").strip().lower()
        if kind not in {"mcp", "http"}:
            raise ValueError(f"暂不支持的工具源类型: {kind}")
        transport = str(body.get("transport") or "stdio").strip().lower()
        raw_cmd = body.get("command")
        command = [str(c) for c in raw_cmd] if isinstance(raw_cmd, list) else []
        raw_env = body.get("env")
        env = {str(k): str(v) for k, v in raw_env.items()} if isinstance(raw_env, Mapping) else None
        raw_headers = body.get("headers")
        headers = (
            {str(k): str(v) for k, v in raw_headers.items()}
            if isinstance(raw_headers, Mapping)
            else None
        )
        return await self._repo.save_source(
            source_id=str(body.get("source_id") or "") or None,
            name=name,
            kind=kind,
            transport=transport,
            endpoint=str(body.get("endpoint") or ""),
            command=command,
            env=env,
            headers=headers,
            enabled=bool(body.get("enabled", True)),
            enabled_for=("chat",),
        )

    async def delete_source(self, source_id: str) -> bool:
        """删除外部工具源及关联授权。"""
        return await self._repo.delete_source(source_id)

    async def list_grants(self, source_id: str | None = None) -> list[dict[str, Any]]:
        """列出工具授权记录。"""
        return await self._repo.list_grants(source_id=source_id)

    async def upsert_grant(self, source_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """更新外部工具授权档位（描述指纹变化时仓储自动重置为 ``ask``）。"""
        tool_name = str(body.get("tool_name") or "").strip()
        if not tool_name:
            raise ValueError("tool_name 不能为空")
        policy = str(body.get("policy") or "ask").strip().lower()
        if policy not in {"allow", "ask", "deny"}:
            raise ValueError(f"非法授权策略: {policy}")
        return await self._repo.upsert_grant(
            source_key=f"ext:{source_id}",
            source_id=source_id,
            tool_name=tool_name,
            description_hash=str(body.get("description_hash") or ""),
            policy=policy,
            enabled_for=("chat",),
        )

    async def browse_registry_page(
        self,
        *,
        registry_url: str = DEFAULT_MCP_REGISTRY_URL,
        search: str = "",
        cursor: str = "",
        limit: int = 30,
    ) -> dict[str, Any]:
        """分页浏览官方 MCP Registry ``v0.1/servers``。"""
        return await browse_mcp_registry_page(
            registry_url=registry_url,
            search=search,
            cursor=cursor,
            limit=limit,
        )

    async def browse_registry(
        self,
        *,
        registry_url: str = DEFAULT_MCP_REGISTRY_URL,
        search: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """只读浏览官方 MCP Registry ``v0.1/servers``。"""
        return await browse_mcp_registry(registry_url=registry_url, search=search, limit=limit)

    async def test_source(self, source_id: str) -> dict[str, Any]:
        """校验工具源是否存在并执行连通性诊断。"""
        src = await self._repo.get_source(source_id)
        if src is None:
            raise KeyError(f"外部工具源不存在: {source_id}")
        adapter = McpToolAdapter(
            McpSourceConfig(
                source_id=source_id,
                transport=str(src.get("transport") or "stdio"),
                command=tuple(str(c) for c in (src.get("command") or ())),
                endpoint=str(src.get("endpoint") or ""),
            )
        )
        return await adapter.test_connection()


__all__ = ["ExternalToolSourceService"]
