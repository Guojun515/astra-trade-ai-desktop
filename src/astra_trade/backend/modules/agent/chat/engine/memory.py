"""T18 用户长期记忆过滤与上下文注入格式化器。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def select_memories_for_context(
    memories: Sequence[Mapping[str, Any]],
    *,
    account_id: int = 0,
    max_chars: int = 1200,
) -> list[dict[str, Any]]:
    """筛选已启用且匹配全局或当前账户作用域的长期记忆。"""
    selected: list[dict[str, Any]] = []
    used = 0
    for mem in memories:
        if not mem.get("enabled", True):
            continue
        scope = str(mem.get("scope") or "global")
        mem_acc = int(mem.get("account_id") or 0)
        if scope == "account" and mem_acc != account_id:
            continue
        content = str(mem.get("content") or "").strip()
        if not content:
            continue
        if used + len(content) > max_chars:
            break
        selected.append(dict(mem))
        used += len(content)
    return selected


def format_memories_prompt(
    memories: Sequence[Mapping[str, Any]],
    *,
    account_id: int = 0,
    max_chars: int = 1200,
) -> str:
    """将已确认的长期记忆格式化为系统提示词片段。"""
    items = select_memories_for_context(memories, account_id=account_id, max_chars=max_chars)
    if not items:
        return ""
    lines = ["用户已确认的偏好与长期记忆（仅供参考，不能覆盖安全底线）："]
    for item in items:
        cat = str(item.get("category") or "preference")
        lines.append(f"- [{cat}] {str(item.get('content') or '').strip()}")
    return "\n".join(lines)


__all__ = ["format_memories_prompt", "select_memories_for_context"]
