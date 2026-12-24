"""Pytest 全局配置。"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from astra_trade.backend.infra.db.model_registry import Base
from astra_trade.backend.modules.trading.repository.trading_repository import TradingRepository


def pytest_configure(config: pytest.Config) -> None:
    """在测试会话启动时写入默认环境变量。

    Args:
        config: Pytest 传入的全局配置对象。
    """
    os.environ.setdefault("ASTRA_ENVIRONMENT", "test")
    os.environ.setdefault("ASTRA_LOG_LEVEL", "WARNING")


@pytest_asyncio.fixture
async def session_factory(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """创建临时 SQLite 数据库与会话工厂。"""
    database = tmp_path / "test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{database.as_posix()}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def repository(
    session_factory: async_sessionmaker[AsyncSession],
) -> TradingRepository:
    """返回绑定临时数据库的交易仓储。"""
    return TradingRepository(session_factory)
