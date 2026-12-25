"""LLM 客户端协议（含对话流式与工具调用协议）。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from astra_trade.backend.modules.llm.models.dto import ModelResponse

ChatStreamEventType = Literal["delta", "reasoning", "tool_call", "usage", "done"]


@dataclass(frozen=True, slots=True)
class ToolCallRequest:
    """模型发起的单次工具调用请求。"""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    raw_arguments: str = ""


@dataclass(frozen=True, slots=True)
class ChatStreamEvent:
    """流式对话输出事件。"""

    type: ChatStreamEventType
    text: str = ""
    tool_call: ToolCallRequest | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    finish_reason: str = ""
    model: str = ""


@dataclass(frozen=True, slots=True)
class ChatTurnResult:
    """单轮流式对话聚合结果。"""

    content: str
    reasoning: str = ""
    tool_calls: tuple[ToolCallRequest, ...] = ()
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    finish_reason: str = ""


class LlmClient(Protocol):
    """LLM 客户端协议。"""

    model: str

    async def complete(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        response_format: bool = True,
        allow_empty: bool = False,
        reasoning_effort: str | None = None,
    ) -> ModelResponse:
        """调用模型并返回标准化响应。"""
        ...


class ChatLlmClient(Protocol):
    """支持流式输出与 Function Calling 的对话 LLM 客户端协议。"""

    model: str

    def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        supports_tools: bool = True,
        supports_stream: bool = True,
        reasoning_effort: str | None = None,
    ) -> AsyncIterator[ChatStreamEvent]:
        """流式调用模型，逐块产出正文/思考/工具调用/用量事件。"""
        ...


__all__ = [
    "ChatLlmClient",
    "ChatStreamEvent",
    "ChatStreamEventType",
    "ChatTurnResult",
    "LlmClient",
    "ToolCallRequest",
]
