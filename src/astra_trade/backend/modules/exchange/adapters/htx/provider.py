"""HTX 交易所 Provider 注册入口。

聚合 HTX 的行情提供者与实盘交易提供者，供注册表按交易所与模式选择：
行情在实盘与模拟账户之间共享（见
:mod:`astra_trade.backend.modules.exchange.adapters.htx.market`），
交易实现只覆盖实盘账户（见
:mod:`astra_trade.backend.modules.exchange.adapters.htx.trading`）。
"""

from __future__ import annotations

from astra_trade.backend.modules.exchange.adapters.htx.market import HtxMarketProvider
from astra_trade.backend.modules.exchange.adapters.htx.trading import HtxLiveTradingProvider

__all__ = ["HtxLiveTradingProvider", "HtxMarketProvider"]
