"""多提示词注册、条件组合与数据库覆盖测试。"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.agent.prompts.composer import PromptComposer
from astra_trade.backend.modules.agent.prompts.registry import PromptRegistry, PromptValidationError
from astra_trade.backend.modules.agent.prompts.section import (
    PromptEditableMode,
    PromptKind,
    PromptSection,
    matches_when,
)
from astra_trade.backend.modules.agent.repository.prompt_repository import PromptRepository


def test_builtin_prompts_compose_regular_and_reverse_probe() -> None:
    """内置 .md 片段按常规与反向研判场景正确组合，并输出版本与哈希。"""
    composer = PromptComposer()

    regular = composer.compose(
        "agent.decision",
        reason="scheduled",
        variables={"tool_specs": "[]"},
    )
    assert "安全边界（不可违反）" in regular.content
    assert "只读工具说明（JSON Schema）：\n[]" in regular.content
    assert "平仓后的反向研判" not in regular.content
    assert "range_position_pct > 80" not in regular.content
    assert len(regular.prompt_hash) == 16
    assert {v["key"] for v in regular.versions} == {
        "decision.role",
        "decision.safety",
        "decision.strategy",
        "decision.output",
        "scenario.position_monitor",
    }

    reverse = composer.compose(
        "agent.decision",
        reason="reverse_probe",
        variables={"tool_specs": "[]"},
    )
    assert "平仓后的反向研判" in reverse.content
    assert reverse.prompt_hash != regular.prompt_hash
    assert "scenario.reverse_probe" in {v["key"] for v in reverse.versions}


def test_when_matcher_and_override_validation() -> None:
    """校验声明式条件、锁定片段保护与必填占位符校验。"""
    assert matches_when("always")
    assert matches_when("reason:sentiment_event", reason="sentiment_event")
    assert not matches_when("reason:sentiment_event", reason="scheduled")
    assert matches_when(
        "section_present:sentiment && trade_mode_in:AUTO,GRID",
        trade_mode="GRID",
        present_sections={"sentiment"},
    )
    assert not matches_when(
        "section_present:sentiment && trade_mode:DIRECT",
        trade_mode="GRID",
        present_sections={"sentiment"},
    )

    registry = PromptRegistry()
    with pytest.raises(PromptValidationError, match="已锁定"):
        registry.apply_override("decision.safety", "hack")

    registry.register(
        PromptSection(
            key="custom.guide",
            target="agent.decision",
            kind=PromptKind.CAPABILITY,
            order=10,
            template="包含 ${tool_specs}",
            required_vars=("tool_specs",),
        )
    )
    with pytest.raises(PromptValidationError, match="缺少必需变量"):
        registry.apply_override("custom.guide", "没有变量")

    updated = registry.apply_override(
        "decision.role", "附加一条规则", mode=PromptEditableMode.APPEND
    )
    assert updated.customized is True
    assert updated.version == 3
    assert "附加一条规则" in updated.template


async def test_prompt_repository_crud(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证 PromptRepository 的覆盖保存、版本递增与恢复默认。"""
    repo = PromptRepository(session_factory)
    assert await repo.list_overrides() == []

    first = await repo.upsert_override("decision.role", "自定义角色 v1")
    assert first["version"] == 1

    second = await repo.upsert_override("decision.role", "自定义角色 v2", mode="append")
    assert second["version"] == 2
    assert second["mode"] == "append"

    items = await repo.list_overrides()
    assert len(items) == 1
    assert await repo.delete_override("decision.role") is True
    assert await repo.list_overrides() == []


def test_apply_overrides_skips_invalid_entries_and_continues() -> None:
    """批量应用覆盖时单条非法记录被跳过，其余合法记录仍生效。"""
    registry = PromptRegistry()
    safety_before = registry.get("decision.safety").template

    failed = registry.apply_overrides(
        [
            {"key": "decision.role", "content": "坏模式", "mode": "unknown", "version": 2},
            {"key": "decision.role", "content": "有效覆盖", "mode": "replace", "version": 3},
            {"key": "decision.safety", "content": "hack", "mode": "replace", "version": 2},
            {"key": "unknown.key", "content": "忽略", "mode": "replace", "version": 1},
        ]
    )

    assert [key for key, _ in failed] == ["decision.role"]
    assert "unknown" in failed[0][1]
    assert registry.get("decision.role").template == "有效覆盖"
    assert registry.get("decision.role").customized is True
    assert registry.get("decision.role").version == 3
    assert registry.get("decision.safety").template == safety_before
