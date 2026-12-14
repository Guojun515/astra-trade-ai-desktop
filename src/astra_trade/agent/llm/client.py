"""LLM client protocol."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from astra_trade.agent.llm.model_response import ModelResponse


class LlmClient(Protocol):
    """Protocol for LLM clients."""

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
        """Call the model and return a normalized response."""
        ...


__all__ = ["LlmClient"]
