"""系统配置仓储。

非敏感性 UI/系统设置统一存入 ``sys_config``，由 Supervisor 写入，
UI 通过 Supervisor HTTP API 访问，不直接连接 SQLite。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.system.models.entity import SysConfig
from astra_trade.common.utils.time import utc_now_ms


class SystemConfigRepository(BaseRepository[SysConfig]):
    """``sys_config`` 键值仓储。"""

    model = SysConfig

    async def get(self, key: str, default: str | None = None) -> str | None:
        """读取单个配置值。"""

        async def _op(session: AsyncSession) -> str | None:
            row = await session.scalar(select(SysConfig).where(SysConfig.key == key))
            return row.value if row is not None else default

        return await self._read(_op)

    async def get_prefix(self, prefix: str) -> dict[str, str]:
        """读取指定前缀的全部配置。"""

        async def _op(session: AsyncSession) -> dict[str, str]:
            rows = await session.scalars(select(SysConfig).where(SysConfig.key.startswith(prefix)))
            return {row.key: row.value for row in rows}

        return await self._read(_op)

    async def set(
        self,
        key: str,
        value: str,
        *,
        description: str | None = None,
    ) -> str:
        """写入或更新配置值（经泛型仓储写锁重试与事务上下文）。"""
        now_ms = utc_now_ms()

        async def _op(session: AsyncSession) -> str:
            row = await session.scalar(select(SysConfig).where(SysConfig.key == key))
            if row is None:
                session.add(
                    SysConfig(
                        key=key,
                        value=value,
                        description=description,
                        created_at_ms=now_ms,
                        updated_at_ms=now_ms,
                    )
                )
            else:
                row.value = value
                if description is not None:
                    row.description = description
                row.updated_at_ms = now_ms
            return value

        return await self._write(_op)


__all__ = ["SystemConfigRepository"]
