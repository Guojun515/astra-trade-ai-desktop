"""P0 只读对话循环集成测试：工具过滤、隔离、写工具拒绝与取消。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import pytest

from astra_trade.backend.modules.agent.chat.engine import ReadonlyChatGraph
from astra_trade.backend.modules.agent.tools.builtin.chat import ChatToolDeps, build_chat_tools
from astra_trade.backend.modules.agent.tools.common import ToolDefinition, ToolRegistry
from astra_trade.backend.modules.agent.tools.service import ToolService
from astra_trade.backend.modules.llm.adapters import ChatStreamEvent, ToolCallRequest


class _FakeChatClient:
    def __init__(self, turns: list[list[ChatStreamEvent]]) -> None:
        self._turns = turns
        self.seen_tools: list[list[str]] = []
        self.model = "fake-chat"

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        supports_tools: bool = True,
        supports_stream: bool = True,
    ) -> AsyncIterator[ChatStreamEvent]:
        self.seen_tools.append([t["function"]["name"] for t in (tools or [])])
        events = self._turns.pop(0)
        for ev in events:
            yield ev


@pytest.mark.asyncio
async def test_readonly_graph_filters_write_tools_and_blocks_write_calls(tmp_path: Any) -> None:
    """验证只读对话图过滤写工具、隔离 chat 专用工具并拒绝越权写调用。"""
    reg = ToolRegistry()
    write_called = False

    async def _ticker(_: Mapping[str, Any]) -> dict[str, Any]:
        return {"symbol": "BTC-USDT", "last": "68000"}

    async def _execute_trade(_: Mapping[str, Any]) -> dict[str, Any]:
        nonlocal write_called
        write_called = True
        return {"ok": True}

    reg.register(ToolDefinition("get_ticker", "查询行情", _ticker, risk_level="L0"))
    reg.register(ToolDefinition("execute_trade", "开仓", _execute_trade, risk_level="L2"))
    for t in build_chat_tools(
        ChatToolDeps(exports_dir=tmp_path / "exp", datasets_dir=tmp_path / "ds")
    ).definitions():
        reg.register(t)

    tool_service = ToolService(reg)
    # 确认对话专用工具对 report 完全不可见
    report_names = {spec["name"] for spec in tool_service.specs(scope="report")}
    assert "fetch_url" not in report_names
    assert "export_table" not in report_names

    # 模型先尝试调用写工具 execute_trade（被拒），再调用只读 get_ticker，最后回答
    client = _FakeChatClient(
        [
            [
                ChatStreamEvent(type="reasoning", text="尝试查询"),
                ChatStreamEvent(
                    type="tool_call",
                    tool_call=ToolCallRequest(id="c1", name="execute_trade", arguments={}),
                ),
                ChatStreamEvent(
                    type="tool_call",
                    tool_call=ToolCallRequest(
                        id="c2", name="get_ticker", arguments={"symbol": "BTC-USDT"}
                    ),
                ),
                ChatStreamEvent(type="done", finish_reason="tool_calls"),
            ],
            [
                ChatStreamEvent(type="delta", text="当前 BTC 价格 68000，只读模式不能下单。"),
                ChatStreamEvent(type="usage", prompt_tokens=20, completion_tokens=15),
                ChatStreamEvent(type="done", finish_reason="stop"),
            ],
        ]
    )
    emitted: list[dict[str, Any]] = []

    async def _emit(ev: dict[str, Any]) -> None:
        emitted.append(ev)

    graph = ReadonlyChatGraph(client=client, tool_service=tool_service, emit=_emit)
    result = await graph.run([{"role": "user", "content": "查 BTC 并开仓"}])

    assert write_called is False
    # 写工具根本不会出现在传给模型的 tools schema 中
    assert "execute_trade" not in client.seen_tools[0]
    assert "get_ticker" in client.seen_tools[0]
    assert "fetch_url" in client.seen_tools[0]
    assert result["tool_calls"][0]["status"] == "error"
    assert result["tool_calls"][1]["status"] == "ok"
    assert "68000" in result["content"]
    assert result["prompt_tokens"] == 20
    assert result["completion_tokens"] == 15
    assert any(e["type"] == "reasoning" for e in emitted)
    assert any(e["type"] == "tool_end" for e in emitted)


@pytest.mark.asyncio
async def test_readonly_graph_forces_summary_when_tool_cap_hit() -> None:
    """达到工具调用上限且尚无正文时，强制触发无工具收尾总结，避免空白气泡。"""
    reg = ToolRegistry()

    async def _ticker(_: Mapping[str, Any]) -> dict[str, Any]:
        return {"symbol": "BTC-USDT", "last": "68000"}

    reg.register(ToolDefinition("get_ticker", "查询行情", _ticker, risk_level="L0"))
    tool_service = ToolService(reg)

    client = _FakeChatClient(
        [
            [
                ChatStreamEvent(
                    type="tool_call",
                    tool_call=ToolCallRequest(
                        id="c1", name="get_ticker", arguments={"symbol": "BTC-USDT"}
                    ),
                ),
                ChatStreamEvent(type="done", finish_reason="tool_calls"),
            ],
            [
                ChatStreamEvent(
                    type="tool_call",
                    tool_call=ToolCallRequest(
                        id="c2", name="get_ticker", arguments={"symbol": "ETH-USDT"}
                    ),
                ),
                ChatStreamEvent(type="done", finish_reason="tool_calls"),
            ],
            [
                ChatStreamEvent(type="delta", text="基于已获取行情，BTC 当前价格 68000。"),
                ChatStreamEvent(type="usage", prompt_tokens=30, completion_tokens=12),
                ChatStreamEvent(type="done", finish_reason="stop"),
            ],
        ]
    )
    graph = ReadonlyChatGraph(client=client, tool_service=tool_service, max_tool_calls=1)
    result = await graph.run([{"role": "user", "content": "分析 BTC"}])

    assert len(result["tool_calls"]) == 1
    assert "68000" in result["content"]
    assert client.seen_tools[-1] == []
    assert result["prompt_tokens"] == 30
    assert result["completion_tokens"] == 12


@pytest.mark.asyncio
async def test_readonly_graph_never_sends_unanswered_tool_calls() -> None:
    """达到工具上限或存在未响应 tool_calls 时，发给 LLM 的消息必须严格配对。"""
    from astra_trade.backend.modules.agent.chat.engine.graph import _sanitize_messages_for_llm

    sanitized = _sanitize_messages_for_llm(
        [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "查行情"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "a", "arguments": "{}"}},
                    {"id": "c2", "type": "function", "function": {"name": "b", "arguments": "{}"}},
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "{}"},
            {"role": "tool", "tool_call_id": "orphan", "content": "{}"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "dangling",
                        "type": "function",
                        "function": {"name": "c", "arguments": "{}"},
                    }
                ],
            },
            {"role": "user", "content": "你是谁"},
        ]
    )
    assert len(sanitized) == 5
    assert [tc["id"] for tc in sanitized[2]["tool_calls"]] == ["c1"]
    assert sanitized[3]["tool_call_id"] == "c1"
    assert sanitized[4] == {"role": "user", "content": "你是谁"}


@pytest.mark.asyncio
async def test_readonly_graph_reports_max_tokens_truncation_instead_of_tool_cap() -> None:
    """未达工具调用上限但模型推理耗尽 max_tokens 无正文时，不应误报撞上限。"""
    reg = ToolRegistry()

    async def _ping(_: Mapping[str, Any]) -> dict[str, Any]:
        return {"ok": True}

    reg.register(ToolDefinition("ping", "测试工具", _ping, risk_level="L0"))
    tool_service = ToolService(reg)
    client = _FakeChatClient(
        [
            [
                ChatStreamEvent(
                    type="tool_call",
                    tool_call=ToolCallRequest(id="c1", name="ping", arguments={}),
                ),
                ChatStreamEvent(type="done", finish_reason="tool_calls"),
            ],
            # 第二轮主动停止（无 pending tool_calls），但只输出了推理、无正文
            [
                ChatStreamEvent(type="reasoning", text="正在逐根计算..."),
                ChatStreamEvent(type="done", finish_reason="length"),
            ],
            # 总结兜底轮同样被截断、无正文
            [
                ChatStreamEvent(type="reasoning", text="又在逐根计算..."),
                ChatStreamEvent(type="done", finish_reason="length"),
            ],
        ]
    )
    graph = ReadonlyChatGraph(
        client=client,
        tool_service=tool_service,
        max_tool_calls=50,
        max_steps=50,
        max_tokens=4096,
    )
    result = await graph.run([{"role": "user", "content": "分析一下"}])
    assert "未达到工具调用上限" in result["content"]
    assert "max_tokens=4096" in result["content"]


@pytest.mark.asyncio
async def test_readonly_graph_zero_limit_is_unlimited() -> None:
    """max_tool_calls=0 且 max_steps=0 时不限制工具调用次数与步数。"""
    reg = ToolRegistry()

    async def _ping(_: Mapping[str, Any]) -> dict[str, Any]:
        return {"ok": True}

    reg.register(ToolDefinition("ping", "测试工具", _ping, risk_level="L0"))
    tool_service = ToolService(reg)
    turns: list[list[ChatStreamEvent]] = [
        [
            ChatStreamEvent(
                type="tool_call",
                tool_call=ToolCallRequest(id=f"c{i}", name="ping", arguments={}),
            ),
            ChatStreamEvent(type="done", finish_reason="tool_calls"),
        ]
        for i in range(10)
    ]
    turns.append(
        [
            ChatStreamEvent(type="delta", text="完成全部 10 次调用。"),
            ChatStreamEvent(type="done", finish_reason="stop"),
        ]
    )
    graph = ReadonlyChatGraph(
        client=_FakeChatClient(turns),
        tool_service=tool_service,
        max_tool_calls=0,
        max_steps=0,
    )
    result = await graph.run([{"role": "user", "content": "连续调用 10 次"}])
    assert len(result["tool_calls"]) == 10
    assert "完成全部 10 次调用" in result["content"]


@pytest.mark.asyncio
async def test_attach_multimodal_images_respects_vision_flag(tmp_path: Any) -> None:
    """图片附件在 supports_vision=True 时注入 image_url，关闭时返回提示文本。"""
    from astra_trade.backend.modules.agent.chat.common.docs import (
        SUPPORTED_EXTENSIONS,
        is_image_ext,
    )
    from astra_trade.backend.modules.agent.chat.service.chat_service import ChatRuntime
    from astra_trade.backend.modules.agent.models.dto import (
        ChatAttachmentRecord,
        ChatMessageRecord,
    )

    assert ".png" in SUPPORTED_EXTENSIONS
    assert ".webp" in SUPPORTED_EXTENSIONS
    assert is_image_ext("png") is True
    assert is_image_ext(".pdf") is False

    img_file = tmp_path / "shot.png"
    img_file.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    att = ChatAttachmentRecord(
        attachment_id="ca_img1",
        session_id="cs_1",
        filename="shot.png",
        mime_type="image/png",
        file_ext="png",
        size_bytes=12,
        sha256="abc",
        storage_path=str(img_file),
        parse_status="ready",
        parse_error="",
        chunk_count=0,
        char_count=0,
        created_at_ms=1,
    )
    user_msg = ChatMessageRecord(
        message_id="cm_1",
        session_id="cs_1",
        role="user",
        content="分析截图",
        reasoning="",
        tool_calls=[],
        tool_call_id="",
        attachments=[{"attachment_id": "ca_img1"}],
        cards=[],
        model_id="",
        model="",
        prompt_tokens=0,
        completion_tokens=0,
        latency_ms=0,
        status="done",
        error="",
        created_at_ms=1,
    )
    rt = ChatRuntime()
    msgs_on: list[dict[str, Any]] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "分析截图"},
    ]
    note_on = await rt._attach_multimodal_images(msgs_on, [user_msg], [att], supports_vision=True)
    assert note_on == ""
    content_on = msgs_on[1]["content"]
    assert isinstance(content_on, list)
    assert content_on[0] == {"type": "text", "text": "分析截图"}
    assert content_on[1]["type"] == "image_url"
    assert content_on[1]["image_url"]["url"].startswith("data:image/png;base64,")

    msgs_off: list[dict[str, Any]] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "分析截图"},
    ]
    note_off = await rt._attach_multimodal_images(
        msgs_off, [user_msg], [att], supports_vision=False
    )
    assert "未开启「图片视觉」" in note_off
    assert isinstance(msgs_off[1]["content"], str)
