"""系统配置仓储。

非敏感性 UI/系统设置统一存入 ``sys_config``，由 Supervisor 写入，
UI 通过 Supervisor HTTP API 访问，不直接连接 SQLite。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.storage.models.sys import SysConfig


class SystemConfigRepository:
    """``sys_config`` 键值仓储。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定会话工厂。"""
        self._session_factory = session_factory

    async def get(self, key: str, default: str | None = None) -> str | None:
        """读取单个配置值。"""
        async with self._session_factory() as session:
            row = await session.scalar(select(SysConfig).where(SysConfig.key == key))
            return row.value if row is not None else default

    async def get_prefix(self, prefix: str) -> dict[str, str]:
        """读取指定前缀的全部配置。"""
        async with self._session_factory() as session:
            rows = await session.scalars(select(SysConfig).where(SysConfig.key.startswith(prefix)))
            return {row.key: row.value for row in rows}

    async def set(
        self,
        key: str,
        value: str,
        *,
        description: str | None = None,
    ) -> str:
        """写入或更新配置值。"""
        async with self._session_factory() as session:
            row = await session.scalar(select(SysConfig).where(SysConfig.key == key))
            now_ms = utc_now_ms()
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
            await session.commit()
        return value


__all__ = ["SystemConfigRepository"]
