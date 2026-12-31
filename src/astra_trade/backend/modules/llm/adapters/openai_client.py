"""OpenAI Chat Completions 协议客户端实现。

实现 `LlmClient`。
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import httpx
import structlog

from astra_trade.backend.modules.llm.adapters.base import (
    ChatStreamEvent,
    ToolCallRequest,
)
from astra_trade.backend.modules.llm.errors import LlmInvalidResponse, LlmUnavailable
from astra_trade.backend.modules.llm.http_errors import describe_http_error
from astra_trade.backend.modules.llm.models.dto import ModelResponse
from astra_trade.common.utils.ids import new_id

logger = structlog.get_logger(__name__)


def _format_httpx_error(exc: httpx.HTTPError) -> str:
    """将 httpx 异常格式化为可读文本（避免 ``ReadTimeout()`` 的空消息）。"""
    detail = str(exc).strip()
    if isinstance(exc, httpx.TimeoutException):
        return f"请求超时（{exc.__class__.__name__}{f': {detail}' if detail else ''}）"
    return detail or exc.__class__.__name__


class OpenAIClient:
    """OpenAI Chat Completions 协议客户端实现。

    实现 `LlmClient`。
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-chat",
        timeout_seconds: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """创建客户端。

        Args:
            api_key: DeepSeek API Key；为空时调用会明确失败。
            base_url: API 根地址。
            model: 模型名称。
            timeout_seconds: 请求超时秒数。
            client: 可注入的 httpx 异步客户端，便于测试。
        """
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._timeout = timeout_seconds
        self._client = client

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
        """调用 ``/chat/completions``。

        Args:
            messages: 对话消息。
            temperature: 采样温度。
            max_tokens: 输出上限。
            response_format: 是否要求 JSON 对象。连通测试不要求 JSON，
                因为部分网关/推理模型不支持该参数或对 max_tokens 有下限。
            allow_empty: 是否接受空正文。推理模型（如 deepseek-flash）会把
                token 预算先花在 ``reasoning_content`` 上，``max_tokens`` 偏小时
                正文为空且 ``finish_reason=length``；连通测试只确认链路可用，
                应放行这类响应，真正分析场景仍要求正文。
            reasoning_effort: 可选推理强度，非空时透传给模型接口。

        Raises:
            LlmUnavailable: 缺少 Key、网络错误、超时或非 2xx。
            LlmInvalidResponse: 响应缺少 choices；或正文为空且未允许空正文。
        """
        if not self.api_key:
            raise LlmUnavailable("未配置 API Key")
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": list(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if response_format:
            payload["response_format"] = {"type": "json_object"}
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort
        started = time.perf_counter()
        try:
            if self._client is not None:
                response = await self._client.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    timeout=self._timeout,
                )
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.post(
                        f"{self.base_url}/chat/completions",
                        json=payload,
                        headers={"Authorization": f"Bearer {self.api_key}"},
                    )
        except httpx.HTTPError as exc:
            raise LlmUnavailable(f"LLM 请求失败: {_format_httpx_error(exc)}") from exc
        latency_ms = int((time.perf_counter() - started) * 1000)
        if response.status_code >= 400:
            # 完整响应体只进日志：网关上常带 attempts/uid/账号名等内部诊断，
            # 直接拼进界面提示会变成一大段用户看不懂的 JSON。
            logger.warning(
                "llm_http_error",
                status=response.status_code,
                base_url=self.base_url,
                model=self.model,
                body=response.text[:500],
            )
            raise LlmUnavailable(describe_http_error(response.status_code, response.text))
        try:
            data = response.json()
        except ValueError as exc:
            raise LlmInvalidResponse("LLM 返回非 JSON 响应") from exc
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise LlmInvalidResponse("LLM 响应缺少 choices")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        raw_usage = data.get("usage")
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        if not isinstance(content, str) or not content.strip():
            # 推理模型可能把预算全部用在 reasoning 上，正文为空；探测场景放行。
            if not allow_empty:
                finish_reason = (
                    str(choices[0].get("finish_reason") or "")
                    if isinstance(choices[0], dict)
                    else ""
                )
                has_reasoning = bool(isinstance(message, dict) and message.get("reasoning_content"))
                hint = (
                    "，推理内容占用了输出预算"
                    if finish_reason == "length" and has_reasoning
                    else ""
                )
                raise LlmInvalidResponse(
                    f"LLM 响应缺少 content（finish_reason={finish_reason or '未知'}，"
                    f"completion_tokens={completion_tokens}{hint}）",
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    model=str(data.get("model") or self.model),
                )
            content = content if isinstance(content, str) else ""
        return ModelResponse(
            content=content,
            model=str(data.get("model") or self.model),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency_ms,
            raw=data,
        )

    async def test_connection(self) -> bool:
        """最小化连接测试。"""
        response = await self.complete(
            [{"role": "user", "content": '回复 {"ok": true} 的 JSON。'}],
            max_tokens=16,
        )
        return bool(response.content)


