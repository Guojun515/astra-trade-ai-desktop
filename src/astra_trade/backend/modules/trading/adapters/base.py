"""交易适配器协议（兼容门面，协议定义位于 infra/ports）。"""

from __future__ import annotations

from astra_trade.backend.infra.ports import TradingAdapter as TradingAdapter

__all__ = ["TradingAdapter"]
