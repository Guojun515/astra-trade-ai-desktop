from __future__ import annotations
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

"""Agent 运行时行为配置 DTO。"""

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
