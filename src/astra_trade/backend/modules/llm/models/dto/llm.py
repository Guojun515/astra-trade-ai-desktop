"""AI Provider、模型与任务绑定配置 DTO。"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any


@dataclass(frozen=True, slots=True)
class AIProviderConfig:
    """模型服务供应商配置（可包含解密后的 API Key）。"""

    provider_id: str
    name: str
    provider_type: str
    base_url: str
    timeout_seconds: float = 30.0
    enabled: bool = True
    extra: dict[str, Any] = field(default_factory=dict)
    api_key: str = ""
    api_key_hint: str = ""

    @property
    def supports_openai_protocol(self) -> bool:
        """是否为 OpenAI Chat Completions 兼容协议。"""
        return self.provider_type.lower() in {
            "deepseek",
            "openai",
            "openai_compatible",
            "custom",
            "custom_openai",
        }


@dataclass(frozen=True, slots=True)
class AIModelConfig:
    """供应商下的一个模型配置。"""

    model_id: str
    provider_id: str
    model_name: str
    display_name: str = ""
    max_tokens: int = 4096
    temperature: Decimal = Decimal("0.2")
    supports_tools: bool = True
    supports_vision: bool = False
    supports_stream: bool = True
    context_window: int = 65536
    enabled: bool = True
    is_default: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        """界面展示名称。"""
        return self.display_name or self.model_name

    @property
    def reasoning_efforts(self) -> tuple[str, ...]:
        """模型允许切换的思考强度列表（空元组表示未配置/不传）。"""
        from astra_trade.backend.modules.llm.constants import normalize_reasoning_efforts

        return tuple(normalize_reasoning_efforts(self.extra.get("reasoning_efforts")))

    @property
    def default_reasoning_effort(self) -> str:
        """模型默认思考强度（自动任务与对话未覆盖时使用）。"""
        from astra_trade.backend.modules.llm.constants import (
            normalize_reasoning_effort,
            resolve_reasoning_effort,
        )

        dft = normalize_reasoning_effort(self.extra.get("default_reasoning_effort"))
        return resolve_reasoning_effort(dft, allowed=self.reasoning_efforts, default=dft)


@dataclass(frozen=True, slots=True)
class AITaskBindingConfig:
    """任务与模型的绑定关系。"""

    task: str
    model_id: str
