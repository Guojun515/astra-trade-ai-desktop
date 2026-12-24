"""AI 任务类型与动态注册表。

不同业务能力模块（如二期舆情分析）可以在启动时向本注册表追加任务类型，
供模型路由器与配置界面动态展示与绑定。
"""

from __future__ import annotations

TASK_MARKET_ANALYSIS = "market_analysis"
TASK_STRATEGY_DECISION = "strategy_decision"
TASK_TOOL_CALL = "tool_call"
TASK_CHAT = "chat"
TASK_CHAT_AUX = "chat_aux"

_BASE_TASKS: tuple[tuple[str, str], ...] = (
    (TASK_MARKET_ANALYSIS, "行情分析"),
    # 持仓监控复用同一次决策步骤，不需要单独的任务绑定。
    (TASK_STRATEGY_DECISION, "策略决策与持仓监控"),
    (TASK_TOOL_CALL, "工具调用 (MCP)"),
    (TASK_CHAT, "对话助手"),
    (TASK_CHAT_AUX, "对话辅助（摘要/标题）"),
)

_TASK_REGISTRY: dict[str, str] = dict(_BASE_TASKS)

# 兼容既有只读常量的历史引用。
AI_TASKS: tuple[tuple[str, str], ...] = _BASE_TASKS
AI_TASK_CODES: tuple[str, ...] = tuple(code for code, _ in _BASE_TASKS)
AI_TASK_LABELS: dict[str, str] = dict(_BASE_TASKS)


def register_ai_task(code: str, label: str) -> None:
    """注册一个可绑定模型的 AI 任务类型。

    Args:
        code: 任务唯一英文编码，例如 ``sentiment_analysis``。
        label: 界面展示的中文名称。
    """
    normalized = code.strip()
    if not normalized:
        raise ValueError("AI 任务编码不能为空")
    _TASK_REGISTRY[normalized] = label.strip() or normalized


def get_ai_tasks() -> tuple[tuple[str, str], ...]:
    """返回当前已注册的全部 ``(code, label)`` 任务列表。"""
    return tuple(_TASK_REGISTRY.items())


def get_ai_task_codes() -> tuple[str, ...]:
    """返回当前已注册的全部任务编码。"""
    return tuple(_TASK_REGISTRY.keys())


def get_ai_task_labels() -> dict[str, str]:
    """返回当前已注册的任务编码到中文名称映射副本。"""
    return dict(_TASK_REGISTRY)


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
