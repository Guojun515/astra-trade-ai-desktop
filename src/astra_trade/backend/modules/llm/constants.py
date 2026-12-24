"""AI 任务注册表与思考强度常量导出。"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from astra_trade.common.domain.ai_tasks import (
    AI_TASK_CODES,
    AI_TASK_LABELS,
    AI_TASKS,
    TASK_CHAT,
    TASK_CHAT_AUX,
    TASK_MARKET_ANALYSIS,
    TASK_STRATEGY_DECISION,
    TASK_TOOL_CALL,
    get_ai_task_codes,
    get_ai_task_labels,
    get_ai_tasks,
    register_ai_task,
)

# OpenAI 兼容协议标准思考强度档位（按从弱到强顺序）。
REASONING_EFFORT_OPTIONS: tuple[tuple[str, str], ...] = (
    ("none", "关闭"),
    ("minimal", "极低"),
    ("low", "低"),
    ("medium", "中"),
    ("high", "高"),
    ("xhigh", "极高"),
)
REASONING_EFFORT_CODES: tuple[str, ...] = tuple(code for code, _ in REASONING_EFFORT_OPTIONS)
REASONING_EFFORT_LABELS: dict[str, str] = dict(REASONING_EFFORT_OPTIONS)
_VALID_EFFORTS: frozenset[str] = frozenset(REASONING_EFFORT_CODES)


def normalize_reasoning_effort(value: Any) -> str:
    """规范化单个思考强度值；空值或非法值统一返回空串（表示不传）。"""
    code = str(value or "").strip().lower()
    return code if code in _VALID_EFFORTS else ""


def normalize_reasoning_efforts(values: Any) -> list[str]:
    """规范化模型可用思考强度列表（去重并保持标准顺序）。"""
    if not isinstance(values, Iterable) or isinstance(values, (str, bytes)):
        return []
    picked = {normalize_reasoning_effort(v) for v in values}
    return [code for code in REASONING_EFFORT_CODES if code in picked]


def resolve_reasoning_effort(
    requested: Any,
    *,
    allowed: Iterable[str] = (),
    default: Any = "",
) -> str:
    """按请求覆盖值、可用列表与模型默认值解析最终 ``reasoning_effort``。"""
    allowed_set = {c for c in (normalize_reasoning_effort(v) for v in allowed) if c}
    req = normalize_reasoning_effort(requested)
    if req and (not allowed_set or req in allowed_set):
        return req
    dft = normalize_reasoning_effort(default)
    if dft and (not allowed_set or dft in allowed_set):
        return dft
    return ""


__all__ = [
    "AI_TASKS",
    "AI_TASK_CODES",
    "AI_TASK_LABELS",
    "REASONING_EFFORT_CODES",
    "REASONING_EFFORT_LABELS",
    "REASONING_EFFORT_OPTIONS",
    "TASK_CHAT",
    "TASK_CHAT_AUX",
    "TASK_MARKET_ANALYSIS",
    "TASK_STRATEGY_DECISION",
    "TASK_TOOL_CALL",
    "get_ai_task_codes",
    "get_ai_task_labels",
    "get_ai_tasks",
    "normalize_reasoning_effort",
    "normalize_reasoning_efforts",
    "register_ai_task",
    "resolve_reasoning_effort",
]