_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _safe_parse_json_object(raw: str) -> dict[str, Any]:
    """宽容解析工具参数 JSON 对象；失败返回空字典。"""
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _extract_json_tool_calls(content: str) -> list[ToolCallRequest]:
    """从不支持原生 tools 的模型回复中提取 JSON 工具调用。"""
    candidates: list[str] = []
    for match in _JSON_BLOCK_RE.finditer(content):
        candidates.append(match.group(1))
    stripped = content.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        candidates.append(stripped)
    for raw in candidates:
        data = _safe_parse_json_object(raw)
        if not data:
            continue
        raw_calls = data.get("tool_calls")
        if isinstance(raw_calls, list):
            result: list[ToolCallRequest] = []
            for item in raw_calls:
                if not isinstance(item, Mapping):
                    continue
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                args = item.get("arguments")
                arg_dict = dict(args) if isinstance(args, Mapping) else {}
                result.append(
                    ToolCallRequest(
                        id=str(item.get("id") or new_id("tc")),
                        name=name,
                        arguments=arg_dict,
                        raw_arguments=json.dumps(arg_dict, ensure_ascii=False),
                    )
                )
            if result:
                return result
        single_name = str(data.get("tool") or "").strip()
        if single_name:
            args = data.get("arguments")
            arg_dict = dict(args) if isinstance(args, Mapping) else {}
            return [
                ToolCallRequest(
                    id=new_id("tc"),
                    name=single_name,
                    arguments=arg_dict,
                    raw_arguments=json.dumps(arg_dict, ensure_ascii=False),
                )
            ]
    return []


def _format_fallback_tools_instruction(tools: Sequence[Mapping[str, Any]]) -> str:
    """将 OpenAI tools 定义压缩为 JSON 工具调用降级指令。"""
    briefs: list[dict[str, Any]] = []
    for tool in tools:
        fn = tool.get("function") if isinstance(tool.get("function"), Mapping) else tool
        if not isinstance(fn, Mapping):
            continue
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        briefs.append(
            {
                "name": name,
                "description": str(fn.get("description") or "")[:200],
                "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
            }
        )
    schema = json.dumps(briefs, ensure_ascii=False)
    return (
        "若需调用工具，请仅输出 JSON 代码块："
        '```json\n{"tool_calls":[{"name":"工具名","arguments":{}}]}\n```；'
        "若无需调用工具，直接用自然语言回答。\n"
        f"可用工具：{schema}"
    )


