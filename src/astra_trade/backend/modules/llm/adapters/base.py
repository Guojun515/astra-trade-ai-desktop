"""LLM 客户端协议。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from astra_trade.backend.modules.llm.models.dto import ModelResponse


class LlmClient(Protocol):
    """LLM 客户端协议。"""

    model: str

    async def complete(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        response_format: bool = True,
        allow_empty: bool = False,
    ) -> ModelResponse:
        """调用模型并返回标准化响应。"""
        ...


__all__ = ["LlmClient"]
