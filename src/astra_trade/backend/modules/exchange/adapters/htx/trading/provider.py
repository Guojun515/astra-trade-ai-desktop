"""HTX 实盘交易实现（含私有 WebSocket 订单/持仓/成交实时推送与断线重连对账标志）。

行情是交易所的公共部分（见 :mod:`astra_trade.backend.modules.exchange.adapters.htx.market`），
本模块只负责账户维度的交易能力：下单适配器、持仓模式同步、私有 WS 回报与连接释放。
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from contextlib import suppress

import structlog

from astra_trade.backend.infra.ports import MarketDataPort, TradingAdapter
from astra_trade.backend.modules.exchange.adapters.base import ProviderContext, TradingSession
from astra_trade.backend.modules.exchange.adapters.htx.client import (
    HtxRestClient,
    HtxWebSocketClient,
)
from astra_trade.backend.modules.exchange.adapters.htx.common import (
    HtxAccountBalance,
    HtxConfig,
    HtxFill,
    HtxOrder,
    HtxPosition,
    HtxRateLimiter,
    build_htx_config,
)
from astra_trade.backend.modules.exchange.adapters.htx.trading.perp import HtxPerpAdapter
from astra_trade.backend.modules.exchange.adapters.registry import LIVE_MODE
from astra_trade.common.domain.account import ExchangeAccountConfig
from astra_trade.common.domain.exchange import IMPLEMENTED_ACCOUNT_TYPES
from astra_trade.common.domain.trading import (
    AccountSnapshot,
    ExchangeOrder,
    FillSnapshot,
    PositionSnapshot,
)

logger = structlog.get_logger(__name__)


class HtxLiveTradingSession:
    """HTX 实盘交易会话：持仓、订单与余额来自真实交易所，支持私有 WS 实时回报。"""

    def __init__(
        self,
        config: ExchangeAccountConfig,
        adapter: HtxPerpAdapter,
        client: HtxRestClient,
        *,
        ws_client_factory: Callable[[], HtxWebSocketClient] | None = None,
    ) -> None:
        """保存账户配置、适配器、私有 REST 客户端与可选私有 WS 工厂。"""
        self._config = config
        self._adapter = adapter
        self._client = client
        self._ws_client_factory = ws_client_factory
        self._ws_client: HtxWebSocketClient | None = None
        self._ws_task: asyncio.Task[None] | None = None
        self._order_events: deque[ExchangeOrder] = deque(maxlen=500)
        self._position_events: deque[list[PositionSnapshot]] = deque(maxlen=50)
        self._account_events: deque[AccountSnapshot] = deque(maxlen=50)
        self._fill_events: deque[FillSnapshot] = deque(maxlen=500)
        self._needs_reconcile = False
        self._seen_disconnect = False
        self._last_reconnect_count = 0

    @property
    def adapter(self) -> TradingAdapter:
        """返回 HTX 永续合约适配器。"""
        return self._adapter

    @property
    def private_ws_connected(self) -> bool:
        """私有 WebSocket 是否处于在线连接状态。"""
        return self._ws_client is not None and self._ws_client.connected

    def consume_reconcile_flag(self) -> bool:
        """消费断线重连后待执行的 REST 对账标志。"""
        if not self._needs_reconcile:
            return False
        self._needs_reconcile = False
        return True

    async def start_private_stream(self) -> None:
        """启动私有 WS 订阅（account / positions / orders / trade），幂等可重入。"""
        if self._ws_client_factory is None or not self._config.has_credentials:
            return
        if self._ws_task is not None and not self._ws_task.done():
            return
        client = self._ws_client_factory()
        self._ws_client = client
        await client.start()
        for topic, sub_fn in (
            ("account", client.subscribe_account),
            ("positions", client.subscribe_positions),
            ("orders", client.subscribe_orders),
            ("trade", client.subscribe_fills),
        ):
            try:
                await sub_fn()
            except Exception as exc:
                logger.warning(
                    "htx.private_ws_subscribe_failed",
                    account=self._config.key,
                    topic=topic,
                    error=str(exc),
                )
        self._ws_task = asyncio.create_task(self._consume_private_ws(client))
        logger.info("htx.private_ws_started", account=self._config.key)

    async def _consume_private_ws(self, client: HtxWebSocketClient) -> None:
        """持续消费私有推送，缓存订单/持仓/账户/成交变化并在重连后置位对账标志。"""
        try:
            async for message in client.messages():
                if client.reconnect_count > self._last_reconnect_count:
                    self._last_reconnect_count = client.reconnect_count
                    self._seen_disconnect = False
                    self._needs_reconcile = True
                elif self._seen_disconnect and client.connected:
                    self._seen_disconnect = False
                    self._needs_reconcile = True
                if message.kind == "error":
                    self._seen_disconnect = True
                    continue
                if message.kind == "orders" and message.orders:
                    for order in message.orders:
                        if isinstance(order, HtxOrder):
                            self._order_events.append(self._adapter._to_exchange_order(order))
                elif message.kind == "account" and isinstance(message.account, HtxAccountBalance):
                    self._account_events.append(self._adapter._to_account(message.account))
                elif message.kind == "positions":
                    positions = [
                        self._adapter._to_position(pos)
                        for pos in message.positions
                        if isinstance(pos, HtxPosition)
                    ]
                    self._position_events.append(positions)
                elif message.kind == "trade" and message.fills:
                    for fill in message.fills:
                        if isinstance(fill, HtxFill) and fill.trade_id:
                            self._fill_events.append(self._adapter._to_fill(fill))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._seen_disconnect = True
            logger.warning("htx.private_ws_loop_error", account=self._config.key, error=str(exc))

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
        """排空私有 WS 收到的最新订单变化快照。"""
        if not self._order_events:
            return []
        drained: list[ExchangeOrder] = []
        while self._order_events:
            drained.append(self._order_events.popleft())
        return drained

    def poll_account(self) -> AccountSnapshot | None:
        """排空并返回私有 WS 收到的最新账户余额快照。"""
        if not self._account_events:
            return None
        latest = self._account_events[-1]
        self._account_events.clear()
        return latest

    def poll_positions(self) -> list[PositionSnapshot] | None:
        """排空并返回私有 WS 收到的最新持仓快照。"""
        if not self._position_events:
            return None
        latest = self._position_events[-1]
        self._position_events.clear()
        return latest

    def poll_trade_fills(self) -> list[FillSnapshot]:
        """排空私有 WS 收到的逐笔成交回报。"""
        if not self._fill_events:
            return []
        drained: list[FillSnapshot] = []
        while self._fill_events:
            drained.append(self._fill_events.popleft())
        return drained

    async def aclose(self) -> None:
        """关闭私有 WebSocket 与 HTTP 连接池（不撤销交易所端原生保护单）。"""
        if self._ws_task is not None:
            self._ws_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._ws_task
            self._ws_task = None
        if self._ws_client is not None:
            with suppress(Exception):
                await self._ws_client.stop()
            self._ws_client = None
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
        """构建 HTX 实盘交易会话（含私有 WS 客户端工厂）。"""
        _ = market
        htx_config = build_htx_config(context.settings, context.config)
        limiter = self._limiter(context.config, htx_config)
        client = HtxRestClient(htx_config, limiter=limiter)
        adapter = HtxPerpAdapter(
            client,
            exchange_id=context.config.exchange_id,
            account_id=context.config.account_id,
        )
        ws_factory = (
            (lambda: HtxWebSocketClient(htx_config, private=True))
            if context.config.has_credentials and not context.config.demo
            else None
        )
        return HtxLiveTradingSession(
            context.config,
            adapter,
            client,
            ws_client_factory=ws_factory,
        )

    def _limiter(self, config: ExchangeAccountConfig, htx_config: HtxConfig) -> HtxRateLimiter:
        """按交易所对接主键返回共享限频器。"""
        limiter = self._limiters.get(config.exchange_id)
        if limiter is None:
            limiter = HtxRateLimiter(htx_config)
            self._limiters[config.exchange_id] = limiter
        return limiter


__all__ = ["HtxLiveTradingProvider", "HtxLiveTradingSession"]
