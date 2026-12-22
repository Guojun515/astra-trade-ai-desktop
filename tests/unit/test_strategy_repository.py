"""策略仓储写入顺序回归测试。

生产的 SQLite 连接会执行 ``PRAGMA foreign_keys=ON``；子配置表通过外键指向
``strategy_info``，因此父行必须先于子行落库。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from astra_trade.backend.infra.db.model_registry import Base
from astra_trade.backend.modules.trading.repository.strategy_repository import StrategyRepository
from astra_trade.common.domain.strategy import (
    DirectConfig,
    GridConfig,
    StrategyDefinition,
    StrategyMode,
    StrategyStatus,
)


@pytest_asyncio.fixture
async def fk_session_factory(
    tmp_path: Path,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """创建开启外键约束的临时数据库会话工厂。"""
    database = tmp_path / "fk.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{database.as_posix()}")

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _: Any) -> None:
        """与生产一致地开启外键校验。"""
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_direct_strategy_with_foreign_keys(
    fk_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """开启外键时 DIRECT 策略与子配置应一并写入。"""
    repository = StrategyRepository(fk_session_factory)
    strategy = StrategyDefinition(
        strategy_id="str_fk_direct",
        name="直连策略",
        symbol="BTC-USDT",
        mode=StrategyMode.DIRECT,
        status=StrategyStatus.DRAFT,
        budget=Decimal("1000"),
        direct=DirectConfig(),
    )

    created = await repository.create(strategy)

    assert created.strategy_id == "str_fk_direct"
    assert created.direct is not None
    assert created.direct.direction == "long"


@pytest.mark.asyncio
async def test_create_grid_strategy_with_foreign_keys(
    fk_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """开启外键时 GRID 策略与子配置应一并写入。"""
    repository = StrategyRepository(fk_session_factory)
    strategy = StrategyDefinition(
        strategy_id="str_fk_grid",
        name="网格策略",
        symbol="BTC-USDT",
        mode=StrategyMode.GRID,
        status=StrategyStatus.DRAFT,
        budget=Decimal("1000"),
        grid=GridConfig(),
    )

    created = await repository.create(strategy)

    assert created.strategy_id == "str_fk_grid"
    assert created.grid is not None
    assert created.grid.grid_count == 5


async def _create_direct(
    repository: StrategyRepository,
    strategy_id: str,
    *,
    created_at_ms: int,
) -> None:
    """写入一条带指定创建时间的 DRAFT 策略。"""
    await repository.create(
        StrategyDefinition(
            strategy_id=strategy_id,
            name=strategy_id,
            symbol="BTC-USDT",
            mode=StrategyMode.DIRECT,
            status=StrategyStatus.DRAFT,
            budget=Decimal("1000"),
            direct=DirectConfig(),
            created_at_ms=created_at_ms,
        )
    )


@pytest.mark.asyncio
async def test_list_strategies_orders_by_created_desc(
    fk_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """列表按创建时间倒序；之后的状态更新不会把旧策略顶到最前面。"""
    repository = StrategyRepository(fk_session_factory)
    for index, strategy_id in enumerate(("str_first", "str_second", "str_third")):
        await _create_direct(repository, strategy_id, created_at_ms=1_000 + index * 1_000)

    # 状态同步会刷新 updated_at_ms，排序不应受影响。
    await repository.update_status("str_first", StrategyStatus.RUNNING)

    items = await repository.list_strategies()

    assert [item.strategy_id for item in items] == ["str_third", "str_second", "str_first"]


@pytest.mark.asyncio
async def test_list_strategies_is_stable_for_same_created_at(
    fk_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """同一毫秒创建的策略按 ID 倒序兜底，避免顺序随机。"""
    repository = StrategyRepository(fk_session_factory)
    for strategy_id in ("str_aaa", "str_zzz", "str_mmm"):
        await _create_direct(repository, strategy_id, created_at_ms=5_000)

    items = await repository.list_strategies()

    assert [item.strategy_id for item in items] == ["str_zzz", "str_mmm", "str_aaa"]
