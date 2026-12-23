"""外部工具源、统一授权表与 Skill 包仓储（含凭证 Fernet 加密与指纹防替换）。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.infra.security import SecretBox
from astra_trade.backend.modules.agent.models.entity import SkillPackage, ToolGrant, ToolSource
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.time import utc_now_ms


class ToolSourceRepository(BaseRepository[ToolSource]):
    """外部工具源与工具授权持久化仓储。"""

    model = ToolSource

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        secret_box: SecretBox | None = None,
    ) -> None:
        """绑定会话工厂与 Fernet 加密器。"""
        super().__init__(session_factory)
        self._session_factory = session_factory
        self._secrets = secret_box or SecretBox.from_settings()

    async def save_source(
        self,
        *,
        source_id: str | None = None,
        name: str,
        kind: str = "mcp",
        transport: str = "stdio",
        endpoint: str = "",
        command: list[str] | None = None,
        env: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        enabled: bool = True,
        enabled_for: tuple[str, ...] = ("chat",),
    ) -> dict[str, Any]:
        """新增或更新外部工具源（敏感环境变量/请求头经 Fernet 加密存储）。"""
        now_ms = utc_now_ms()
        async with self._session_factory() as session:
            row = None
            if source_id:
                row = await session.scalar(
                    select(ToolSource).where(ToolSource.source_id == source_id)
                )
            if row is None:
                row = ToolSource(
                    source_id=source_id or new_id("tsrc"),
                    name=name,
                    created_at_ms=now_ms,
                )
                session.add(row)
            row.name = name
            row.kind = kind
            row.transport = transport
            row.endpoint = endpoint
            row.command_json = json.dumps(list(command or []), ensure_ascii=False)
            if env is not None:
                row.env_ciphertext = self._secrets.encrypt(
                    json.dumps(dict(env), ensure_ascii=False)
                )
            if headers is not None:
                row.headers_ciphertext = self._secrets.encrypt(
                    json.dumps(dict(headers), ensure_ascii=False)
                )
            row.enabled = bool(enabled)
            # 外部工具默认仅对对话模式开放，固定 trust=external
            row.enabled_for_json = json.dumps(list(enabled_for), ensure_ascii=False)
            row.trust = "external"
            row.updated_at_ms = now_ms
            await session.commit()
            return self._to_source_dict(row)

    async def list_sources(self) -> list[dict[str, Any]]:
        """列出全部已登记外部工具源（不回传明文凭证）。"""
        async with self._session_factory() as session:
            rows = await session.scalars(select(ToolSource).order_by(ToolSource.created_at_ms))
            return [self._to_source_dict(r) for r in rows]

    async def get_source(self, source_id: str) -> dict[str, Any] | None:
        """按 ``source_id`` 查询单个外部工具源元数据。"""
        async with self._session_factory() as session:
            row = await session.scalar(select(ToolSource).where(ToolSource.source_id == source_id))
            return self._to_source_dict(row) if row is not None else None

    async def list_grants(self, *, source_id: str | None = None) -> list[dict[str, Any]]:
        """列出工具授权记录，可按外部源过滤。"""
        stmt = select(ToolGrant).order_by(ToolGrant.source_key, ToolGrant.tool_name)
        if source_id is not None:
            stmt = stmt.where(ToolGrant.source_id == source_id)
        async with self._session_factory() as session:
            rows = await session.scalars(stmt)
            return [
                {
                    "grant_id": r.grant_id,
                    "source_key": r.source_key,
                    "source_id": r.source_id,
                    "tool_name": r.tool_name,
                    "policy": r.policy,
                    "enabled_for": json.loads(r.enabled_for_json or '["chat"]'),
                    "description_hash": r.description_hash,
                }
                for r in rows
            ]

    async def delete_source(self, source_id: str) -> bool:
        """删除外部工具源及其关联授权记录。"""
        async with self._session_factory() as session:
            row = await session.scalar(select(ToolSource).where(ToolSource.source_id == source_id))
            if row is None:
                return False
            await session.execute(delete(ToolGrant).where(ToolGrant.source_id == source_id))
            await session.delete(row)
            await session.commit()
            return True

    async def upsert_grant(
        self,
        *,
        source_key: str,
        tool_name: str,
        description_hash: str,
        source_id: str | None = None,
        policy: str | None = None,
        enabled_for: tuple[str, ...] = ("chat",),
    ) -> dict[str, Any]:
        """写入或同步工具授权；若描述指纹变化则强制将 ``policy`` 重置为 ``ask``。"""
        now_ms = utc_now_ms()
        async with self._session_factory() as session:
            row = await session.scalar(
                select(ToolGrant).where(
                    ToolGrant.source_key == source_key,
                    ToolGrant.tool_name == tool_name,
                )
            )
            if row is None:
                row = ToolGrant(
                    grant_id=new_id("tg"),
                    source_key=source_key,
                    source_id=source_id,
                    tool_name=tool_name,
                    policy=(policy if policy in {"allow", "ask", "deny"} else "ask"),
                    enabled_for_json=json.dumps(list(enabled_for), ensure_ascii=False),
                    description_hash=description_hash,
                    updated_at_ms=now_ms,
                )
                session.add(row)
            else:
                if (
                    row.description_hash
                    and description_hash
                    and row.description_hash != description_hash
                ):
                    # 工具描述发生变动：强制重置为 ask 防投毒替换
                    row.policy = "ask"
                elif policy in {"allow", "ask", "deny"}:
                    row.policy = policy
                row.description_hash = description_hash or row.description_hash
                row.enabled_for_json = json.dumps(list(enabled_for), ensure_ascii=False)
                row.updated_at_ms = now_ms
            await session.commit()
            return {
                "grant_id": row.grant_id,
                "source_key": row.source_key,
                "source_id": row.source_id,
                "tool_name": row.tool_name,
                "policy": row.policy,
                "enabled_for": json.loads(row.enabled_for_json),
                "description_hash": row.description_hash,
            }

    @staticmethod
    def _to_source_dict(row: ToolSource) -> dict[str, Any]:
        return {
            "source_id": row.source_id,
            "name": row.name,
            "kind": row.kind,
            "transport": row.transport,
            "endpoint": row.endpoint,
            "command": json.loads(row.command_json or "[]"),
            "has_env": bool(row.env_ciphertext),
            "has_headers": bool(row.headers_ciphertext),
            "enabled": bool(row.enabled),
            "enabled_for": json.loads(row.enabled_for_json or '["chat"]'),
            "trust": "external",
            "description_hash": row.description_hash,
            "status": row.status,
            "last_error": row.last_error,
        }


class SkillPackageRepository(BaseRepository[SkillPackage]):
    """已安装 Skill 包记录仓储。"""

    model = SkillPackage

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定会话工厂。"""
        super().__init__(session_factory)
        self._session_factory = session_factory

    async def save_skill(
        self,
        *,
        name: str,
        version: str,
        description: str,
        source_path: str,
        sha256: str,
        max_risk_level: str,
        allowed_tools: tuple[str, ...],
        enabled: bool = False,
    ) -> dict[str, Any]:
        """登记或更新 Skill 包（新导入默认停用，需人工启用）。"""
        now_ms = utc_now_ms()
        async with self._session_factory() as session:
            row = await session.scalar(select(SkillPackage).where(SkillPackage.name == name))
            if row is None:
                row = SkillPackage(
                    skill_id=new_id("skl"),
                    name=name,
                    enabled=bool(enabled),
                    installed_at_ms=now_ms,
                )
                session.add(row)
            row.version = version
            row.description = description
            row.source_path = source_path
            row.sha256 = sha256
            row.max_risk_level = max_risk_level
            row.allowed_tools_json = json.dumps(list(allowed_tools), ensure_ascii=False)
            row.updated_at_ms = now_ms
            await session.commit()
            return self._to_dict(row)

    async def list_skills(self) -> list[dict[str, Any]]:
        """列出全部已安装 Skill 包。"""
        async with self._session_factory() as session:
            rows = await session.scalars(select(SkillPackage).order_by(SkillPackage.name))
            return [self._to_dict(r) for r in rows]

    async def set_enabled(self, skill_id: str, enabled: bool) -> dict[str, Any] | None:
        """启用或停用指定 Skill 包。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(SkillPackage).where(SkillPackage.skill_id == skill_id)
            )
            if row is None:
                return None
            row.enabled = bool(enabled)
            row.updated_at_ms = utc_now_ms()
            await session.commit()
            return self._to_dict(row)

    async def delete_skill(self, skill_id: str) -> dict[str, Any] | None:
        """删除指定 Skill 包记录并返回原记录。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(SkillPackage).where(SkillPackage.skill_id == skill_id)
            )
            if row is None:
                return None
            data = self._to_dict(row)
            await session.delete(row)
            await session.commit()
            return data

    @staticmethod
    def _to_dict(row: SkillPackage) -> dict[str, Any]:
        return {
            "skill_id": row.skill_id,
            "name": row.name,
            "version": row.version,
            "description": row.description,
            "source_path": row.source_path,
            "sha256": row.sha256,
            "max_risk_level": row.max_risk_level,
            "allowed_tools": json.loads(row.allowed_tools_json or "[]"),
            "enabled": bool(row.enabled),
        }


__all__ = ["SkillPackageRepository", "ToolSourceRepository"]
