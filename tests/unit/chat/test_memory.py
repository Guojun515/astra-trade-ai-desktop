"""T18 长期记忆作用域过滤与计划卡片测试。"""

from __future__ import annotations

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

    card = build_plan_card(
        "BTC 复盘",
        [PlanStep(1, "拉取成交", "get_orders"), PlanStep(2, "导出报表", "export_report")],
    )
    assert card["type"] == "plan"
    assert len(card["steps"]) == 2
