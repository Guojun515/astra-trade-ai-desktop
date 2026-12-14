"""HTX 公共行情提供者。

行情是交易所的公共资源：同一个 HTX 对接下的实盘账户与模拟账户共用
一份行情实现（数据源见 :mod:`astra_trade.libs.exchange.htx.market.feed`，
实例共享见 :class:`astra_trade.libs.exchange.hub.ExchangeMarketHub`）。
"""

from __future__ import annotations

from dataclasses import replace

from astra_trade.libs.exchange.htx.market.feed import HtxMarketData
from astra_trade.libs.exchange.htx.transport.config import build_htx_config
from astra_trade.libs.exchange.htx.transport.rate_limit import HtxRateLimiter
from astra_trade.libs.exchange.htx.transport.rest import HtxRestClient
from astra_trade.libs.exchange.market import ExchangeMarket
from astra_trade.libs.exchange.providers import ProviderContext


class HtxMarketProvider:
    """HTX 公共行情提供者：与账户模式无关，实盘与模拟账户共用。"""

    exchange_code = "htx"

    def build_market(self, context: ProviderContext) -> ExchangeMarket:
        """构建公共行情；只使用公共接口，不带任何凭证。"""
        htx_config = build_htx_config(context.settings, context.config)
        # 行情是公共数据：显式清空凭证与交易开关，避免误用私有签名。
        public_config = replace(htx_config, api_key="", api_secret="", trading_enabled=False)
        client = HtxRestClient(public_config, limiter=HtxRateLimiter(public_config))
        return ExchangeMarket(
            HtxMarketData(client),
            exchange_code=self.exchange_code,
            closer=client.aclose,
        )


__all__ = ["HtxMarketProvider"]
