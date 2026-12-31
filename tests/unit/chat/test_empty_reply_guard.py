"""ReadonlyChatGraph 空回复防静默中断兜底测试。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import pytest

from astra_trade.backend.modules.agent.chat.engine import ReadonlyChatGraph
from astra_trade.backend.modules.agent.tools.common import ToolRegistry
from astra_trade.backend.modules.agent.tools.service import ToolService
from astra_trade.backend.modules.llm.adapters import ChatStreamEvent


class _ReasoningOnlyClient:
    model = "deepseek-v4.1-flash-1214"

    def __init__(self, *, reasoning: str = "Let me call ToolSearch.") -> None:
        self._reasoning = reasoning

    async def stream_chat(
        self,
        _messages: Sequence[Mapping[str, Any]],
        **_kwargs: Any,
    ) -> AsyncIterator[ChatStreamEvent]:
        if self._reasoning:
            yield ChatStreamEvent(type="reasoning", text=self._reasoning, model=self.model)
        yield ChatStreamEvent(
            type="done",
            finish_reason="stop",
            prompt_tokens=100,
            completion_tokens=42,
            model=self.model,
        )


@pytest.mark.asyncio
async def test_empty_reply_with_reasoning_emits_diagnostic_hint() -> None:
    """模型只返回思考、无正文且无工具调用时，应推送明确的中文诊断提示。"""
    events: list[dict[str, Any]] = []

    async def _emit(ev: dict[str, Any]) -> None:
        events.append(ev)

    graph = ReadonlyChatGraph(
        client=_ReasoningOnlyClient(),  # type: ignore[arg-type]
        tool_service=ToolService(ToolRegistry()),
        emit=_emit,
    )
    res = await graph.run([{"role": "user", "content": "对最近的数据进行分析"}])
    assert "未输出正文或工具调用" in res["content"]
    assert "finish_reason=stop" in res["content"]
    assert "completion_tokens=42" in res["content"]
    assert any(ev.get("type") == "delta" and "ToolSearch" in str(ev.get("text")) for ev in events)


@pytest.mark.asyncio
async def test_empty_reply_without_reasoning_emits_generic_hint() -> None:
    """模型完全空响应时，也应返回可读诊断提示而不是静默空消息。"""
    graph = ReadonlyChatGraph(
        client=_ReasoningOnlyClient(reasoning=""),  # type: ignore[arg-type]
        tool_service=ToolService(ToolRegistry()),
    )
    res = await graph.run([{"role": "user", "content": "hello"}])
    assert "未返回任何正文或工具调用" in res["content"]
    assert "finish_reason=stop" in res["content"]
