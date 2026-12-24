"""系统参数注册表、变更留痕与回滚测试。"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.system.repository.config_change_repository import (
    ConfigChangeLogRepository,
)
from astra_trade.backend.modules.system.service import (
    config_change_service,
    system_service,
)
from astra_trade.backend.modules.system.service.config_change_service import (
    ConfigChangeNotFoundError,
    ConfigChangeRollbackError,
    list_config_changes,
    list_setting_registry,
    record_config_change,
    register_default_rollback_handlers,
    register_rollback_handler,
    rollback_config_change,
)


class _FakeSystemConfigRepository:
    """内存版 sys_config 仓储，供 UI 设置留痕与回滚测试使用。"""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def get(self, key: str, default: str | None = None) -> str | None:
        return self.values.get(key, default)

    async def get_prefix(self, prefix: str) -> dict[str, str]:
        return {key: value for key, value in self.values.items() if key.startswith(prefix)}

    async def set(self, key: str, value: str, *, description: str | None = None) -> str:
        self.values[key] = value
        return value


def test_setting_registry_lists_specs_and_filters() -> None:
    """参数注册表返回声明表规格，并支持按作用域与配置键过滤。"""
    items = list_setting_registry()
    keys = {item["key"] for item in items}
    assert "risk.max_position_amount" in keys
    assert "ui.theme" in keys
    assert "chat.daily_token_budget" in keys

    symbol_items = list_setting_registry(scope="symbol")
    assert symbol_items
    assert all(item["scope"] == "symbol" for item in symbol_items)

    single = list_setting_registry(config_key="ui.theme")
    assert len(single) == 1
    assert single[0]["risk_direction"] == "neutral"


async def test_record_and_list_config_changes_classifies_risk(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """变更留痕记录旧值/新值并按声明表识别风险级别。"""
    monkeypatch.setattr(
        config_change_service,
        "_config_change_repository",
        lambda: ConfigChangeLogRepository(session_factory),
    )

    saved = await record_config_change(
        "risk.max_position_amount",
        "1000",
        "2000",
        reason="test",
        changed_by="alice",
    )
    assert saved["config_key"] == "risk.max_position_amount"
    assert saved["old_value"] == "1000"
    assert saved["new_value"] == "2000"
    assert saved["risk_level"] == "L3"
    assert saved["status"] == "applied"

    rows = await list_config_changes()
    assert len(rows) == 1
    assert rows[0]["changed_by"] == "alice"

    filtered = await list_config_changes(config_key="ui.theme")
    assert filtered == []


async def test_rollback_invokes_handler_and_marks_record(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回滚调用对应前缀处理器恢复旧值，并标记记录状态。"""
    monkeypatch.setattr(
        config_change_service,
        "_config_change_repository",
        lambda: ConfigChangeLogRepository(session_factory),
    )
    called: list[tuple[str, Any]] = []

    async def handler(key: str, old_value: Any) -> None:
        called.append((key, old_value))

    register_rollback_handler("demo.", handler)
    saved = await record_config_change("demo.switch", True, False, reason="test")
    change_id = int(saved["id"])

    rolled = await rollback_config_change(change_id, rolled_back_by="bob")
    assert called == [("demo.switch", True)]
    assert rolled["status"] == "rolled_back"
    assert rolled["rolled_back_by"] == "bob"
    assert rolled["rolled_back_at_ms"] is not None

    with pytest.raises(ConfigChangeRollbackError, match="已回滚"):
        await rollback_config_change(change_id)

    with pytest.raises(ConfigChangeNotFoundError):
        await rollback_config_change(999999)

    unsupported = await record_config_change("unknown.key", "a", "b")
    with pytest.raises(ConfigChangeRollbackError, match="不支持自动回滚"):
        await rollback_config_change(int(unsupported["id"]))


async def test_ui_settings_changes_are_recorded_and_rollback_restores(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """UI 设置写入会生成变更留痕，默认回滚处理器可恢复旧值。"""
    register_default_rollback_handlers()
    monkeypatch.setattr(
        config_change_service,
        "_config_change_repository",
        lambda: ConfigChangeLogRepository(session_factory),
    )
    fake_sys_repo = _FakeSystemConfigRepository()
    monkeypatch.setattr(
        system_service,
        "_system_config_repository",
        lambda: fake_sys_repo,
    )

    saved = await system_service.update_ui_settings({"theme": "dark"})
    assert saved["theme"] == "dark"

    rows = await list_config_changes(config_key="ui.theme")
    assert len(rows) == 1
    assert rows[0]["old_value"] == "light"
    assert rows[0]["new_value"] == "dark"
    assert rows[0]["risk_level"] == "L1"

    rolled = await rollback_config_change(int(rows[0]["id"]), rolled_back_by="tester")
    assert rolled["status"] == "rolled_back"
    assert fake_sys_repo.values["ui.theme"] == "light"
