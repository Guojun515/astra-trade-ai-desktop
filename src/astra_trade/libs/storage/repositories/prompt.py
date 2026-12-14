"""提示词用户覆盖仓储。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.storage.models.agent import AgentPrompt


class PromptRepository:
    """读写 ``agent_prompt`` 表中的用户自定义提示词覆盖。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定异步会话工厂。"""
        self._session_factory = session_factory

    async def list_overrides(self) -> list[dict[str, Any]]:
        """列出全部已保存的提示词覆盖记录。"""
        async with self._session_factory() as session:
            rows = list(await session.scalars(select(AgentPrompt).order_by(AgentPrompt.key)))
            return [
                {
                    "key": row.key,
                    "content": row.content,
                    "mode": row.mode,
                    "version": row.version,
                    "updated_at_ms": row.updated_at_ms,
                }
                for row in rows
            ]

    async def upsert_override(
        self,
        key: str,
        content: str,
        *,
        mode: str = "replace",
    ) -> dict[str, Any]:
        """新增或更新一条提示词覆盖，版本号自动递增。"""
        now = utc_now_ms()
        async with self._session_factory() as session:
            row = await session.scalar(select(AgentPrompt).where(AgentPrompt.key == key))
            if row is None:
                row = AgentPrompt(
                    key=key,
                    content=content,
                    mode=mode,
                    version=1,
                    updated_at_ms=now,
                )
                session.add(row)
            else:
                row.content = content
                row.mode = mode
                row.version = int(row.version) + 1
                row.updated_at_ms = now
            await session.commit()
            return {
                "key": row.key,
                "content": row.content,
                "mode": row.mode,
                "version": row.version,
                "updated_at_ms": row.updated_at_ms,
            }

    async def delete_override(self, key: str) -> bool:
        """删除自定义覆盖（恢复内置默认）。"""
        async with self._session_factory() as session:
            row = await session.scalar(select(AgentPrompt).where(AgentPrompt.key == key))
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True


__all__ = ["PromptRepository"]
