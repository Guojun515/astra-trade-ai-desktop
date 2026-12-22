"""HTX 实盘交易实现。

行情是交易所的公共部分（见 :mod:`astra_trade.backend.modules.exchange.adapters.htx.market`），
本模块只负责账户维度的交易能力：下单适配器、持仓模式同步与连接释放。
"""

from __future__ import annotations

import structlog

from astra_trade.backend.infra.ports import MarketDataPort, TradingAdapter
from astra_trade.backend.modules.exchange.adapters.base import ProviderContext, TradingSession
from astra_trade.backend.modules.exchange.adapters.htx.client import HtxRestClient
from astra_trade.backend.modules.exchange.adapters.htx.common import (
    HtxConfig,
    HtxRateLimiter,
    build_htx_config,
)
from astra_trade.backend.modules.exchange.adapters.htx.trading.perp import HtxPerpAdapter
from astra_trade.backend.modules.exchange.adapters.registry import LIVE_MODE
from astra_trade.common.domain.account import ExchangeAccountConfig
from astra_trade.common.domain.exchange import IMPLEMENTED_ACCOUNT_TYPES
from astra_trade.common.domain.trading import ExchangeOrder

logger = structlog.get_logger(__name__)


class HtxLiveTradingSession:
    """HTX 实盘交易会话：持仓、订单与余额都来自真实交易所接口。"""

    def __init__(
        self,
        config: ExchangeAccountConfig,
        adapter: HtxPerpAdapter,
        client: HtxRestClient,
    ) -> None:
        """保存账户配置、适配器与私有客户端。"""
        self._config = config
        self._adapter = adapter
        self._client = client

    @property
    def adapter(self) -> TradingAdapter:
        """返回 HTX 永续合约适配器。"""
        return self._adapter

    async def sync_position_mode(self) -> None:
        """把账户持仓模式同步到 HTX；不一致时才发起切换。"""
        if not self._config.has_credentials:
            return
        try:
            current = await self._client.get_position_mode()
            if current.mode == self._config.position_mode:
                return
            await self._client.set_position_mode(self._config.position_mode)
            logger.info(
                "htx.position_mode_synced",
                account=self._config.key,
                mode=self._config.position_mode,
            )
        except Exception as exc:
            logger.warning(
                "htx.position_mode_sync_failed",
                account=self._config.key,
                error=str(exc),
            )

    async def poll_fills(self) -> list[ExchangeOrder]:
        """实盘成交由交易所回报驱动，无需本地撮合。"""
        return []

    async def aclose(self) -> None:
        """关闭私有 HTTP 连接池。"""
        await self._client.aclose()


class HtxLiveTradingProvider:
    """HTX 实盘交易提供者。

    Note:
        限频器按交易所对接（同一 UID）共享：HTX 按 UID 统计配额，
        同一对接下的多个账户必须复用同一个限频器。
    """

    exchange_code = "htx"
    mode = LIVE_MODE
    requires_credentials = True
    supported_account_types = IMPLEMENTED_ACCOUNT_TYPES

    def __init__(self) -> None:
        """创建按交易所对接共享的限频器池。"""
        self._limiters: dict[int, HtxRateLimiter] = {}

    def build_trading(self, context: ProviderContext, market: MarketDataPort) -> TradingSession:
        """构建 HTX 实盘交易会话；实盘取价直接走交易所接口。"""
        htx_config = build_htx_config(context.settings, context.config)
        limiter = self._limiter(context.config, htx_config)
        client = HtxRestClient(htx_config, limiter=limiter)
        adapter = HtxPerpAdapter(
            client,
            exchange_id=context.config.exchange_id,
            account_id=context.config.account_id,
        )
        return HtxLiveTradingSession(context.config, adapter, client)

    def _limiter(self, config: ExchangeAccountConfig, htx_config: HtxConfig) -> HtxRateLimiter:
        """按交易所对接主键返回共享限频器。"""
        limiter = self._limiters.get(config.exchange_id)
        if limiter is None:
            limiter = HtxRateLimiter(htx_config)
            self._limiters[config.exchange_id] = limiter
        return limiter


__all__ = ["HtxLiveTradingProvider", "HtxLiveTradingSession"]
