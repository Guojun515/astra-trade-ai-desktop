"""独立舆情 SQLite 库（``data/astra_intel.db``）引擎与建表管理。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from astra_trade.libs.common.config import get_settings


class IntelBase(DeclarativeBase):
    """独立舆情库 ``astra_intel.db`` 的 ORM 基类（与主库物理隔离）。"""


_intel_engine: AsyncEngine | None = None
_intel_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def create_intel_engine(database_url: str | None = None, *, echo: bool = False) -> AsyncEngine:
    """创建并配置启用 WAL 与外键约束的 ``astra_intel.db`` 异步引擎。"""
    url = database_url or get_settings().intel_database_url
    engine = create_async_engine(url, echo=echo, future=True)

    @event.listens_for(engine.sync_engine, "connect")
    def _configure_sqlite(dbapi_connection: Any, _: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()

    return engine


def get_intel_engine() -> AsyncEngine:
    """返回进程级 ``astra_intel.db`` 异步引擎单例。"""
    global _intel_engine
    if _intel_engine is None:
        settings = get_settings()
        settings.intel_database_path.parent.mkdir(parents=True, exist_ok=True)
        _intel_engine = create_intel_engine(settings.intel_database_url, echo=settings.sql_echo)
    return _intel_engine


def get_intel_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """返回进程级 ``astra_intel.db`` 异步会话工厂。"""
    global _intel_sessionmaker
    if _intel_sessionmaker is None:
        _intel_sessionmaker = async_sessionmaker(
            bind=get_intel_engine(),
            expire_on_commit=False,
            autoflush=False,
        )
    return _intel_sessionmaker


async def init_intel_db(engine: AsyncEngine | None = None) -> None:
    """幂等创建 ``astra_intel.db`` 全部数据表。"""
    # 确保全部 ORM 模型已注册到 IntelBase.metadata。
    from astra_trade.libs.storage.intel import models as _models  # noqa: F401

    target = engine or get_intel_engine()
    async with target.begin() as conn:
        await conn.run_sync(IntelBase.metadata.create_all)


async def dispose_intel_engine() -> None:
    """关闭进程级 ``astra_intel.db`` 引擎单例。"""
    global _intel_engine, _intel_sessionmaker
    if _intel_engine is not None:
        await _intel_engine.dispose()
    _intel_engine = None
    _intel_sessionmaker = None


__all__ = [
    "IntelBase",
    "create_intel_engine",
    "dispose_intel_engine",
    "get_intel_engine",
    "get_intel_sessionmaker",
    "init_intel_db",
]
