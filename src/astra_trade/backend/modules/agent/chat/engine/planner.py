"""T18 复杂多步研究任务计划模式（先展示步骤卡片再执行）。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class PlanStep:
    """计划中的单个步骤。"""

    step_id: int
    title: str
    tool_hint: str = ""
    status: str = "pending"

    def to_dict(self) -> dict[str, Any]:
        """转为卡片 JSON 字典。"""
        return {
            "step_id": self.step_id,
            "title": self.title,
            "tool_hint": self.tool_hint,
            "status": self.status,
        }


def build_plan_card(title: str, steps: Sequence[PlanStep]) -> dict[str, Any]:
    """构建供前端展示的计划卡片载荷。"""
    return {
        "type": "plan",
        "title": title.strip() or "执行计划",
        "steps": [step.to_dict() for step in steps],
    }


__all__ = ["PlanStep", "build_plan_card"]
