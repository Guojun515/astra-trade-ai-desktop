"""行情数据源标准接口（兼容门面，实现位于 infra/ports）。"""

from __future__ import annotations

from astra_trade.backend.infra.ports import MarketDataPort as MarketDataPort

__all__ = ["MarketDataPort"]
