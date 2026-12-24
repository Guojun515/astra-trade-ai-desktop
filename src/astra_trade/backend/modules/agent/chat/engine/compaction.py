"""会话历史轻量压缩器（滚动保留最近 N 轮并生成简短摘要）。"""

from __future__ import annotations

from collections.abc import Sequence

from astra_trade.backend.modules.agent.chat.engine.context import estimate_tokens
from astra_trade.backend.modules.agent.models.dto import ChatMessageRecord


def should_compact(
    history: Sequence[ChatMessageRecord],
    *,
    token_threshold: int = 16_000,
    min_messages: int = 24,
) -> bool:
    """判断是否需要触发历史摘要压缩。"""
    if len(history) < min_messages:
        return False
    total = sum(estimate_tokens(m.content) for m in history if m.role in {"user", "assistant"})
    return total >= token_threshold


def compact_history_locally(
    existing_summary: str,
    history: Sequence[ChatMessageRecord],
    *,
    keep_recent: int = 10,
    max_summary_chars: int = 1800,
) -> str:
    """确定性本地摘要兜底（不依赖额外 LLM 调用，也不阻塞主流程）。"""
    older = [m for m in history[:-keep_recent] if m.role in {"user", "assistant"} and m.content]
    if not older:
        return existing_summary
    snippets: list[str] = []
    if existing_summary.strip():
        snippets.append(existing_summary.strip())
    for msg in older[-12:]:
        role_label = "用户" if msg.role == "user" else "助手"
        text = " ".join(msg.content.strip().split())
        if len(text) > 120:
            text = text[:120] + "…"
        snippets.append(f"- {role_label}：{text}")
    merged = "\n".join(snippets)
    if len(merged) > max_summary_chars:
        merged = "…\n" + merged[-max_summary_chars:]
    return merged


__all__ = ["compact_history_locally", "should_compact"]
