"""Agent 运行时行为 DTO。"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any


class AgentTradeMode(StrEnum):
    """Agent 在运行时使用的交易模式。"""

    DIRECT = "DIRECT"
    GRID = "GRID"
    AUTO = "AUTO"

    @classmethod
    def normalize(cls, value: Any) -> AgentTradeMode:
        """规范化输入值，屏蔽非法值并自动选择"""
        try:
            return cls(str(value or cls.AUTO.value).upper())
        except ValueError:
            return cls.AUTO


@dataclass(frozen=True, slots=True)
class AgentRuntimeConfig:
    """Agent 运行参数"""

    enabled: bool = False
    interval_seconds: float = 300.0
    symbols: tuple[str, ...] = ("BTC-USDT", "ETH-USDT")
    max_tool_calls: int = 8
    trade_mode: AgentTradeMode = AgentTradeMode.AUTO


__all__ = [
    "AgentRuntimeConfig",
    "AgentTradeMode",
]
