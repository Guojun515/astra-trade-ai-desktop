"""交易所适配层协议。

把“行情读取”和“交易执行”拆成两个协议：
- 行情适配器可以被 Agent / UI 读取；
- 交易适配器只能由 Trading Worker 使用，保证交易入口唯一。
"""

from __future__ import annotations

from typing import Protocol

from astra_trade.libs.exchange.models import Kline, SymbolInfo, Ticker


class MarketDataAdapter(Protocol):
    """行情数据适配器协议。"""

    async def get_symbols(self) -> list[SymbolInfo]:
        """获取交易所支持的全部交易对信息。"""
        ...

    async def get_ticker(self, symbol: str) -> Ticker:
        """获取单个交易对的行情快照。

        Args:
            symbol: 交易对名称。

        Returns:
            最新行情快照。
        """
        ...

    async def get_klines(
        self,
        symbol: str,
        interval: str,
        limit: int = 200,
    ) -> list[Kline]:
        """获取历史 K 线。

        Args:
            symbol: 交易对名称。
            interval: K 线周期。
            limit: 返回数量，默认 200。

        Returns:
            按时间升序排列的 K 线列表。
        """
        ...


class TradingAdapter(Protocol):
    """交易执行适配器协议（仅 Trading Worker 使用）。"""

    async def get_balance(self) -> dict[str, str]:
        """获取账户余额，返回币种到余额字符串的映射。"""
        ...
