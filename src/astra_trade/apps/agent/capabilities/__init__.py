"""Agent 能力模块包。"""

from __future__ import annotations

from astra_trade.apps.agent.capabilities.base import AiTaskSpec, Capability, ContextProvider
from astra_trade.apps.agent.capabilities.registry import CapabilityRegistry
from astra_trade.apps.agent.capabilities.sentiment import build_sentiment_capability
from astra_trade.apps.agent.capabilities.trading import TRADING_CAPABILITY

__all__ = [
    "TRADING_CAPABILITY",
    "AiTaskSpec",
    "Capability",
    "CapabilityRegistry",
    "ContextProvider",
    "build_sentiment_capability",
]
