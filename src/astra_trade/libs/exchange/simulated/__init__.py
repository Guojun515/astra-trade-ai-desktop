"""模拟交易实现包。

对外只暴露 :class:`SimulatedTradingProvider` 与
:class:`SimulatedTradingSession`；本地撮合与状态持久化细节位于
:mod:`.adapter`。行情不在这里：模拟账户与实盘账户共用交易所公共行情。
"""

from astra_trade.libs.exchange.simulated.provider import (
    SimulatedTradingProvider,
    SimulatedTradingSession,
)

__all__ = ["SimulatedTradingProvider", "SimulatedTradingSession"]
