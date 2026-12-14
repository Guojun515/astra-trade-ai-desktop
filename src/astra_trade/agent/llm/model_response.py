"""Model response DTO."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class ModelResponse:
    """Normalized model response returned by an LLM client."""

    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    raw: Mapping[str, Any] = field(default_factory=dict)
    model_id: str = ""


__all__ = ["ModelResponse"]
