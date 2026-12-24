"""提示词用户覆盖仓储。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.agent.models.entity import AgentPrompt
from astra_trade.common.utils.time import utc_now_ms


class PromptRepository(BaseRepository[AgentPrompt]):
    """读写 ``agent_prompt`` 表中的用户自定义提示词覆盖。"""

    model = AgentPrompt

    async def list_overrides(self) -> list[dict[str, Any]]:
        """列出全部已保存的提示词覆盖记录。"""

        async def _op(session: AsyncSession) -> list[dict[str, Any]]:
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

        return await self._read(_op)

    async def upsert_override(
        self,
        key: str,
        content: str,
        *,
        mode: str = "replace",
    ) -> dict[str, Any]:
        """新增或更新一条提示词覆盖，版本号自动递增。"""
        now = utc_now_ms()

        async def _op(session: AsyncSession) -> dict[str, Any]:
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
            return {
                "key": row.key,
                "content": row.content,
                "mode": row.mode,
                "version": row.version,
                "updated_at_ms": row.updated_at_ms,
            }

        return await self._write(_op)

    async def delete_override(self, key: str) -> bool:
        """删除自定义覆盖（恢复内置默认）。"""

        async def _op(session: AsyncSession) -> bool:
            row = await session.scalar(select(AgentPrompt).where(AgentPrompt.key == key))
            if row is None:
                return False
            await session.delete(row)
            return True

        return await self._write(_op)


__all__ = ["PromptRepository"]
