"""基础设施层测试：泛型仓储、事务上下文与按 channel 隔离的事件总线。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import String
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.backend.infra.db.base import Base
from astra_trade.backend.infra.db.base_repository import BaseRepository
from astra_trade.backend.infra.db.unit_of_work import unit_of_work
from astra_trade.backend.infra.db.writer import DatabaseWriter
from astra_trade.backend.infra.events.bus import EventHub


class DemoItem(Base):
    """用于测试泛型仓储的临时实体。"""

    __tablename__ = "test_demo_item"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64))


class DemoRepository(BaseRepository[DemoItem]):
    """绑定 DemoItem 的测试仓储。"""

    model = DemoItem


@pytest.fixture
async def factory(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """创建带 DemoItem 表的临时 SQLite 会话工厂。"""
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'infra.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield session_factory
    finally:
        await engine.dispose()


async def test_base_repository_crud(factory: async_sessionmaker[AsyncSession]) -> None:
    """泛型仓储支持新增、查询、游标分页、更新与删除。"""
    repo = DemoRepository(factory)
    created = await repo.add(DemoItem(name="a"))
    await repo.add_batch([DemoItem(name="b"), DemoItem(name="c")])

    assert created.id > 0
    assert (await repo.get_by_id(created.id)) is not None
    assert await repo.count() == 3
    assert await repo.exists(DemoItem.name == "b")
    assert [item.name for item in await repo.list(order_by=DemoItem.id)] == ["a", "b", "c"]
    cursor_page = await repo.list_cursor(limit=2)
    assert [item.name for item in cursor_page] == ["a", "b"]
    next_page = await repo.list_cursor(limit=2, after=cursor_page[-1].id)
    assert [item.name for item in next_page] == ["c"]

    assert await repo.update_by_id(created.id, name="a2") is True
    assert (await repo.get_by_id(created.id)).name == "a2"  # type: ignore[union-attr]
    assert await repo.delete_by_id(created.id) is True
    assert await repo.get_by_id(created.id) is None


async def test_unit_of_work_nested_and_rollback(factory: async_sessionmaker[AsyncSession]) -> None:
    """嵌套 UoW 复用同一会话并仅由最外层提交，异常时回滚。"""
    repo = DemoRepository(factory)
    async with unit_of_work(factory) as outer, unit_of_work(factory) as inner:
        assert outer is inner
        await repo.add(DemoItem(name="ok"))
    assert await repo.count() == 1

    with pytest.raises(RuntimeError):
        async with unit_of_work(factory):
            await repo.add(DemoItem(name="rollback"))
            raise RuntimeError("boom")
    assert await repo.count() == 1


async def test_database_writer_retries_on_locked_and_does_not_retry_other_errors() -> None:
    """写协调器仅重试 SQLite 锁冲突，并在重试后成功返回。"""
    writer = DatabaseWriter(max_retries=3, base_delay=0.0)
    attempts = 0

    async def locked_then_ok() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise OperationalError("COMMIT", {}, Exception("database is locked"))
        return "ok"

    assert await writer.run(locked_then_ok) == "ok"
    assert attempts == 3

    non_lock_attempts = 0

    async def non_lock_error() -> str:
        nonlocal non_lock_attempts
        non_lock_attempts += 1
        raise OperationalError("SELECT", {}, Exception("syntax error"))

    with pytest.raises(OperationalError):
        await writer.run(non_lock_error)
    assert non_lock_attempts == 1


async def test_event_hub_channel_isolation() -> None:
    """不同 channel 独立容量、独立投递，慢 channel 丢弃最旧事件。"""
    hub = EventHub(queue_size=5, channel_sizes={"market": 1})
    status_queue = hub.subscribe("status")
    market_queue = hub.subscribe("market")

    await hub.publish({"seq": 1}, channel="market")
    await hub.publish({"seq": 2}, channel="market")
    await hub.publish({"type": "ok"}, channel="status")

    assert await status_queue.get() == {"type": "ok"}
    assert status_queue.empty()
    assert await market_queue.get() == {"seq": 2}
    assert market_queue.empty()
    assert hub.subscriber_count("market") == 1
    hub.unsubscribe(market_queue)
    assert hub.subscriber_count("market") == 0


async def test_business_repository_honors_unit_of_work(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    """业务仓储写入经 unit_of_work 共用事务：异常时整体回滚。"""
    from astra_trade.backend.modules.system.repository.system_repository import (
        SystemConfigRepository,
    )

    repo = SystemConfigRepository(factory)
    with pytest.raises(RuntimeError):
        async with unit_of_work(factory):
            await repo.set("ui.theme", "dark")
            raise RuntimeError("boom")
    assert await repo.get("ui.theme") is None

    async with unit_of_work(factory):
        await repo.set("ui.theme", "dark")
    assert await repo.get("ui.theme") == "dark"
