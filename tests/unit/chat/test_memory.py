"""T18 长期记忆作用域过滤与计划卡片测试。"""

from __future__ import annotations

import json
import os
from typing import Any

import pytest

from astra_trade.backend.modules.agent.chat.engine.context import build_system_prompt
from astra_trade.backend.modules.agent.chat.engine.memory import format_memories_prompt
from astra_trade.backend.modules.agent.chat.engine.planner import PlanStep, build_plan_card


def test_memory_scoping_and_plan_card() -> None:
    """验证禁用/跨账户记忆不会注入，计划卡片结构正确。"""
    memories = [
        {"scope": "global", "category": "style", "content": "回答尽量简明。", "enabled": True},
        {"scope": "account", "account_id": 1, "content": "主账户偏好波段。", "enabled": True},
        {"scope": "account", "account_id": 2, "content": "其他账户隐私。", "enabled": True},
        {"scope": "global", "content": "已停用偏好。", "enabled": False},
    ]
    prompt = format_memories_prompt(memories, account_id=1)
    assert "回答尽量简明" in prompt
    assert "主账户偏好波段" in prompt
    assert "其他账户隐私" not in prompt
    assert "已停用偏好" not in prompt

    sys_prompt = build_system_prompt("基础提示", permission_mode="ask", memories_prompt=prompt)
    assert "主账户偏好波段" in sys_prompt
    assert "系统字段输出格式：标题（字段）" not in build_system_prompt(
        "基础提示", permission_mode="ask"
    )

    card = build_plan_card(
        "BTC 复盘",
        [PlanStep(1, "拉取成交", "get_orders"), PlanStep(2, "导出报表", "export_report")],
    )
    assert card["type"] == "plan"
    assert len(card["steps"]) == 2


@pytest.mark.asyncio
async def test_chat_runtime_memory_crud_and_persistence(tmp_path: Any) -> None:
    """验证 ChatRuntime 长期记忆增删改查、重启恢复与空内容校验。"""
    from astra_trade.backend.modules.agent.chat.service.chat_service import ChatRuntime
    from astra_trade.common.config import get_settings

    store: dict[str, str] = {}

    class _FakeSysConfig:
        async def get(self, key: str) -> str | None:
            return store.get(key)

        async def set(self, key: str, value: str, *, description: str = "") -> None:
            store[key] = value

    settings = get_settings().model_copy(update={"data_dir": tmp_path})
    rt = ChatRuntime(settings=settings, session_factory=object())
    rt._sys_config = _FakeSysConfig()  # type: ignore[assignment]

    with pytest.raises(ValueError, match="不能为空"):
        await rt.create_memory({"content": "   "})

    m1 = await rt.create_memory(
        {"category": "output_format", "scope": "global", "content": "优先用表格汇报"}
    )
    assert m1["memory_id"].startswith("mem_")
    m2 = await rt.create_memory(
        {"category": "trading_habit", "scope": "account", "account_id": 7, "content": "主看 BTC"}
    )
    assert len(rt.list_memories()) == 2

    updated = await rt.update_memory(
        m1["memory_id"], {"content": "优先用精简表格", "enabled": False}
    )
    assert updated["content"] == "优先用精简表格"
    assert updated["enabled"] is False

    # 模拟重启恢复
    rt2 = ChatRuntime(settings=settings, session_factory=object())
    rt2._sys_config = _FakeSysConfig()  # type: ignore[assignment]
    await rt2._load_persisted_chat_memories()
    assert len(rt2.list_memories()) == 2

    assert await rt2.delete_memory(m2["memory_id"]) is True
    assert await rt2.delete_memory("mem_missing") is False
    assert len(rt2.list_memories()) == 1

    # 首次初始化（键不存在）自动种子化默认输出格式记忆；清空后不会强行复活
    empty_store: dict[str, str] = {}

    class _SeedSysConfig:
        async def get(self, key: str) -> str | None:
            return empty_store.get(key)

        async def set(self, key: str, value: str, *, description: str = "") -> None:
            empty_store[key] = value

    rt3 = ChatRuntime(settings=settings, session_factory=object())
    rt3._sys_config = _SeedSysConfig()  # type: ignore[assignment]
    await rt3._load_persisted_chat_memories()
    seeded = rt3.list_memories()
    assert len(seeded) == 1
    assert "自然、简洁的中文叙述为主" in seeded[0]["content"]
    assert "系统字段输出格式：标题（字段）" not in seeded[0]["content"]
    assert await rt3.delete_memory(seeded[0]["memory_id"]) is True

    rt4 = ChatRuntime(settings=settings, session_factory=object())
    rt4._sys_config = _SeedSysConfig()  # type: ignore[assignment]
    await rt4._load_persisted_chat_memories()
    assert rt4.list_memories() == []


