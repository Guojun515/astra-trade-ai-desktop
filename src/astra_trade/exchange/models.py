"""交易所领域数据传输对象。

这些模型与具体交易所无关，HTX 适配层负责把原始响应转换为它们。
金额、价格、数量统一使用 Decimal。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class SymbolInfo:
    """交易对精度与下单限制。

    Attributes:
        symbol: 交易对名称，例如 ``BTC-USDT``。
        price_precision: 价格小数位数。
        amount_precision: 数量小数位数。
        min_order_amount: 最小下单数量。
    """

    symbol: str
    price_precision: int
    amount_precision: int
    min_order_amount: Decimal


@dataclass(frozen=True, slots=True)
class Ticker:
    """行情快照。

    Attributes:
        symbol: 交易对。
        last_price: 最新成交价。
        change_percent_24h: 24 小时涨跌幅（百分比）。
        volume_24h: 24 小时成交量。
        timestamp_ms: 行情时间（UTC Unix 毫秒）。
    """

    symbol: str
    last_price: Decimal
    change_percent_24h: Decimal
    volume_24h: Decimal
    timestamp_ms: int


@dataclass(frozen=True, slots=True)
class Kline:
    """一根 K 线。

    Attributes:
        open_time_ms: 开盘时间（UTC Unix 毫秒）。
        open/high/low/close: 开高低收价格。
        volume: 成交量。
        closed: 是否为已完成 K 线；指标计算只能使用 closed=True 的数据。
    """

    open_time_ms: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    closed: bool = True


@dataclass(frozen=True, slots=True)
class DepthLevel:
    """盘口一档挂单。

    Attributes:
        price: 挂单价格。
        volume: 挂单数量（合约张数）。
    """

    price: Decimal
    volume: Decimal


@dataclass(frozen=True, slots=True)
class MarketDepth:
    """盘口全量快照；每次推送整表替换，不维护增量对账。

    Attributes:
        symbol: 交易对。
        bids: 买盘，价格从高到低。
        asks: 卖盘，价格从低到高。
        ts_ms: 深度生成时间（UTC Unix 毫秒）。
        version: 交易所版本号，单连接内递增。
    """

    symbol: str
    bids: tuple[DepthLevel, ...]
    asks: tuple[DepthLevel, ...]
    ts_ms: int
    version: int = 0


@dataclass(frozen=True, slots=True)
class MarketTrade:
    """市场公共逐笔成交（taker 视角）。

    Attributes:
        symbol: 交易对。
        price: 成交价。
        volume: 成交量（币数量）。
        contracts: 成交量（合约张数）。
        direction: taker 方向，``buy``/``sell``；驱动盘口红绿显示。
        trade_id: 交易所侧成交序号。
        ts_ms: 成交时间（UTC Unix 毫秒）。
    """

    symbol: str
    price: Decimal
    volume: Decimal
    contracts: Decimal
    direction: str
    trade_id: str
    ts_ms: int
