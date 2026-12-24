"""LLM 模型配置辅助服务。"""

from __future__ import annotations

from typing import Any

from astra_trade.backend.modules.llm.models.dto import AIModelConfig
from astra_trade.backend.modules.llm.repository import AIModelRepository


class ModelConfigService:
    """模型配置服务（对外封装仓储，供其他模块服务层调用）。"""

    def __init__(self, session_factory: Any | None = None) -> None:
        """绑定主库或指定会话工厂。"""
        self._repository = (
            AIModelRepository(session_factory)
            if session_factory is not None
            else AIModelRepository.default()
        )

    async def list(self, *, provider_id: str | None = None) -> list[AIModelConfig]:
        """列出模型；可按供应商过滤。"""
        return await self._repository.list(provider_id=provider_id)

    async def get(self, model_id: str) -> AIModelConfig | None:
        """按 ID 读取模型。"""
        return await self._repository.get(model_id)

    async def get_default(self) -> AIModelConfig | None:
        """读取默认模型。"""
        return await self._repository.get_default()

    async def save(self, **values: Any) -> AIModelConfig:
        """创建或更新模型。"""
        return await self._repository.save(**values)

    async def set_default(self, model_id: str) -> AIModelConfig:
        """设置默认模型。"""
        return await self._repository.set_default(model_id)

    async def delete(self, model_id: str) -> None:
        """删除模型。"""
        await self._repository.delete(model_id)


def _ai_model_repository() -> AIModelRepository:
    """延迟创建模型仓储。"""
    return AIModelRepository.default()


def _model_payload(item: Any, *, provider_name: str = "") -> dict[str, Any]:
    """序列化模型。"""
    return {
        "model_id": item.model_id,
        "provider_id": item.provider_id,
        "provider_name": provider_name,
        "model_name": item.model_name,
        "display_name": item.display_name,
        "label": item.label,
        "max_tokens": item.max_tokens,
        # 用浮点数：Decimal 直转字符串会输出 0.200000000000000000 这一串小数。
        "temperature": float(item.temperature),
        "supports_tools": bool(getattr(item, "supports_tools", True)),
        "supports_vision": bool(getattr(item, "supports_vision", False)),
        "supports_stream": bool(getattr(item, "supports_stream", True)),
        "context_window": int(getattr(item, "context_window", 65536) or 65536),
        "reasoning_efforts": list(getattr(item, "reasoning_efforts", ()) or ()),
        "default_reasoning_effort": str(getattr(item, "default_reasoning_effort", "") or ""),
        "enabled": item.enabled,
        "is_default": item.is_default,
        "extra": item.extra,
    }
