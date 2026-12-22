"""策略运行时公共协议（兼容门面，实现位于 infra/ports）。"""

from __future__ import annotations

from astra_trade.backend.infra.ports import MarketData as MarketData

__all__ = ["MarketData"]
