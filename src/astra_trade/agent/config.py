"""AI Provider、模型、任务绑定与 Agent 运行时配置 DTO。"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

# 系统固定的任务清单：不同任务可以绑定不同模型。
TASK_MARKET_ANALYSIS = "market_analysis"
TASK_STRATEGY_DECISION = "strategy_decision"
TASK_TOOL_CALL = "tool_call"

AI_TASKS: tuple[tuple[str, str], ...] = (
    (TASK_MARKET_ANALYSIS, "行情分析"),
    # 持仓监控复用同一次决策步骤，不需要单独的任务绑定。
    (TASK_STRATEGY_DECISION, "策略决策与持仓监控"),
    (TASK_TOOL_CALL, "工具调用 (MCP)"),
)

AI_TASK_CODES: tuple[str, ...] = tuple(code for code, _ in AI_TASKS)
AI_TASK_LABELS: dict[str, str] = dict(AI_TASKS)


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
    max_tokens: int = 2048
    temperature: Decimal = Decimal("0.2")
    enabled: bool = True
    is_default: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        """界面展示名称。"""
        return self.display_name or self.model_name


@dataclass(frozen=True, slots=True)
class AITaskBindingConfig:
    """任务与模型的绑定关系。"""

    task: str
    model_id: str


class AgentTradeMode(StrEnum):
    """Agent 创建策略时允许使用的交易模式。"""

    DIRECT = "DIRECT"
    GRID = "GRID"
    AUTO = "AUTO"

    @classmethod
    def normalize(cls, value: Any) -> AgentTradeMode:
        """规范化配置值；旧配置或非法值回退自动选择。"""
        try:
            return cls(str(value or cls.AUTO.value).upper())
        except ValueError:
            return cls.AUTO


@dataclass(frozen=True, slots=True)
class AgentRuntimeConfig:
    """Agent 运行参数。"""

    enabled: bool = False
    interval_seconds: float = 300.0
    symbols: tuple[str, ...] = ("BTC-USDT", "ETH-USDT")
    max_tool_calls: int = 8
    trade_mode: AgentTradeMode = AgentTradeMode.AUTO


__all__ = [
    "AI_TASKS",
    "AI_TASK_CODES",
    "AI_TASK_LABELS",
    "TASK_MARKET_ANALYSIS",
    "TASK_STRATEGY_DECISION",
    "TASK_TOOL_CALL",
    "AIModelConfig",
    "AIProviderConfig",
    "AITaskBindingConfig",
    "AgentRuntimeConfig",
    "AgentTradeMode",
]
