"""对话上下文构建与 Token 估算。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from astra_trade.backend.modules.agent.models.dto import (
    ChatAttachmentRecord,
    ChatMessageRecord,
)

_GLOSSARY_GROUPS: tuple[tuple[str, str], ...] = (
    ("risk.", "风控配置"),
    ("agent.", "Agent 配置"),
    ("setup.", "机会引擎"),
    ("chat.", "对话设置"),
)


def estimate_tokens(text: str) -> int:
    """轻量 Token 估算（中文约 1 字 ≈ 1.5 token，英文约 4 字符 ≈ 1 token）。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(cjk * 1.5 + other / 4.0))


def build_param_glossary(specs: Sequence[Mapping[str, Any]]) -> str:
    """根据 ``settings_registry`` 声明动态生成「UI显示名（代码字段）」对照表。"""
    grouped: dict[str, list[str]] = {label: [] for _, label in _GLOSSARY_GROUPS}
    for spec in specs:
        key = str(spec.get("key") or "").strip()
        title = str(spec.get("title") or "").strip()
        if not key or not title or "<symbol>" in key:
            continue
        for prefix, label in _GLOSSARY_GROUPS:
            if key.startswith(prefix):
                field = key[len(prefix) :]
                grouped[label].append(f"{title}（{field}）")
                break
    lines = [
        "以下是配置项/参数与代码字段对照（仅用于需要精确核对或修改配置时）："
        "日常回答使用自然中文，不要逐项重复中英文名称；仅在用户询问、核对或修改具体配置项时，"
        "在该项首次出现处附一次「中文名（代码字段）」。"
    ]
    for _, label in _GLOSSARY_GROUPS:
        entries = grouped.get(label) or []
        if entries:
            lines.append(f"- {label}：" + "、".join(entries) + "。")
    if len(lines) == 1:
        return ""
    lines.append("表外字段若能明确含义，需要时也按「中文名（字段名）」格式标注一次。")
    return "\n".join(lines)


_PERMISSION_MODE_PROMPTS: dict[str, str] = {
    "read_only": (
        "当前会话权限档位：只读（read_only）。仅可使用只读查询与导出工具，"
        "不得修改任何风控/Agent/对话配置或执行策略写操作；如用户要求修改，请说明当前为只读模式。"
    ),
    "ask": (
        "当前会话权限档位：询问（ask）。已开放配置修改（update_setting）与策略写操作工具。"
        "调用后系统会自动生成待人工确认的提案卡片，并不会立刻生效——"
        "请明确告知用户「已生成确认卡片，点击确认后生效」，不要声称已完成修改。"
        "强制止损（stop_loss_enabled）与 API 凭证属 L4 安全底线，禁止修改。"
    ),
    "auto": (
        "当前会话权限档位：自动（auto）。可直接调用 update_setting 修改非 L4 的 "
        "risk.* / agent.* / setup.* / chat.* 参数，也可直接调用策略创建/调整/停止/平仓工具"
        "（仍受风控预检与强制止损 L4 硬底线约束）。"
        "如果工具返回 action_card / pending_confirm（如实盘 L3 操作），请提醒用户点击确认卡片后生效。"
    ),
}


def build_system_prompt(
    base_prompt: str,
    *,
    account_label: str = "",
    trade_env: str = "demo",
    permission_mode: str = "read_only",
    summary: str = "",
    attachments: Sequence[ChatAttachmentRecord] = (),
    param_glossary: str = "",
    memories_prompt: str = "",
) -> str:
    """拼装系统提示词（附加权限档位说明、固定格式词条、记忆、账户上下文、参数对照表、摘要与附件索引）。"""
    parts = [base_prompt.strip()]
    mode_key = (permission_mode or "read_only").strip().lower()
    parts.append(_PERMISSION_MODE_PROMPTS.get(mode_key, _PERMISSION_MODE_PROMPTS["read_only"]))
    if memories_prompt.strip():
        parts.append(memories_prompt.strip())
    if param_glossary.strip():
        parts.append(param_glossary.strip())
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
