"""跨 repository 原子事务上下文。

使用 ``ContextVar`` 绑定当前事务的 ``AsyncSession``，使多个仓储方法在
``async with unit_of_work(session_factory):`` 内自动复用同一事务；嵌套调用复用
外层事务并仅由最外层提交/回滚。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

_current_session: ContextVar[AsyncSession | None] = ContextVar(
    "astra_trade_current_session",
    default=None,
)


def current_session() -> AsyncSession | None:
    """返回当前上下文绑定的会话；不在事务上下文内时返回 ``None``。"""
    return _current_session.get()


@asynccontextmanager
async def unit_of_work(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> AsyncIterator[AsyncSession]:
    """开启一次跨表/跨仓储的原子事务上下文。

    Args:
        session_factory: 可选的会话工厂；缺省使用进程级主库会话工厂。

    Yields:
        当前事务绑定的 ``AsyncSession``。
    """
    existing = _current_session.get()
    if existing is not None:
        # 嵌套调用复用外层事务，提交/回滚由最外层负责。
        yield existing
        return

    if session_factory is None:
        from astra_trade.backend.infra.db.engine import get_sessionmaker

        session_factory = get_sessionmaker()

    session = session_factory()
    token = _current_session.set(session)
    try:
        yield session
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
    finally:
        _current_session.reset(token)
        await session.close()


__all__ = ["current_session", "unit_of_work"]