class OpenAIChatClient:
    """支持 SSE 流式、原生 ``tools``、``reasoning_content`` 与 JSON 降级的对话客户端。"""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-chat",
        timeout_seconds: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """创建对话客户端。"""
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._timeout = timeout_seconds
        self._client = client

    def _prepare_messages_and_tools(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None,
        *,
        supports_tools: bool,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]] | None, bool]:
        """根据模型能力决定使用原生 tools 还是 JSON 降级协议。"""
        prepared = [dict(m) for m in messages]
        if not tools:
            return prepared, None, False
        if supports_tools:
            return prepared, [dict(t) for t in tools], False
        instruction = _format_fallback_tools_instruction(tools)
        prepared.insert(0, {"role": "system", "content": instruction})
        return prepared, None, True

    async def stream_chat(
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
        """流式调用 ``/chat/completions`` 并产出标准化事件。"""
        if not self.api_key:
            raise LlmUnavailable("未配置 API Key")
        prepared_msgs, native_tools, use_json_fallback = self._prepare_messages_and_tools(
            messages,
            tools,
            supports_tools=supports_tools,
        )
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": prepared_msgs,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": bool(supports_stream),
        }
        if supports_stream:
            payload["stream_options"] = {"include_usage": True}
        if native_tools:
            payload["tools"] = native_tools
            payload["tool_choice"] = "auto"
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort

        headers = {"Authorization": f"Bearer {self.api_key}"}
        if not supports_stream:
            async for event in self._complete_non_stream(payload, headers, use_json_fallback):
                yield event
            return

        async for event in self._consume_sse(payload, headers, use_json_fallback):
            yield event

    async def _complete_non_stream(
        self,
        payload: dict[str, Any],
        headers: dict[str, str],
        use_json_fallback: bool,
    ) -> AsyncIterator[ChatStreamEvent]:
        """非流式兜底：一次请求后按统一事件协议输出。"""
        try:
            if self._client is not None:
                response = await self._client.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    headers=headers,
                    timeout=self._timeout,
                )
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.post(
                        f"{self.base_url}/chat/completions",
                        json=payload,
                        headers=headers,
                    )
        except httpx.HTTPError as exc:
            raise LlmUnavailable(f"LLM 请求失败: {_format_httpx_error(exc)}") from exc
        if response.status_code >= 400:
            raise LlmUnavailable(describe_http_error(response.status_code, response.text))
        try:
            data = response.json()
        except ValueError as exc:
            raise LlmInvalidResponse("LLM 返回非 JSON 响应") from exc
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise LlmInvalidResponse("LLM 响应缺少 choices")
        choice0 = choices[0] if isinstance(choices[0], Mapping) else {}
        raw_message = choice0.get("message")
        message = raw_message if isinstance(raw_message, Mapping) else {}
        reasoning = str(message.get("reasoning_content") or "")
        content = str(message.get("content") or "")
        finish_reason = str(choice0.get("finish_reason") or "")
        model_name = str(data.get("model") or self.model)
        if reasoning:
            yield ChatStreamEvent(type="reasoning", text=reasoning, model=model_name)

        emitted_tools: list[ToolCallRequest] = []
        raw_calls = message.get("tool_calls")
        if isinstance(raw_calls, list):
            for item in raw_calls:
                if not isinstance(item, Mapping):
                    continue
                raw_fn = item.get("function")
                fn = raw_fn if isinstance(raw_fn, Mapping) else {}
                name = str(fn.get("name") or "").strip()
                raw_args = str(fn.get("arguments") or "")
                if name:
                    emitted_tools.append(
                        ToolCallRequest(
                            id=str(item.get("id") or new_id("tc")),
                            name=name,
                            arguments=_safe_parse_json_object(raw_args),
                            raw_arguments=raw_args,
                        )
                    )
        elif use_json_fallback and content:
            emitted_tools = _extract_json_tool_calls(content)

        if content and not (use_json_fallback and emitted_tools):
            yield ChatStreamEvent(type="delta", text=content, model=model_name)
        for tc in emitted_tools:
            yield ChatStreamEvent(type="tool_call", tool_call=tc, model=model_name)

        raw_usage = data.get("usage")
        usage = raw_usage if isinstance(raw_usage, Mapping) else {}
        pt = int(usage.get("prompt_tokens") or 0)
        ct = int(usage.get("completion_tokens") or 0)
        if pt or ct:
            yield ChatStreamEvent(
                type="usage",
                prompt_tokens=pt,
                completion_tokens=ct,
                model=model_name,
            )
        yield ChatStreamEvent(
            type="done",
            finish_reason=finish_reason,
            prompt_tokens=pt,
            completion_tokens=ct,
            model=model_name,
        )

    async def _consume_sse(
        self,
        payload: dict[str, Any],
        headers: dict[str, str],
        use_json_fallback: bool,
    ) -> AsyncIterator[ChatStreamEvent]:
        """解析 OpenAI SSE 响应流，实时组装 delta/reasoning/tool_calls。"""
        tool_buffers: dict[int, dict[str, str]] = {}
        content_parts: list[str] = []
        prompt_tokens = 0
        completion_tokens = 0
        finish_reason = ""
        model_name = self.model

        async def _iter_lines(client: httpx.AsyncClient) -> AsyncIterator[str]:
            async with client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=headers,
                timeout=self._timeout,
            ) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", errors="replace")
                    logger.warning(
                        "chat_llm_http_error",
                        status=response.status_code,
                        base_url=self.base_url,
                        model=self.model,
                        body=body[:500],
                    )
                    raise LlmUnavailable(describe_http_error(response.status_code, body))
                async for line in response.aiter_lines():
                    yield line

        try:
            if self._client is not None:
                line_iter = _iter_lines(self._client)
                async for line in line_iter:
                    event = self._handle_sse_line(
                        line,
                        tool_buffers,
                        content_parts,
                        use_json_fallback=use_json_fallback,
                    )
                    if event is None:
                        continue
                    if event.model:
                        model_name = event.model
                    if event.type == "usage":
                        prompt_tokens = event.prompt_tokens
                        completion_tokens = event.completion_tokens
                    if event.type == "done":
                        finish_reason = event.finish_reason or finish_reason
                        continue
                    yield event
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    async for line in _iter_lines(client):
                        event = self._handle_sse_line(
                            line,
                            tool_buffers,
                            content_parts,
                            use_json_fallback=use_json_fallback,
                        )
                        if event is None:
                            continue
                        if event.model:
                            model_name = event.model
                        if event.type == "usage":
                            prompt_tokens = event.prompt_tokens
                            completion_tokens = event.completion_tokens
                        if event.type == "done":
                            finish_reason = event.finish_reason or finish_reason
                            continue
                        yield event
        except httpx.HTTPError as exc:
            raise LlmUnavailable(f"LLM 流式请求失败: {_format_httpx_error(exc)}") from exc

        for idx in sorted(tool_buffers):
            buf = tool_buffers[idx]
            name = buf.get("name", "").strip()
            if not name:
                continue
            raw_args = buf.get("arguments", "")
            yield ChatStreamEvent(
                type="tool_call",
                tool_call=ToolCallRequest(
                    id=buf.get("id") or new_id("tc"),
                    name=name,
                    arguments=_safe_parse_json_object(raw_args),
                    raw_arguments=raw_args,
                ),
                model=model_name,
            )

        if use_json_fallback and not tool_buffers and content_parts:
            full_text = "".join(content_parts)
            for tc in _extract_json_tool_calls(full_text):
                yield ChatStreamEvent(type="tool_call", tool_call=tc, model=model_name)

        yield ChatStreamEvent(
            type="done",
            finish_reason=finish_reason or ("tool_calls" if tool_buffers else "stop"),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=model_name,
        )

    def _handle_sse_line(
        self,
        line: str,
        tool_buffers: dict[int, dict[str, str]],
        content_parts: list[str],
        *,
        use_json_fallback: bool,
    ) -> ChatStreamEvent | None:
        """处理单行 SSE ``data: ...``，更新工具缓冲并返回即时事件。"""
        stripped = line.strip()
        if not stripped or not stripped.startswith("data:"):
            return None
        raw = stripped[5:].strip()
        if raw == "[DONE]":
            return ChatStreamEvent(type="done", finish_reason="", model=self.model)
        try:
            chunk = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(chunk, Mapping):
            return None
        model_name = str(chunk.get("model") or self.model)
        usage = chunk.get("usage")
        if isinstance(usage, Mapping):
            pt = int(usage.get("prompt_tokens") or 0)
            ct = int(usage.get("completion_tokens") or 0)
            if pt or ct:
                return ChatStreamEvent(
                    type="usage",
                    prompt_tokens=pt,
                    completion_tokens=ct,
                    model=model_name,
                )
        choices = chunk.get("choices")
        if not isinstance(choices, list) or not choices:
            return None
        choice0 = choices[0] if isinstance(choices[0], Mapping) else {}
        raw_delta = choice0.get("delta")
        delta = raw_delta if isinstance(raw_delta, Mapping) else {}
        finish_reason = str(choice0.get("finish_reason") or "")

        raw_tool_calls = delta.get("tool_calls")
        if isinstance(raw_tool_calls, list):
            for tc_delta in raw_tool_calls:
                if not isinstance(tc_delta, Mapping):
                    continue
                idx = int(tc_delta.get("index") or 0)
                buf = tool_buffers.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc_delta.get("id"):
                    buf["id"] = str(tc_delta["id"])
                fn = tc_delta.get("function")
                if isinstance(fn, Mapping):
                    if fn.get("name"):
                        buf["name"] += str(fn["name"])
                    if fn.get("arguments"):
                        buf["arguments"] += str(fn["arguments"])

        reasoning = delta.get("reasoning_content")
        if isinstance(reasoning, str) and reasoning:
            return ChatStreamEvent(type="reasoning", text=reasoning, model=model_name)

        content = delta.get("content")
        if isinstance(content, str) and content:
            content_parts.append(content)
            if not use_json_fallback:
                return ChatStreamEvent(type="delta", text=content, model=model_name)
            return ChatStreamEvent(type="delta", text=content, model=model_name)

        if finish_reason:
            return ChatStreamEvent(type="done", finish_reason=finish_reason, model=model_name)
        return None


__all__ = ["OpenAIChatClient", "OpenAIClient"]
