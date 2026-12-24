"""基础交易能力声明。"""

from __future__ import annotations

from astra_trade.backend.modules.agent.auto.service.capabilities.base import Capability

TRADING_CAPABILITY = Capability(
    name="trading",
    service="worker",
    trigger_reasons=("scheduled", "manual", "reverse_probe"),
)

__all__ = ["TRADING_CAPABILITY"]
