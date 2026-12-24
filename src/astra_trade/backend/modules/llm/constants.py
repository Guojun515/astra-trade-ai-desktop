"""AI 任务注册表导出。"""

from __future__ import annotations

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

__all__ = [
    "AI_TASKS",
    "AI_TASK_CODES",
    "AI_TASK_LABELS",
    "TASK_CHAT",
    "TASK_CHAT_AUX",
    "TASK_MARKET_ANALYSIS",
    "TASK_STRATEGY_DECISION",
    "TASK_TOOL_CALL",
    "get_ai_task_codes",
    "get_ai_task_labels",
    "get_ai_tasks",
    "register_ai_task",
]
