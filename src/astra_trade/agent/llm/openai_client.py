"""OpenAI Chat Completions protocol client implementation.

Implements `LlmClient`."""



from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import Any

import httpx
import structlog

from astra_trade.agent.llm.errors import LlmInvalidResponse, LlmUnavailable
from astra_trade.agent.llm.http_errors import describe_http_error
from astra_trade.agent.llm.model_response import ModelResponse

logger = structlog.get_logger(__name__)

class OpenAIClient:
    """OpenAI Chat Completions protocol client implementation.

    Implements `LlmClient`.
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
            raise LlmUnavailable(f"LLM 请求失败: {exc}") from exc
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
        if not isinstance(content, str) or not content.strip():
            # 推理模型可能把预算全部用在 reasoning 上，正文为空；探测场景放行。
            if not allow_empty:
                raise LlmInvalidResponse("LLM 响应缺少 content")
            content = content if isinstance(content, str) else ""
        raw_usage = data.get("usage")
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        return ModelResponse(
            content=content,
            model=str(data.get("model") or self.model),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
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
