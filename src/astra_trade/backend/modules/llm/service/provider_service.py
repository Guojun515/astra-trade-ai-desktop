"""LLM 供应商与连通测试辅助服务。"""

from __future__ import annotations

import time
from typing import Any

from astra_trade.backend.infra.security import SecretBox
from astra_trade.backend.modules.llm import adapters as _adapters
from astra_trade.backend.modules.llm.errors import LlmError
from astra_trade.backend.modules.llm.models.dto import AIModelConfig, AIProviderConfig
from astra_trade.backend.modules.llm.repository import AIProviderRepository

PROBE_MAX_TOKENS = 512


class ProviderConfigService:
    """模型供应商配置服务（对外封装仓储，供其他模块服务层调用）。"""

    def __init__(
        self,
        session_factory: Any | None = None,
        *,
        secret_box: SecretBox | None = None,
    ) -> None:
        """绑定主库或指定会话工厂。"""
        if session_factory is not None:
            self._repository = AIProviderRepository(session_factory, secret_box=secret_box)
        else:
            self._repository = AIProviderRepository.default(secret_box=secret_box)

    async def list(self, *, include_secret: bool = False) -> list[AIProviderConfig]:
        """列出全部供应商。"""
        return await self._repository.list(include_secret=include_secret)

    async def get(
        self,
        provider_id: str,
        *,
        include_secret: bool = False,
    ) -> AIProviderConfig | None:
        """按 ID 读取供应商。"""
        return await self._repository.get(provider_id, include_secret=include_secret)

    async def save(self, **values: Any) -> AIProviderConfig:
        """创建或更新供应商。"""
        return await self._repository.save(**values)

    async def delete(self, provider_id: str) -> None:
        """删除供应商。"""
        await self._repository.delete(provider_id)


def _ai_provider_repository() -> AIProviderRepository:
    """延迟创建模型供应商仓储。"""
    return AIProviderRepository.default()


async def _probe_model(provider: AIProviderConfig, model: AIModelConfig) -> dict[str, Any]:
    """对「供应商 + 模型」发一次最小请求，返回单模型连通结果。

    单模型测试与整供应商测试共用本函数，避免两处口径再度走偏。

    Args:
        provider: 已解密 API Key 的供应商配置。
        model: 待测试模型。

    Returns:
        含 ``model_id`` / ``model_name`` / ``ok`` 的结果；成功时额外带
        ``latency_ms`` 与提示文案，失败时带可读原因。
    """
    item: dict[str, Any] = {
        "model_id": model.model_id,
        "model_name": model.model_name,
    }
    try:
        client = _adapters.create_llm_client(provider, model)
    except _adapters.UnsupportedProviderError as exc:
        return {**item, "ok": False, "message": str(exc)}
    started = time.perf_counter()
    try:
        await client.complete(
            [{"role": "user", "content": "ping"}],
            max_tokens=PROBE_MAX_TOKENS,
            response_format=False,
            allow_empty=True,
        )
    except LlmError as exc:
        return {**item, "ok": False, "message": str(exc)}
    latency_ms = int((time.perf_counter() - started) * 1000)
    return {
        **item,
        "ok": True,
        "latency_ms": latency_ms,
        "message": f"连通正常（{latency_ms} ms）",
    }


def _provider_payload(provider: Any) -> dict[str, Any]:
    """序列化模型供应商，不输出 API Key。"""
    return {
        "provider_id": provider.provider_id,
        "name": provider.name,
        "provider_type": provider.provider_type,
        "base_url": provider.base_url,
        "timeout_seconds": provider.timeout_seconds,
        "enabled": provider.enabled,
        "has_api_key": bool(provider.api_key_hint),
        "api_key_hint": provider.api_key_hint,
        "extra": provider.extra,
    }
