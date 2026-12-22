"""HTX 公共行情：最新价、行情快照、K 线与 ATR。

行情属于交易所，与账户模式无关：一个 HTX 对接下的实盘账户与模拟账户
共用同一份行情数据源；会话包装与共享由
:mod:`astra_trade.backend.modules.exchange.adapters.market` 负责。
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from astra_trade.backend.modules.exchange.adapters.htx.client import HtxRestClient
from astra_trade.backend.modules.exchange.models.dto import Ticker
from astra_trade.common.domain.atr import calculate_atr


class HtxMarketData:
    """基于 HTX REST 的行情与 ATR 服务。"""

    def __init__(self, client: HtxRestClient) -> None:
        """绑定交易所客户端。"""
        self._client = client

    async def price(self, symbol: str) -> Decimal:
        """返回最新成交价。"""
        ticker = await self._client.get_ticker(symbol)
        return ticker.last_price

    async def atr(self, symbol: str, timeframe: str, period: int) -> Decimal:
        """获取 K 线并计算 ATR。"""
        klines = await self._client.get_klines(symbol, timeframe, limit=max(period + 5, 30))
        return calculate_atr(klines, period, timeframe=timeframe)

    async def contract_info(self, symbol: str) -> dict[str, object]:
        """返回交易所公布的合约规格。"""
        contract = await self._client.get_contract(symbol)
        return {
            "symbol": contract.contract_code,
            "contract_size": str(contract.contract_size),
            "price_tick": str(contract.price_tick),
            "min_volume": str(contract.min_volume),
            "max_volume": str(contract.max_volume) if contract.max_volume is not None else None,
            "tradable": contract.is_tradable,
        }

    async def ticker(self, symbol: str) -> dict[str, object]:
        """返回行情字典。"""
        return _ticker_dict(await self._client.get_ticker(symbol))

    async def tickers(self, symbols: Sequence[str] | None = None) -> dict[str, dict[str, object]]:
        """批量返回行情字典；未命中的交易对不会出现在结果中。"""
        items = await self._client.get_tickers(symbols)
        return {code: _ticker_dict(ticker) for code, ticker in items.items()}

    async def klines(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, object]]:
        """返回 K 线字典列表。"""
        items = await self._client.get_klines(symbol, timeframe, limit=limit)
        return [
            {
                "open_time_ms": item.open_time_ms,
                "open": str(item.open),
                "high": str(item.high),
                "low": str(item.low),
                "close": str(item.close),
                "volume": str(item.volume),
                "closed": item.closed,
            }
            for item in items
        ]

    async def funding_rate(self, symbol: str) -> Decimal:
        """获取当前资金费率。"""
        return await self._client.get_funding_rate(symbol)

    async def open_interest(self, symbol: str) -> dict[str, str]:
        """获取当前未平仓量。"""
        return await self._client.get_open_interest(symbol)

    async def elite_account_ratio(self, symbol: str, period: str = "60min") -> dict[str, str]:
        """获取精英账户多空比。"""
        return await self._client.get_elite_account_ratio(symbol, period)

    async def elite_position_ratio(self, symbol: str, period: str = "60min") -> dict[str, str]:
        """获取精英持仓多空比。"""
        return await self._client.get_elite_position_ratio(symbol, period)


def _ticker_dict(ticker: Ticker) -> dict[str, object]:
    """把行情模型转换为 JSON 友好的字典。"""
    return {
        "symbol": ticker.symbol,
        "last_price": str(ticker.last_price),
        "change_percent_24h": str(ticker.change_percent_24h),
        "volume_24h": str(ticker.volume_24h),
        "timestamp_ms": ticker.timestamp_ms,
    }


__all__ = ["HtxMarketData"]
