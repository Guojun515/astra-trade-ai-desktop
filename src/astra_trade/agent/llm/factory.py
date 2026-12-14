"""根据供应商与模型配置创建 LLM 客户端。"""

from __future__ import annotations

from astra_trade.agent.config.models import AIModelConfig, AIProviderConfig
from astra_trade.agent.llm.client import LlmClient
from astra_trade.agent.llm.openai_client import OpenAIClient


class UnsupportedProviderError(RuntimeError):
    """暂不支持该 Provider 协议。"""


def create_llm_client(provider: AIProviderConfig, model: AIModelConfig) -> LlmClient:
    """创建 OpenAI Chat Completions 兼容客户端。

    DeepSeek、OpenAI、Ollama、绝大多数中转服务都兼容该协议；
    非兼容协议后续可增加独立客户端。模型名称与采样参数来自 ``model``，
    连接信息与凭证来自 ``provider``。
    """
    if not provider.supports_openai_protocol:
        raise UnsupportedProviderError(f"暂不支持 Provider 协议: {provider.provider_type}")
    if not provider.api_key:
        raise UnsupportedProviderError("Provider 缺少 API Key")
    return OpenAIClient(
        provider.api_key,
        base_url=provider.base_url or "https://api.deepseek.com",
        model=model.model_name,
        timeout_seconds=provider.timeout_seconds,
    )


__all__ = ["UnsupportedProviderError", "create_llm_client"]
