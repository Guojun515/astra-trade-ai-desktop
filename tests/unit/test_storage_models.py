"""存储模型与数据库结构测试。"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from astra_trade.backend.infra.db.model_registry import Base, SysConfig


def test_sys_config_metadata() -> None:
    """验证 SysConfig 的表名与 key 字段唯一约束符合预期。"""
    table = Base.metadata.tables["sys_config"]
    assert SysConfig.__tablename__ == "sys_config"
    assert "key" in table.columns
    assert table.columns["key"].unique is True


@pytest.mark.asyncio
async def test_schema_can_be_created() -> None:
    """验证所有模型元数据能在内存 SQLite 中成功建表。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    await engine.dispose()
