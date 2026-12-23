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

    reg.register(ToolDefinition("get_ticker", "查询行情", _ticker, write=False))
    reg.register(ToolDefinition("execute_trade", "开仓", _execute_trade, write=True))
    for t in build_chat_tools(
        ChatToolDeps(exports_dir=tmp_path / "exp", datasets_dir=tmp_path / "ds")
    ).definitions():
        reg.register(t)

    tool_service = ToolService(reg)
    # 确认对话专用工具对 auto 完全不可见
    auto_names = {spec["name"] for spec in tool_service.specs(consumer="auto")}
    assert "fetch_url" not in auto_names
    assert "export_table" not in auto_names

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

    reg.register(ToolDefinition("get_ticker", "查询行情", _ticker, write=False))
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
