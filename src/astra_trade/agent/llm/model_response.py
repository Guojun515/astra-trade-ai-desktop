"""模型响应 DTO。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class ModelResponse:
    """LLM 客户端返回的标准化模型响应。"""

    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    raw: Mapping[str, Any] = field(default_factory=dict)
    model_id: str = ""


__all__ = ["ModelResponse"]
