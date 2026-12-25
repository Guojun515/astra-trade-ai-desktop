"""OpenAIChatClient 流式、reasoning_content 与工具调用协议单元测试。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from astra_trade.backend.modules.llm.adapters import OpenAIChatClient
from astra_trade.backend.modules.llm.errors import LlmUnavailable


class _SseStream(httpx.AsyncByteStream):
    def __init__(self, lines: list[str]) -> None:
        self._payload = ("\n".join(lines) + "\n").encode("utf-8")

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._payload


def _sse_response(lines: list[str], *, status_code: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code,
        headers={"content-type": "text/event-stream"},
        stream=_SseStream(lines),
    )


@pytest.mark.asyncio
async def test_stream_chat_emits_reasoning_delta_tool_call_and_usage() -> None:
    """验证 SSE 流式产出思考、正文、工具调用拼装与用量事件。"""
    sse_lines = [
        'data: {"model":"deepseek-r1","choices":[{"delta":{"reasoning_content":"先查行情"}}]}',
        'data: {"model":"deepseek-r1","choices":[{"delta":{"content":"正在查询"}}]}',
        'data: {"model":"deepseek-r1","choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","function":{"name":"get_ticker","arguments":"{\\"symbol\\":\\"BTC-"}}]}}]}',
        'data: {"model":"deepseek-r1","choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"USDT\\"}"}}]},"finish_reason":"tool_calls"}]}',
        'data: {"model":"deepseek-r1","choices":[],"usage":{"prompt_tokens":12,"completion_tokens":8}}',
        "data: [DONE]",
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert body["stream"] is True
        assert body["tools"][0]["function"]["name"] == "get_ticker"
        return _sse_response(sse_lines)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = OpenAIChatClient(
            "test-key", base_url="https://mock.llm", model="deepseek-r1", client=http
        )
        events = [
            ev
            async for ev in client.stream_chat(
                [{"role": "user", "content": "BTC 现价？"}],
                tools=[
                    {
                        "type": "function",
                        "function": {"name": "get_ticker", "parameters": {"type": "object"}},
                    }
                ],
            )
        ]

    assert [ev.type for ev in events] == ["reasoning", "delta", "usage", "tool_call", "done"]
    assert events[0].text == "先查行情"
    assert events[1].text == "正在查询"
    assert events[2].prompt_tokens == 12
    assert events[2].completion_tokens == 8
    tc = events[3].tool_call
    assert tc is not None
    assert tc.id == "call_1"
    assert tc.name == "get_ticker"
    assert tc.arguments == {"symbol": "BTC-USDT"}
    assert events[4].finish_reason == "tool_calls"


@pytest.mark.asyncio
async def test_stream_chat_json_tool_fallback_when_tools_unsupported() -> None:
    """验证模型不支持原生 tools 时自动降级为 JSON 工具协议。"""
    sse_lines = [
        'data: {"model":"legacy","choices":[{"delta":{"content":"```json\\n{\\"tool_calls\\":[{\\"name\\":\\"get_ticker\\",\\"arguments\\":{\\"symbol\\":\\"ETH-USDT\\"}}]}\\n```"},"finish_reason":"stop"}]}',
        "data: [DONE]",
    ]
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content.decode("utf-8")))
        return _sse_response(sse_lines)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = OpenAIChatClient(
            "test-key", base_url="https://mock.llm", model="legacy", client=http
        )
        events = [
            ev
            async for ev in client.stream_chat(
                [{"role": "user", "content": "查 ETH"}],
                tools=[{"type": "function", "function": {"name": "get_ticker"}}],
                supports_tools=False,
            )
        ]

    assert "tools" not in captured
    assert captured["messages"][0]["role"] == "system"
    tool_events = [ev for ev in events if ev.type == "tool_call"]
    assert len(tool_events) == 1
    assert tool_events[0].tool_call is not None
    assert tool_events[0].tool_call.name == "get_ticker"
    assert tool_events[0].tool_call.arguments == {"symbol": "ETH-USDT"}


@pytest.mark.asyncio
async def test_stream_chat_non_stream_fallback_and_http_error() -> None:
    """验证非流式兜底与 HTTP 错误转换为 LlmUnavailable。"""

    def ok_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert body["stream"] is False
        return httpx.Response(
            200,
            json={
                "model": "m1",
                "choices": [
                    {
                        "message": {"content": "你好", "reasoning_content": "想一下"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 5, "completion_tokens": 3},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as http:
        client = OpenAIChatClient("test-key", base_url="https://mock.llm", model="m1", client=http)
        events = [
            ev
            async for ev in client.stream_chat(
                [{"role": "user", "content": "hi"}],
                supports_stream=False,
            )
        ]
    assert [ev.type for ev in events] == ["reasoning", "delta", "usage", "done"]

    def err_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    async with httpx.AsyncClient(transport=httpx.MockTransport(err_handler)) as http:
        client = OpenAIChatClient("test-key", base_url="https://mock.llm", model="m1", client=http)
        with pytest.raises(LlmUnavailable):
            _ = [ev async for ev in client.stream_chat([{"role": "user", "content": "hi"}])]


@pytest.mark.asyncio
async def test_reasoning_effort_sent_only_when_configured_and_routed() -> None:
    """验证 reasoning_effort 仅在配置时写入请求体，且自动任务路由器透传模型默认档位。"""
    import json

    from astra_trade.backend.modules.llm.adapters.openai_client import OpenAIClient
    from astra_trade.backend.modules.llm.constants import resolve_reasoning_effort
    from astra_trade.backend.modules.llm.service.router_service import LlmRouter

    seen_bodies: list[dict[str, object]] = []

    def capture_handler(request: httpx.Request) -> httpx.Response:
        seen_bodies.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "model": "m1",
                "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 2},
            },
        )

    assert resolve_reasoning_effort("high", allowed=["low", "medium"], default="low") == "low"
    assert resolve_reasoning_effort("medium", allowed=["low", "medium"], default="low") == "medium"

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture_handler)) as http:
        client = OpenAIClient("test-key", base_url="https://mock.llm", model="m1", client=http)
        await client.complete([{"role": "user", "content": "hi"}])
        assert "reasoning_effort" not in seen_bodies[-1]

        router = LlmRouter.single(client, reasoning_effort="high")
        await router.complete("strategy_decision", [{"role": "user", "content": "hi"}])
        assert seen_bodies[-1]["reasoning_effort"] == "high"

        chat_client = OpenAIChatClient(
            "test-key", base_url="https://mock.llm", model="m1", client=http
        )
        _ = [
            ev
            async for ev in chat_client.stream_chat(
                [{"role": "user", "content": "hi"}],
                supports_stream=False,
                reasoning_effort="low",
            )
        ]
        assert seen_bodies[-1]["reasoning_effort"] == "low"

        _ = [
            ev
            async for ev in chat_client.stream_chat(
                [{"role": "user", "content": "hi"}],
                supports_stream=False,
            )
        ]
        assert "reasoning_effort" not in seen_bodies[-1]
