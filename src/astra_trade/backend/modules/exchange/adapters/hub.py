"""交易所公共行情共享中心。

行情属于交易所，不属于账户：同一个交易所对接下的实盘账户与模拟账户
共用同一份行情实例（同一个 REST 客户端、同一个限频器、同一份 K 线回源）。
本模块按交易所主键缓存行情会话，并用引用计数管理生命周期：账户构建时
``acquire``、退出时 ``release``，最后一个引用释放后才真正关闭连接，
避免先退出的账户把其他账户正在使用的连接一起关掉。
"""

from __future__ import annotations

import structlog

from astra_trade.backend.modules.exchange.adapters.base import (
    ProviderContext,
    UnsupportedExchangeError,
)
from astra_trade.backend.modules.exchange.adapters.market import ExchangeMarket
from astra_trade.backend.modules.exchange.adapters.registry import ExchangeProviderRegistry

logger = structlog.get_logger(__name__)


class ExchangeMarketHub:
    """按交易所共享公共行情实例，并按引用计数释放。

    Args:
        registry: 提供者注册表，用于在首次访问时构建行情实现。
    """

    def __init__(self, registry: ExchangeProviderRegistry) -> None:
        """创建空的行情缓存与引用计数。"""
        self._registry = registry
        self._markets: dict[int, ExchangeMarket] = {}
        self._refs: dict[int, int] = {}

    def acquire(self, context: ProviderContext) -> ExchangeMarket:
        """返回该交易所共享的行情实例并增加一次引用。

        Raises:
            UnsupportedExchangeError: 该交易所没有行情实现。
        """
        key = context.config.exchange_id
        market = self._markets.get(key)
        if market is not None:
            self._refs[key] = self._refs.get(key, 1) + 1
            return market
        try:
            market = self._registry.build_market(context)
        except UnsupportedExchangeError:
            raise
        except Exception as exc:
            logger.warning(
                "market.build_failed",
                exchange=context.config.exchange.exchange_no,
                error=str(exc),
            )
            raise
        self._markets[key] = market
        self._refs[key] = 1
        logger.info(
            "market.created",
            exchange=context.config.exchange.exchange_no,
            exchange_code=market.exchange_code,
            exchanges=len(self._markets),
        )
        return market

    async def release(self, exchange_id: int) -> None:
        """释放一次引用；最后一个账户退出时关闭连接并移出缓存。"""
        count = self._refs.get(exchange_id, 0)
        if count <= 0:
            return
        if count > 1:
            self._refs[exchange_id] = count - 1
            return
        self._refs.pop(exchange_id, None)
        market = self._markets.pop(exchange_id, None)
        if market is None:
            return
        try:
            await market.aclose()
        except Exception:
            logger.exception(
                "market.close_failed",
                exchange_code=market.exchange_code,
            )
        else:
            logger.info("market.closed", exchange_code=market.exchange_code)

    def peek(self, exchange_id: int) -> ExchangeMarket | None:
        """只读查询已缓存的行情，不存在时返回空。"""
        return self._markets.get(exchange_id)

    @property
    def size(self) -> int:
        """已缓存的交易所数量。"""
        return len(self._markets)

    async def aclose(self) -> None:
        """关闭全部行情连接并清空引用计数；重复调用安全。"""
        markets = list(self._markets.values())
        self._markets.clear()
        self._refs.clear()
        for market in markets:
            try:
                await market.aclose()
            except Exception:
                logger.exception(
                    "market.close_failed",
                    exchange_code=market.exchange_code,
                )


__all__ = ["ExchangeMarketHub"]
