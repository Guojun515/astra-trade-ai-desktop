"""异步 SQLite 引擎、会话工厂与连接参数配置。

SQLite 关键设置：
- ``foreign_keys=ON``：每个连接显式开启外键约束；
- ``journal_mode=WAL``：提升读写并发能力；
- ``busy_timeout=5000``：遇到锁时最多等待 5 秒；
- ``synchronous=NORMAL``：WAL 模式下兼顾安全与性能。
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from astra_trade.common.config import get_settings

# 进程级单例：引擎与会话工厂只创建一次。
_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None

# 会话工厂类型别名：供 service/repository 层标注参数，避免业务层直接 import sqlalchemy。
SessionFactory = async_sessionmaker[AsyncSession]


def get_engine() -> AsyncEngine:
    """返回进程级异步引擎，首次调用时创建。"""
    global _engine

    if _engine is None:
        settings = get_settings()
        # 确保数据库文件所在目录存在。
        settings.database_path.parent.mkdir(parents=True, exist_ok=True)
        _engine = create_async_engine(
            settings.database_url,
            echo=settings.sql_echo,
            future=True,
        )

        # 每条新连接建立时都执行一次 PRAGMA。
        @event.listens_for(_engine.sync_engine, "connect")
        def _configure_sqlite(dbapi_connection: Any, _: Any) -> None:
            """为每条新建连接配置 SQLite PRAGMA。

            Args:
                dbapi_connection: SQLAlchemy 新建的 DB-API 连接。
                _: SQLAlchemy 传入的连接记录，未使用。
            """
            cursor = dbapi_connection.cursor()
            try:
                # 开启外键，否则 SQLite 默认不校验外键。
                cursor.execute("PRAGMA foreign_keys=ON")
                # WAL 模式允许读写并发。
                cursor.execute("PRAGMA journal_mode=WAL")
                # 写锁冲突时等待 5 秒再报错。
                cursor.execute("PRAGMA busy_timeout=5000")
                # WAL 下 NORMAL 已足够安全，性能更好。
                cursor.execute("PRAGMA synchronous=NORMAL")
            finally:
                cursor.close()

    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """返回进程级异步会话工厂。"""
    global _sessionmaker

    if _sessionmaker is None:
        _sessionmaker = async_sessionmaker(
            bind=get_engine(),
            expire_on_commit=False,  # 提交后仍可读取对象属性
            autoflush=False,  # 避免隐式 flush，交给显式事务控制
        )
    return _sessionmaker


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """提供带自动提交/回滚的会话作用域。

    正常退出时提交，异常时回滚，最后一定关闭会话。

    Yields:
        当前请求使用的异步会话。
    """
    session = get_sessionmaker()()
    try:
        yield session
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
    finally:
        await session.close()


async def shrink_memory() -> None:
    """归还 SQLite 页缓存，并尽量截断 WAL 文件。

    ``shrink_memory`` 把连接私有缓存里未使用的页还给系统；
    ``wal_checkpoint(TRUNCATE)`` 把 WAL 写回主库并清空文件。
    两者都是非阻塞优化，失败（如其它连接正在读）不影响业务。
    """
    engine = get_engine()
    async with engine.connect() as connection:
        await connection.exec_driver_sql("PRAGMA shrink_memory")
        with contextlib.suppress(Exception):
            await connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")


async def dispose_engine() -> None:
    """释放引擎并重置单例，主要用于测试或进程退出。"""
    global _engine, _sessionmaker

    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None
