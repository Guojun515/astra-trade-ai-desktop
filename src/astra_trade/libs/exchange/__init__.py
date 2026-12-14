"""交易所适配层。

顶层模块与交易所无关：

* :mod:`.base`：行情读取与交易执行的适配器协议；
* :mod:`.models`：跨交易所的领域数据传输对象（K 线、行情快照、盘口等）；
* :mod:`.providers`：行情/交易实现提供者与按交易所、模式选择的注册表；
* :mod:`.market`：交易所公共行情会话（实盘与模拟账户共用）；
* :mod:`.hub`：按交易所共享行情实例并管理生命周期。

具体交易所实现位于子包：:mod:`.htx`（``transport`` / ``market`` / ``trading``）
与 :mod:`.simulated`（模拟交易，本地撮合）。
"""

from astra_trade.libs.exchange.base import MarketDataAdapter, TradingAdapter
from astra_trade.libs.exchange.models import Kline, SymbolInfo, Ticker

__all__ = [
    "Kline",
    "MarketDataAdapter",
    "SymbolInfo",
    "Ticker",
    "TradingAdapter",
]
