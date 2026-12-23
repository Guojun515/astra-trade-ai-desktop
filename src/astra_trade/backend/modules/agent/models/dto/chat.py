"""Agent 对话子域 DTO。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class ChatSessionRecord:
    """对话会话 DTO。"""

    session_id: str
    title: str = "新对话"
    pinned: bool = False
    archived: bool = False
    exchange_id: int = 0
    account_id: int = 0
    account_label: str = ""
    trade_env: str = "demo"
    model_id: str = ""
    permission_mode: str = "read_only"
    active_skills: tuple[str, ...] = ()
    summary: str = ""
    token_used: int = 0
    created_at_ms: int = 0
    updated_at_ms: int = 0


@dataclass(frozen=True, slots=True)
class ChatMessageRecord:
    """对话消息 DTO。"""

    message_id: str
    session_id: str
    role: str
    content: str = ""
    reasoning: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_call_id: str = ""
    attachments: list[dict[str, Any]] = field(default_factory=list)
    cards: list[dict[str, Any]] = field(default_factory=list)
    model_id: str = ""
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    status: str = "done"
    error: str = ""
    created_at_ms: int = 0


@dataclass(frozen=True, slots=True)
class ChatAttachmentRecord:
    """附件元数据 DTO。"""

    attachment_id: str
    session_id: str
    filename: str
    mime_type: str = ""
    file_ext: str = ""
    size_bytes: int = 0
    sha256: str = ""
    storage_path: str = ""
    parse_status: str = "pending"
    parse_error: str = ""
    chunk_count: int = 0
    char_count: int = 0
    expires_at_ms: int | None = None
    created_at_ms: int = 0


@dataclass(frozen=True, slots=True)
class ChatChunkHit:
    """FTS5 附件分块检索命中项。"""

    attachment_id: str
    session_id: str
    chunk_index: int
    title: str
    content: str
    score: float = 0.0


@dataclass(frozen=True, slots=True)
class ChatDatasetRecord:
    """本地数据集句柄 DTO。"""

    dataset_id: str
    session_id: str
    name: str
    source_tool: str
    file_path: str
    schema: list[dict[str, Any]] = field(default_factory=list)
    row_count: int = 0
    expires_at_ms: int | None = None
    created_at_ms: int = 0


@dataclass(frozen=True, slots=True)
class ChatExportRecord:
    """导出文件记录 DTO。"""

    export_id: str
    session_id: str
    format: str
    title: str
    file_path: str
    size_bytes: int = 0
    row_count: int = 0
    redacted: bool = True
    expires_at_ms: int | None = None
    created_at_ms: int = 0


__all__ = [
    "ChatAttachmentRecord",
    "ChatChunkHit",
    "ChatDatasetRecord",
    "ChatExportRecord",
    "ChatMessageRecord",
    "ChatSessionRecord",
]
