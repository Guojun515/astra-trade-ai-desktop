"""基础交易能力声明。"""

from __future__ import annotations

from astra_trade.apps.agent.capabilities.base import Capability

TRADING_CAPABILITY = Capability(
    name="trading",
    service="worker",
    trigger_reasons=("scheduled", "manual", "reverse_probe"),
)

__all__ = ["TRADING_CAPABILITY"]
