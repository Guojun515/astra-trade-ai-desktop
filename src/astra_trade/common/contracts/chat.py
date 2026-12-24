"""对话模式跨进程共享契约（桌面端与后台共用）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ChatSessionCreateDTO(BaseModel):
    """创建会话请求。"""

    title: str = "新对话"
    exchange_id: int = 0
    account_id: int = 0
    account_label: str = ""
    trade_env: str = "demo"
    model_id: str = ""


class ChatSessionUpdateDTO(BaseModel):
    """更新会话请求。"""

    title: str | None = None
    pinned: bool | None = None
    archived: bool | None = None
    model_id: str | None = None


class ChatMessageSendDTO(BaseModel):
    """发送消息请求。"""

    content: str
    attachment_ids: list[str] = Field(default_factory=list)
    model_id: str | None = None


class ChatStreamEventDTO(BaseModel):
    """``WS /ws/chat`` 推送事件契约。"""

    type: str
    session_id: str = ""
    run_id: str = ""
    text: str = ""
    call_id: str = ""
    name: str = ""
    status: str = ""
    error: str = ""
    latency_ms: int = 0
    message: dict[str, Any] | None = None


__all__ = [
    "ChatMessageSendDTO",
    "ChatSessionCreateDTO",
    "ChatSessionUpdateDTO",
    "ChatStreamEventDTO",
]
