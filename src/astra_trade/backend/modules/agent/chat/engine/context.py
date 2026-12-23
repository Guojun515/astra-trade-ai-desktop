"""对话上下文构建与 Token 估算。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from astra_trade.backend.modules.agent.models.dto import (
    ChatAttachmentRecord,
    ChatMessageRecord,
)


def estimate_tokens(text: str) -> int:
    """轻量 Token 估算（中文约 1 字 ≈ 1.5 token，英文约 4 字符 ≈ 1 token）。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(cjk * 1.5 + other / 4.0))


def build_system_prompt(
    base_prompt: str,
    *,
    account_label: str = "",
    trade_env: str = "demo",
    summary: str = "",
    attachments: Sequence[ChatAttachmentRecord] = (),
) -> str:
    """拼装系统提示词（附加账户上下文、历史摘要与附件索引提示）。"""
    parts = [base_prompt.strip()]
    env_label = "实盘" if trade_env == "live" else "模拟盘"
    if account_label:
        parts.append(f"当前会话关联账户：{account_label}（{env_label}）。")
    else:
        parts.append(f"当前会话环境：{env_label}。")
    if summary.strip():
        parts.append(f"此前对话摘要：\n{summary.strip()}")
    if attachments:
        doc_lines: list[str] = []
        img_lines: list[str] = []
        for att in attachments:
            if att.file_ext.lower() in {"png", "jpg", "jpeg", "webp"}:
                img_lines.append(
                    f"- {att.filename}（attachment_id={att.attachment_id}，图片={att.file_ext}）"
                )
            else:
                doc_lines.append(
                    f"- {att.filename}（attachment_id={att.attachment_id}，类型={att.file_ext}，"
                    f"状态={att.parse_status}，分块={att.chunk_count}）"
                )
        if doc_lines:
            parts.append(
                "当前会话已上传文档（如需查阅请调用 read_document / search_document）：\n"
                + "\n".join(doc_lines)
            )
        if img_lines:
            parts.append(
                "当前会话已上传图片附件（支持视觉的模型将直接收到图片内容）：\n"
                + "\n".join(img_lines)
            )
    return "\n\n".join(p for p in parts if p)


def build_llm_messages(
    system_prompt: str,
    history: Sequence[ChatMessageRecord],
    *,
    max_history_tokens: int = 12_000,
) -> list[dict[str, Any]]:
    """把系统提示与历史消息裁剪为符合预算的 OpenAI 消息列表。"""
    selected: list[dict[str, Any]] = []
    used = estimate_tokens(system_prompt)
    for msg in reversed(history):
        if msg.role not in {"user", "assistant"}:
            continue
        content = msg.content or ""
        if not content.strip():
            continue
        cost = estimate_tokens(content)
        if selected and used + cost > max_history_tokens:
            break
        selected.append({"role": msg.role, "content": content})
        used += cost
    selected.reverse()
    return [{"role": "system", "content": system_prompt}, *selected]


__all__ = ["build_llm_messages", "build_system_prompt", "estimate_tokens"]