@pytest.mark.asyncio
async def test_legacy_default_field_format_memory_migrates_to_natural_style(tmp_path: Any) -> None:
    """旧版默认记忆应迁移为自然中文风格，用户自定义记忆保持不变。"""
    from astra_trade.backend.modules.agent.chat.service.chat_service import ChatRuntime
    from astra_trade.common.config import get_settings

    legacy = [
        {
            "memory_id": "mem_default_field_format",
            "category": "output_format",
            "content": "系统字段输出格式：标题（字段）",
            "scope": "global",
            "account_id": 0,
            "enabled": True,
        },
        {
            "memory_id": "mem_user_custom",
            "category": "style",
            "content": "回答先给结论",
            "scope": "global",
            "account_id": 0,
            "enabled": True,
        },
    ]
    store = {"chat.memories": json.dumps(legacy, ensure_ascii=False)}

    class _FakeSysConfig:
        async def get(self, key: str) -> str | None:
            return store.get(key)

        async def set(self, key: str, value: str, *, description: str = "") -> None:
            store[key] = value

    settings = get_settings().model_copy(update={"data_dir": tmp_path})
    rt = ChatRuntime(settings=settings, session_factory=object())
    rt._sys_config = _FakeSysConfig()  # type: ignore[assignment]
    await rt._load_persisted_chat_memories()

    memories = {m["memory_id"]: m for m in rt.list_memories()}
    assert "自然、简洁的中文叙述为主" in memories["mem_default_field_format"]["content"]
    assert memories["mem_user_custom"]["content"] == "回答先给结论"
    assert "系统字段输出格式：标题（字段）" not in store["chat.memories"]


def test_param_glossary_only_requires_field_name_when_needed() -> None:
    """参数对照表只要求核对/修改时标注一次字段名，不再要求逐项堆叠中英文。"""
    from astra_trade.backend.modules.agent.chat.engine.context import build_param_glossary

    glossary = build_param_glossary(
        [
            {"key": "risk.max_leverage", "title": "最大杠杆"},
            {"key": "risk.max_position_amount", "title": "单策略最大名义仓位"},
        ]
    )
    assert "最大杠杆（max_leverage）" in glossary
    assert "单策略最大名义仓位（max_position_amount）" in glossary
    assert "不要逐项重复中英文名称" in glossary
    assert "统一使用「UI显示名" not in glossary


def test_memory_editor_dialog_validation_and_payload() -> None:
    """MemoryEditorDialog 应拦截空内容并正确输出全局/账户级载荷。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.views.config.agent_config.memory_dialog import MemoryEditorDialog

    app = QApplication.instance() or QApplication([])
    dlg = MemoryEditorDialog(account_id=3, account_label="模拟账户")
    dlg._on_save()
    assert dlg.error_label.isHidden() is False
    dlg.category_combo.setCurrentIndex(dlg.category_combo.findData("output_format"))
    dlg.scope_combo.setCurrentIndex(dlg.scope_combo.findData("account"))
    dlg.content_edit.setPlainText("先给结论再给指标")
    payload = dlg.payload()
    assert payload == {
        "category": "output_format",
        "scope": "account",
        "account_id": 3,
        "content": "先给结论再给指标",
        "enabled": True,
    }
    dlg.deleteLater()
    assert app is not None
