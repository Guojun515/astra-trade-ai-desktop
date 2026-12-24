"""``sys_config`` UI 设置持久化测试。"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.system.repository.system_repository import SystemConfigRepository


async def test_ui_theme_is_persisted_in_sys_config(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证主题写入 sys_config 并可重新读取。"""
    repository = SystemConfigRepository(session_factory)
    assert await repository.get("ui.theme") is None

    await repository.set("ui.theme", "dark", description="AstraTrade UI theme")
    assert await repository.get("ui.theme") == "dark"
    assert await repository.get_prefix("ui.") == {"ui.theme": "dark"}

    await repository.set("ui.theme", "light")
    assert await repository.get("ui.theme") == "light"
    assert await repository.get_prefix("ui.") == {"ui.theme": "light"}
