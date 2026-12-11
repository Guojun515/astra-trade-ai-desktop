"""DeepSeek / OpenAI 兼容聊天客户端。

只依赖 httpx，不强制安装 LangChain 才能做连接测试；
LangGraph 工作流在具备依赖时使用，否则退化为确定性线性工作流。
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
import structlog

logger = structlog.get_logger(__name__)


class LlmError(RuntimeError):
    """模型调用失败基类。"""


class LlmUnavailable(LlmError):
    """网络超时、限频或服务不可用。"""


class LlmInvalidResponse(LlmError):
    """模型返回结构不合法。"""


# 错误提示里额外说明的上限；网关有时会把整段 JSON 塞进 message。
_DETAIL_LIMIT = 80


def describe_http_error(status: int, body: str) -> str:
    """把非 2xx 响应压缩成一句可读提示。

    网关（尤其是本地代理）常在响应体里带 attempts、uid、账号名等内部诊断，
    直接拼进界面提示会变成一大段 JSON，用户读不出所以然。这里只保留
    状态码、人话原因和一小段可读说明，完整 body 交给日志。

    Args:
        status: HTTP 状态码。
        body: 响应体原文。

    Returns:
        适合直接展示的一行提示。
    """
    detail = _error_detail(body)
    probe = f"{detail} {body[:200]}".lower()
    if status in (401, 403) or "401" in probe or "unauthorized" in probe:
        hint = "认证失败，请检查 API Key 是否正确或已过期"
    elif status == 404:
        hint = "接口或模型不存在，请检查 Base URL 与模型名称"
    elif status == 429:
        hint = "请求过于频繁，请稍后重试"
    elif status >= 500:
        hint = "服务端错误，请稍后重试"
    else:
        hint = "请求被拒绝，请检查模型参数"
    suffix = f"（{detail}）" if detail else ""
    return f"DeepSeek HTTP {status} {hint}{suffix}"


def _error_detail(body: str) -> str:
    """从错误响应体里取一句可读补充说明；取不到时返回空串。"""
    text = body.strip()
    if not text:
        return ""
    try:
        data = json.loads(text)
    except ValueError:
        return _shorten(text)
    detail = _pick_detail(data)
    # 说明本身若还是一段 JSON，就不往提示里塞了。
    if detail.lstrip().startswith(("{", "[")):
        return ""
    return _shorten(detail)


def _pick_detail(data: Any) -> str:
    """按常见错误结构挑出可读字段。"""
    if isinstance(data, str):
        return data
    if not isinstance(data, dict):
        return ""
    for key in ("detail", "message", "reason", "error_description"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value
    error = data.get("error")
    if isinstance(error, str):
        return error
    if isinstance(error, dict):
        for key in ("message", "detail", "reason", "type"):
            value = error.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return ""


def _shorten(text: str, limit: int = _DETAIL_LIMIT) -> str:
    """压掉换行与多余空白，并限制长度。"""
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else f"{flat[:limit]}…"


@dataclass(frozen=True, slots=True)
class ModelResponse:
    """模型调用结果。"""

    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    raw: Mapping[str, Any] = field(default_factory=dict)
    model_id: str = ""


class LlmClient(Protocol):
    """LLM 客户端协议。"""

    model: str

    async def complete(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        response_format: bool = True,
        allow_empty: bool = False,
    ) -> ModelResponse:
        """调用模型并返回文本结果。"""
        ...


class DeepSeekClient:
    """DeepSeek OpenAI 兼容客户端。"""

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
        max_tokens: int = 2048,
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
            raise LlmUnavailable("未配置 DeepSeek API Key")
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
            raise LlmUnavailable(f"DeepSeek 请求失败: {exc}") from exc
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
            raise LlmInvalidResponse("DeepSeek 返回非 JSON 响应") from exc
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise LlmInvalidResponse("DeepSeek 响应缺少 choices")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            # 推理模型可能把预算全部用在 reasoning 上，正文为空；探测场景放行。
            if not allow_empty:
                raise LlmInvalidResponse("DeepSeek 响应缺少 content")
            content = content if isinstance(content, str) else ""
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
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


__all__ = [
    "DeepSeekClient",
    "LlmClient",
    "LlmError",
    "LlmInvalidResponse",
    "LlmUnavailable",
    "ModelResponse",
    "describe_http_error",
]
