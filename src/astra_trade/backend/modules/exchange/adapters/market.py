"""交易所公共行情会话。

行情属于交易所本身，与账户无关：同一个交易所对接下的实盘账户与模拟账户
共用同一份行情（同一个 REST 连接、同一套 K 线回源逻辑）。本模块把
:class:`astra_trade.backend.infra.ports.MarketDataPort` 包装成带生命周期的会话，
并集中实现 K 线缺口回源，供后台行情 API、K 线存储与策略共用。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from decimal import Decimal
from typing import Any, cast

from astra_trade.backend.infra.ports import MarketDataPort
from astra_trade.backend.modules.exchange.models.dto import Ticker
from astra_trade.common.domain.market import period_ms
from astra_trade.common.utils.time import utc_now_ms


class ExchangeMarket:
    """一个交易所的公共行情会话。

    Args:
        market: 具体行情来源（HTX REST 行情等）。
        exchange_code: 交易所编码，便于日志与诊断。
        closer: 释放底层连接的协程函数；为空表示无需释放。

    Note:
        同一个交易所对接下的所有账户共享一个实例（见
        :class:`astra_trade.backend.modules.exchange.adapters.hub.ExchangeMarketHub`），
        因此这里不保存任何账户维度状态。
    """

    def __init__(
        self,
        market: MarketDataPort,
        *,
        exchange_code: str,
        closer: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        """保存行情来源与释放钩子。"""
        self._market = market
        self._exchange_code = exchange_code
        self._closer = closer

    @property
    def exchange_code(self) -> str:
        """所属交易所编码。"""
        return self._exchange_code

    @property
    def market(self) -> MarketDataPort:
        """原始行情来源，便于测试与扩展。"""
        return self._market

    async def price(self, symbol: str) -> Decimal:
        """返回交易对最新价格。"""
        return await self._market.price(symbol)

    async def atr(self, symbol: str, timeframe: str, period: int) -> Decimal:
        """返回交易对的 ATR 值。"""
        return await self._market.atr(symbol, timeframe, period)

    async def contract_info(self, symbol: str) -> dict[str, object]:
        """返回交易对的合约规格。"""
        loader = getattr(self._market, "contract_info", None)
        if loader is None:
            raise NotImplementedError("当前行情源不支持读取合约规格")
        return cast(dict[str, object], await loader(symbol))

    async def ticker(self, symbol: str) -> dict[str, object]:
        """返回单个交易对的行情快照。"""
        return await self._market.ticker(symbol)

    async def ticker_snapshot(self, symbol: str) -> Ticker:
        """返回统一 Ticker 模型，供后台 REST 兜底与新鲜度维护。"""
        data = await self.ticker(symbol)
        return Ticker(
            symbol=symbol.upper(),
            last_price=Decimal(str(data.get("last_price") or 0)),
            change_percent_24h=Decimal(str(data.get("change_percent_24h") or 0)),
            volume_24h=Decimal(str(data.get("volume_24h") or 0)),
            timestamp_ms=utc_now_ms(),
        )

    async def tickers(self, symbols: Sequence[str] | None = None) -> dict[str, dict[str, object]]:
        """批量返回行情快照；未命中的交易对不会出现在结果中。"""
        return await self._market.tickers(symbols)

    async def klines(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, object]]:
        """返回 K 线字典列表，按开盘时间升序。"""
        return await self._market.klines(symbol, timeframe, limit)

    async def backfill_klines(
        self, symbol: str, timeframe: str, start_ms: int, end_ms: int
    ) -> list[dict[str, Any]]:
        """回源补齐指定时间区间的 K 线，并补上交易对与周期字段。"""
        limit = backfill_limit(timeframe, start_ms, end_ms)
        if limit is None:
            return []
        bars = await self._market.klines(symbol, timeframe, limit=limit)
        return [
            {**item, "symbol": symbol, "timeframe": timeframe}
            for item in bars
            if start_ms <= int(str(item.get("open_time_ms") or 0)) <= end_ms
        ]

    async def aclose(self) -> None:
        """释放底层连接；没有释放钩子时为空操作。"""
        if self._closer is not None:
            await self._closer()


def backfill_limit(timeframe: str, start_ms: int, end_ms: int) -> int | None:
    """按时间窗口估算需要回源的 K 线数量；周期非法时返回 ``None``。"""
    width = period_ms(timeframe)
    if width is None:
        return None
    span_bars = max(1, (end_ms - start_ms) // width + 2)
    return min(2000, span_bars + 10)


__all__ = ["ExchangeMarket", "backfill_limit"]
