"""泛型仓储基类，提供零样板 CRUD 与 SQLite 写锁重试。"""

from __future__ import annotations

import builtins
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any, Generic, Self, TypeVar

from sqlalchemy import delete, func, inspect, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db.base import Base
from astra_trade.backend.infra.db.unit_of_work import _current_session
from astra_trade.backend.infra.db.writer import DatabaseWriter

ModelT = TypeVar("ModelT", bound=Base)
T = TypeVar("T")

# 进程内共享写协调器：所有 BaseRepository 写操作共享同一把异步锁。
_default_writer = DatabaseWriter()


class BaseRepository(Generic[ModelT]):
    """泛型仓储：子类只需声明 ``model = ORM 实体``。"""

    model: type[ModelT]

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        session: AsyncSession | None = None,
        model: type[ModelT] | None = None,
        writer: DatabaseWriter | None = None,
    ) -> None:
        """初始化仓储。

        Args:
            session_factory: 会话工厂；单测可注入临时库工厂。
            session: 可选会话；传入时优先使用该会话。
            model: ORM 实体类型；缺省使用子类声明的 ``model`` 属性。
            writer: 可选写协调器；缺省使用进程共享实例。
        """
        self._session_factory = session_factory
        self._session = session
        self._writer = writer or _default_writer
        if model is not None:
            self.model = model
        if not hasattr(self, "model"):
            raise TypeError("BaseRepository 子类必须声明 model 或在构造时传入 model")

    @classmethod
    def default(cls, **kwargs: Any) -> Self:
        """使用进程级主库会话工厂构建仓储实例（供 service 层免持有 session 工厂）。"""
        from astra_trade.backend.infra.db.engine import get_sessionmaker

        return cls(get_sessionmaker(), **kwargs)

    @asynccontextmanager
    async def _scope(self) -> AsyncIterator[AsyncSession]:
        """获取当前应使用的会话；无上下文会话且无显式会话时临时创建。"""
        contextual = _current_session.get()
        if contextual is not None:
            yield contextual
            return
        if self._session is not None:
            yield self._session
            return
        factory = self._session_factory
        session = factory()
        try:
            yield session
        finally:
            await session.close()

    async def _read(self, operation: Callable[[AsyncSession], Awaitable[T]]) -> T:
        """在会话作用域内执行只读操作。"""
        async with self._scope() as session:
            return await operation(session)

    async def _write(self, operation: Callable[[AsyncSession], Awaitable[T]]) -> T:
        """在写锁协调下执行写操作，并处理提交/回滚与锁重试。"""

        async def _run() -> T:
            async with self._scope() as session:
                in_uow = _current_session.get() is not None
                try:
                    result = await operation(session)
                    if in_uow:
                        await session.flush()
                    else:
                        await session.commit()
                    return result
                except BaseException:
                    if not in_uow:
                        await session.rollback()
                    raise

        return await self._writer.run(_run)

    def _primary_key(self) -> Any:
        """返回实体主键列对象。"""
        pk_columns = inspect(self.model).primary_key
        if not pk_columns:
            raise TypeError(f"{self.model.__name__} 未定义主键")
        return pk_columns[0]

    async def get_by_id(self, id_value: Any) -> ModelT | None:
        """按主键查询单个实体。"""
        return await self._read(lambda session: session.get(self.model, id_value))

    async def get_one(self, *conditions: Any) -> ModelT | None:
        """按条件查询首条实体。"""
        stmt = select(self.model)
        if conditions:
            stmt = stmt.where(*conditions)
        stmt = stmt.limit(1)

        async def _op(session: AsyncSession) -> ModelT | None:
            result = await session.execute(stmt)
            first = result.scalars().first()
            return first

        return await self._read(_op)

    async def list(
        self,
        *conditions: Any,
        order_by: Any = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> builtins.list[ModelT]:
        """按条件批量查询实体列表。"""
        stmt = select(self.model)
        if conditions:
            stmt = stmt.where(*conditions)
        if order_by is not None:
            stmt = stmt.order_by(order_by)
        if limit is not None:
            stmt = stmt.limit(limit)
        if offset is not None:
            stmt = stmt.offset(offset)

        async def _op(session: AsyncSession) -> builtins.list[ModelT]:
            result = await session.execute(stmt)
            return list(result.scalars().all())

        return await self._read(_op)

    async def list_cursor(
        self,
        *conditions: Any,
        limit: int = 100,
        after: Any = None,
        cursor_column: Any = None,
        order_by: Any = None,
    ) -> builtins.list[ModelT]:
        """游标分页查询：按游标列升序返回 ``after`` 之后的记录。"""
        column = cursor_column if cursor_column is not None else self._primary_key()
        stmt = select(self.model)
        if conditions:
            stmt = stmt.where(*conditions)
        if after is not None:
            stmt = stmt.where(column > after)
        stmt = stmt.order_by(order_by if order_by is not None else column.asc()).limit(limit)

        async def _op(session: AsyncSession) -> builtins.list[ModelT]:
            result = await session.execute(stmt)
            return list(result.scalars().all())

        return await self._read(_op)

    async def count(self, *conditions: Any) -> int:
        """统计满足条件的记录数。"""
        stmt = select(func.count()).select_from(self.model)
        if conditions:
            stmt = stmt.where(*conditions)

        async def _op(session: AsyncSession) -> int:
            result = await session.execute(stmt)
            return int(result.scalar_one() or 0)

        return await self._read(_op)

    async def exists(self, *conditions: Any) -> bool:
        """判断满足条件的记录是否存在。"""
        return await self.count(*conditions) > 0

    async def add(self, instance: ModelT) -> ModelT:
        """新增实体并返回（在 UoW 内仅 flush，否则提交）。"""

        async def _op(session: AsyncSession) -> ModelT:
            session.add(instance)
            await session.flush()
            return instance

        return await self._write(_op)

    async def add_batch(self, instances: Sequence[ModelT]) -> builtins.list[ModelT]:
        """批量新增实体。"""

        async def _op(session: AsyncSession) -> builtins.list[ModelT]:
            session.add_all(list(instances))
            await session.flush()
            return list(instances)

        return await self._write(_op)

    async def update_by_id(self, id_value: Any, **values: Any) -> bool:
        """按主键更新字段，返回是否命中记录。"""

        async def _op(session: AsyncSession) -> bool:
            instance = await session.get(self.model, id_value)
            if instance is None:
                return False
            for key, value in values.items():
                setattr(instance, key, value)
            await session.flush()
            return True

        return await self._write(_op)

    async def delete_by_id(self, id_value: Any) -> bool:
        """按主键删除，返回是否命中记录。"""
        pk = self._primary_key()
        stmt = delete(self.model).where(pk == id_value)

        async def _op(session: AsyncSession) -> bool:
            result = await session.execute(stmt)
            # 兼容不同 SQLAlchemy 版本的 rowcount 访问。
            rowcount = getattr(result, "rowcount", 0) or 0
            return bool(rowcount > 0)

        return await self._write(_op)

    async def update(self, *conditions: Any, **values: Any) -> int:
        """按条件批量更新，返回受影响行数。"""
        stmt = update(self.model).where(*conditions).values(**values)

        async def _op(session: AsyncSession) -> int:
            result = await session.execute(stmt)
            return int(getattr(result, "rowcount", 0) or 0)

        return await self._write(_op)


__all__ = ["BaseRepository"]
