"""HTX WebSocket 客户端。

- 公共行情：``wss://api.btcgateway.pro/linear-swap-ws``，订阅 K 线、24h 行情、
  盘口深度（``depth.$type`` 全量快照）与逐笔成交（``trade.detail``）；
- 私有数据：``wss://api.btcgateway.pro/ws/v5/notification``，先鉴权再订阅
  ``account`` / ``positions`` / ``orders`` / ``trade`` 主题。

公共与私有推送均使用 gzip 压缩；客户端负责解压、心跳响应、指数退避重连、
自动重订阅与 ``unsub`` 退订。
"""

from __future__ import annotations

import asyncio
import gzip
import json
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, suppress
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol, cast

import structlog
import websockets

from astra_trade.backend.modules.exchange.adapters.htx.client.rest import normalize_kline_period
from astra_trade.backend.modules.exchange.adapters.htx.common import (
    HtxAccountBalance,
    HtxAuthError,
    HtxConfig,
    HtxFill,
    HtxOrder,
    HtxPosition,
    HtxProtocolError,
    as_int,
    as_mapping,
    as_sequence,
    as_text,
    to_decimal,
    ws_auth_payload,
)
from astra_trade.backend.modules.exchange.models.dto import (
    DepthLevel,
    Kline,
    MarketDepth,
    MarketTrade,
    Ticker,
)

logger = structlog.get_logger(__name__)

Sleeper = Callable[[float], Awaitable[None]]


class WebSocketLike(Protocol):
    """``websockets`` 连接的最小协议，便于测试注入。"""

    async def send(self, message: str | bytes) -> None:
        """发送一条消息。"""
        ...

    async def recv(self) -> str | bytes:
        """接收一条消息。"""
        ...

    async def close(self) -> None:
        """关闭连接。"""
        ...


WebSocketFactory = Callable[..., AbstractAsyncContextManager[WebSocketLike]]


def decode_payload(raw: str | bytes) -> str:
    """解码 WebSocket 消息；私有消息为 gzip 压缩的二进制帧。

    Args:
        raw: 原始文本或二进制帧。

    Returns:
        解码后的文本；gzip 解压失败时按 UTF-8 容错解码。
    """
    if isinstance(raw, str):
        return raw
    try:
        return gzip.decompress(raw).decode("utf-8")
    except (OSError, EOFError):
        return raw.decode("utf-8", "replace")


def kline_topic(contract_code: str, period: str) -> str:
    """构造公共 K 线订阅主题。

    Args:
        contract_code: 合约代码。
        period: K 线周期。

    Returns:
        HTX 公共 K 线主题字符串。
    """
    return f"market.{contract_code}.kline.{normalize_kline_period(period)}"


def ticker_topic(contract_code: str) -> str:
    """构造公共行情订阅主题。

    Args:
        contract_code: 合约代码。

    Returns:
        HTX 公共行情主题字符串。
    """
    return f"market.{contract_code}.detail"


# 官方支持的深度档位类型：step0-5/14-17 为 150 档，step6-13/18-19 为 20 档。
DEPTH_STEPS = frozenset({f"step{index}" for index in range(20)})
# 盘口默认使用 20 档不合并深度：官方建议 UI 展示用 20 档全量快照，
# 150 档全量每 100ms 一推数据量过大；增量通道需要维护本地订单簿，展示场景不采用。
DEFAULT_DEPTH_STEP = "step6"


def depth_topic(contract_code: str, step: str = DEFAULT_DEPTH_STEP) -> str:
    """构造公共盘口深度订阅主题。

    Args:
        contract_code: 合约代码。
        step: 深度档位类型，默认 20 档不合并（``step6``）。

    Returns:
        HTX 公共深度主题字符串。

    Raises:
        HtxProtocolError: 档位不在官方支持列表。
    """
    if step not in DEPTH_STEPS:
        raise HtxProtocolError(f"不支持的深度档位: {step!r}，可用值: step0-step19")
    return f"market.{contract_code}.depth.{step}"


def trade_topic(contract_code: str) -> str:
    """构造公共逐笔成交订阅主题。

    Args:
        contract_code: 合约代码。

    Returns:
        HTX 公共逐笔成交主题字符串。
    """
    return f"market.{contract_code}.trade.detail"


@dataclass(frozen=True, slots=True)
class HtxPrivateSubscription:
    """V5 私有主题订阅。"""

    topic: str
    contract_code: str | None = None

    def to_payload(self, cid: str) -> dict[str, str]:
        """转换为订阅消息。``account`` 主题不需要 contract_code。

        Args:
            cid: 订阅请求 ID。

        Returns:
            可直接发送的订阅消息字典。
        """
        payload = {"op": "sub", "cid": cid, "topic": self.topic}
        if self.contract_code is not None:
            payload["contract_code"] = self.contract_code
        return payload


@dataclass(frozen=True, slots=True)
class HtxWsMessage:
    """解析后的 WebSocket 消息。"""

    kind: str
    channel: str = ""
    raw: Mapping[str, Any] = field(default_factory=dict)
    kline: Kline | None = None
    ticker: Ticker | None = None
    depth: MarketDepth | None = None
    trades: tuple[MarketTrade, ...] = ()
    account: HtxAccountBalance | None = None
    positions: tuple[HtxPosition, ...] = ()
    orders: tuple[HtxOrder, ...] = ()
    fills: tuple[HtxFill, ...] = ()
    error_code: str = ""
    error_message: str = ""


def _change_percent(close_price: Decimal, open_price: Decimal) -> Decimal:
    """计算相对开盘价的涨跌幅百分比。

    Args:
        close_price: 最新价。
        open_price: 开盘价。

    Returns:
        涨跌幅百分比；开盘价非正时返回 0。
    """
    if open_price <= 0:
        return Decimal("0")
    return (close_price - open_price) / open_price * Decimal("100")


def _parse_public_message(payload: Mapping[str, Any]) -> HtxWsMessage:
    """解析公共行情推送。

    Args:
        payload: HTX 公共 WebSocket 原始消息。

    Returns:
        解析后的 K 线、行情、深度、逐笔成交或未知类型消息。
    """
    channel = as_text(payload.get("ch"))
    tick = as_mapping(payload.get("tick"))
    if ".kline." in channel and tick:
        timestamp = as_int(tick.get("id")) * 1000
        return HtxWsMessage(
            kind="kline",
            channel=channel,
            raw=payload,
            kline=Kline(
                open_time_ms=timestamp,
                open=to_decimal(tick.get("open", "0"), field="open"),
                high=to_decimal(tick.get("high", "0"), field="high"),
                low=to_decimal(tick.get("low", "0"), field="low"),
                close=to_decimal(tick.get("close", "0"), field="close"),
                volume=to_decimal(tick.get("amount", tick.get("vol", "0")), field="amount"),
                # 公共 WS 没有明确的 K 线完成标记，指标计算应使用 REST 历史数据。
                closed=False,
            ),
        )
    # 注意：trade.detail 也以 .detail 结尾，必须先于 ticker 分支判断。
    if channel.endswith(".trade.detail") and tick:
        symbol = channel.removeprefix("market.").removesuffix(".trade.detail")
        trades = tuple(
            _parse_market_trade(symbol, as_mapping(item)) for item in as_sequence(tick.get("data"))
        )
        return HtxWsMessage(
            kind="trade_detail",
            channel=channel,
            raw=payload,
            trades=trades,
        )
    if ".depth." in channel and tick:
        symbol = channel.removeprefix("market.").split(".")[0]
        levels = _parse_depth_levels(tick)
        return HtxWsMessage(
            kind="depth",
            channel=channel,
            raw=payload,
            depth=MarketDepth(
                symbol=symbol,
                bids=levels[0],
                asks=levels[1],
                ts_ms=as_int(tick.get("ts")) or as_int(payload.get("ts")),
                version=as_int(tick.get("version")),
            ),
        )
    if channel.endswith(".detail") or channel.endswith(".detail.merged"):
        close_price = to_decimal(tick.get("close", "0"), field="close")
        open_price = to_decimal(tick.get("open", "0"), field="open")
        symbol = channel.removeprefix("market.").split(".")[0]
        return HtxWsMessage(
            kind="ticker",
            channel=channel,
            raw=payload,
            ticker=Ticker(
                symbol=symbol,
                last_price=close_price,
                change_percent_24h=_change_percent(close_price, open_price),
                volume_24h=to_decimal(tick.get("amount", tick.get("vol", "0")), field="amount"),
                timestamp_ms=as_int(tick.get("ts")),
            ),
        )
    return HtxWsMessage(kind="unknown", channel=channel, raw=payload)


def _parse_depth_levels(
    tick: Mapping[str, Any],
) -> tuple[tuple[DepthLevel, ...], tuple[DepthLevel, ...]]:
    """解析盘口买卖档位。

    Args:
        tick: HTX 深度推送的 ``tick`` 对象。

    Returns:
        ``(买盘, 卖盘)``；买盘价格从高到低，卖盘价格从低到高（交易所已排序）。
    """
    bids = tuple(
        DepthLevel(
            price=to_decimal(level[0], field="price"), volume=to_decimal(level[1], field="volume")
        )
        for level in (as_sequence(tick.get("bids")) if isinstance(tick.get("bids"), list) else [])
        if isinstance(level, (list, tuple)) and len(level) >= 2
    )
    asks = tuple(
        DepthLevel(
            price=to_decimal(level[0], field="price"), volume=to_decimal(level[1], field="volume")
        )
        for level in (as_sequence(tick.get("asks")) if isinstance(tick.get("asks"), list) else [])
        if isinstance(level, (list, tuple)) and len(level) >= 2
    )
    return bids, asks


def _parse_market_trade(symbol: str, item: Mapping[str, Any]) -> MarketTrade:
    """解析一笔公共逐笔成交。

    Args:
        symbol: 交易对。
        item: ``tick.data`` 中的单个成交对象。

    Returns:
        市场成交记录；amount 为张数，quantity 为币数量。
    """
    return MarketTrade(
        symbol=symbol,
        price=to_decimal(item.get("price", "0"), field="price"),
        volume=to_decimal(item.get("quantity", item.get("amount", "0")), field="quantity"),
        contracts=to_decimal(item.get("amount", "0"), field="amount"),
        direction=as_text(item.get("direction")),
        trade_id=as_text(item.get("id")),
        ts_ms=as_int(item.get("ts")),
    )


def _parse_private_message(payload: Mapping[str, Any]) -> HtxWsMessage:
    """解析私有数据推送。

    Args:
        payload: HTX 私有 WebSocket 原始消息。

    Returns:
        解析后的账户、持仓、订单、成交或未知类型消息。
    """
    topic = as_text(payload.get("topic") or payload.get("ch"))
    data = payload.get("data")
    if topic == "account" or topic.startswith("account."):
        return HtxWsMessage(
            kind="account",
            channel=topic,
            raw=payload,
            account=HtxAccountBalance.from_api(as_mapping(data)),
        )
    if topic == "positions" or topic.startswith("positions."):
        positions = tuple(HtxPosition.from_api(as_mapping(item)) for item in as_sequence(data))
        return HtxWsMessage(kind="positions", channel=topic, raw=payload, positions=positions)
    if topic in {"orders", "order"} or topic.startswith("orders.") or topic.startswith("order."):
        items = as_sequence(data) if isinstance(data, list) else [data]
        orders = tuple(HtxOrder.from_api(as_mapping(item)) for item in items if item)
        return HtxWsMessage(kind="orders", channel=topic, raw=payload, orders=orders)
    if (
        topic in {"trade", "match_orders"}
        or topic.startswith("trade.")
        or topic.startswith("match_orders.")
    ):
        fills = tuple(HtxFill.from_api(as_mapping(item)) for item in as_sequence(data))
        return HtxWsMessage(kind="trade", channel=topic, raw=payload, fills=fills)
    return HtxWsMessage(kind="unknown", channel=topic, raw=payload)


class HtxWebSocketClient:
    """带自动重连的 HTX WebSocket 客户端。"""

    def __init__(
        self,
        config: HtxConfig | None = None,
        *,
        private: bool = False,
        websocket_factory: WebSocketFactory | None = None,
        sleep: Sleeper = asyncio.sleep,
        heartbeat_interval: float = 20.0,
        reconnect_initial_seconds: float = 1.0,
        reconnect_max_seconds: float = 30.0,
        auth_timeout_seconds: float = 10.0,
        pong_timeout_seconds: float | None = None,
    ) -> None:
        """初始化 WebSocket 客户端。

        Args:
            config: HTX 连接配置；未提供时从全局 ``Settings`` 构建。
            private: True 时连接 V5 私有地址并执行鉴权；False 时连接公共行情地址。
            websocket_factory: 可注入的连接工厂，默认 ``websockets.connect``。
            sleep: 可注入的异步等待函数，便于测试重连退避。
            heartbeat_interval: 客户端主动心跳间隔（秒）。
            reconnect_initial_seconds: 首次重连等待时间。
            reconnect_max_seconds: 重连等待上限。
            auth_timeout_seconds: 私有连接鉴权超时时间。
            pong_timeout_seconds: 静默超时阈值（秒），超期未收到任何消息或心跳响应则强制重连；
                为空时取 ``max(heartbeat_interval * 3, 1.0)``。

        Raises:
            HtxConfigError: 配置校验失败或私有连接缺少凭证。
        """
        self.config = config or HtxConfig.from_settings()
        self.config.validate()
        self.private = private
        if private:
            self.config.require_credentials()
        self.url = self.config.ws_private_url if private else self.config.ws_public_url
        self._factory: WebSocketFactory = websocket_factory or cast(
            WebSocketFactory, websockets.connect
        )
        self._sleep = sleep
        self.heartbeat_interval = heartbeat_interval
        self.reconnect_initial_seconds = reconnect_initial_seconds
        self.reconnect_max_seconds = reconnect_max_seconds
        self.auth_timeout_seconds = auth_timeout_seconds
        self.pong_timeout_seconds = (
            pong_timeout_seconds
            if pong_timeout_seconds is not None
            else max(self.heartbeat_interval * 3.0, 1.0)
        )

        self._subscriptions: list[str] = []
        self._private_subscriptions: list[HtxPrivateSubscription] = []
        self._queue: asyncio.Queue[HtxWsMessage] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self._ws: WebSocketLike | None = None
        self._closed = False
        self._connected_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._last_error: Exception | None = None
        self._last_rx_monotonic: float = 0.0
        self.reconnect_count = 0

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    @property
    def connected(self) -> bool:
        """当前是否已连接并完成订阅。"""
        return self._connected_event.is_set()

    @property
    def last_error(self) -> Exception | None:
        """最近一次连接错误。"""
        return self._last_error

    async def __aenter__(self) -> HtxWebSocketClient:
        """进入异步上下文并启动连接。"""
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        """退出异步上下文并停止连接。"""
        await self.stop()

    async def start(self) -> None:
        """启动后台连接循环（非阻塞）。"""
        if self._task is not None and not self._task.done():
            return
        self._closed = False
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._run(), name="htx-websocket")

    async def stop(self) -> None:
        """停止连接并释放资源。"""
        self._closed = True
        self._stop_event.set()
        self._connected_event.clear()
        # 唤醒可能阻塞在 messages() 上的消费者。
        self._queue.put_nowait(HtxWsMessage(kind="closed"))
        if self._ws is not None:
            with suppress(Exception):
                await self._ws.close()
            self._ws = None
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def wait_connected(self, timeout: float = 5.0) -> None:
        """等待连接与订阅完成。

        Args:
            timeout: 最长等待秒数。

        Raises:
            TimeoutError: 在超时前未完成连接或订阅。
        """
        await asyncio.wait_for(self._connected_event.wait(), timeout=timeout)

    async def messages(self) -> AsyncIterator[HtxWsMessage]:
        """持续读取解析后的消息。

        Yields:
            连接生命周期内产生的每条消息。
        """
        while not self._closed:
            yield await self._queue.get()

    # ------------------------------------------------------------------
    # 订阅
    # ------------------------------------------------------------------
    async def subscribe_kline(self, contract_code: str, period: str) -> None:
        """订阅 K 线。

        Args:
            contract_code: 合约代码。
            period: K 线周期。

        Raises:
            HtxProtocolError: 在私有连接上订阅公共行情。
        """
        if self.private:
            raise HtxProtocolError("公共 K 线订阅不能用于私有连接")
        await self._add_public(kline_topic(contract_code, period))

    async def subscribe_ticker(self, contract_code: str) -> None:
        """订阅 24h 行情。

        Args:
            contract_code: 合约代码。

        Raises:
            HtxProtocolError: 在私有连接上订阅公共行情。
        """
        if self.private:
            raise HtxProtocolError("公共行情订阅不能用于私有连接")
        await self._add_public(ticker_topic(contract_code))

    async def subscribe_depth(self, contract_code: str, step: str = DEFAULT_DEPTH_STEP) -> None:
        """订阅盘口深度全量快照。

        Args:
            contract_code: 合约代码。
            step: 深度档位类型，默认 20 档不合并（``step6``）。

        Raises:
            HtxProtocolError: 在私有连接上订阅公共行情。
        """
        if self.private:
            raise HtxProtocolError("公共深度订阅不能用于私有连接")
        await self._add_public(depth_topic(contract_code, step))

    async def subscribe_trades(self, contract_code: str) -> None:
        """订阅公共逐笔成交。

        Args:
            contract_code: 合约代码。

        Raises:
            HtxProtocolError: 在私有连接上订阅公共行情。
        """
        if self.private:
            raise HtxProtocolError("公共成交订阅不能用于私有连接")
        await self._add_public(trade_topic(contract_code))

    async def unsubscribe_kline(self, contract_code: str, period: str) -> None:
        """退订 K 线。

        Args:
            contract_code: 合约代码。
            period: K 线周期。
        """
        await self._remove_public(kline_topic(contract_code, period))

    async def unsubscribe_ticker(self, contract_code: str) -> None:
        """退订 24h 行情。

        Args:
            contract_code: 合约代码。
        """
        await self._remove_public(ticker_topic(contract_code))

    async def unsubscribe_depth(self, contract_code: str, step: str = DEFAULT_DEPTH_STEP) -> None:
        """退订盘口深度。

        Args:
            contract_code: 合约代码。
            step: 深度档位类型。
        """
        await self._remove_public(depth_topic(contract_code, step))

    async def unsubscribe_trades(self, contract_code: str) -> None:
        """退订公共逐笔成交。

        Args:
            contract_code: 合约代码。
        """
        await self._remove_public(trade_topic(contract_code))

    async def subscribe_account(self) -> None:
        """订阅账户变化（仅私有连接）。"""
        await self._add_private(HtxPrivateSubscription("account"))

    async def subscribe_positions(self, contract_code: str = "*") -> None:
        """订阅持仓变化（仅私有连接）。

        Args:
            contract_code: 合约代码；``*`` 表示全部合约。
        """
        await self._add_private(HtxPrivateSubscription("positions", contract_code))

    async def subscribe_orders(self, contract_code: str = "*") -> None:
        """订阅订单变化（仅私有连接）。

        Args:
            contract_code: 合约代码；``*`` 表示全部合约。
        """
        await self._add_private(HtxPrivateSubscription("orders", contract_code))

    async def subscribe_fills(self, contract_code: str = "*") -> None:
        """订阅私有成交回报（仅私有连接，产出 ``HtxFill``）。

        Args:
            contract_code: 合约代码；``*`` 表示全部合约。
        """
        await self._add_private(HtxPrivateSubscription("trade", contract_code))

    async def _add_public(self, topic: str) -> None:
        """登记公共订阅；已连接时立即发送订阅消息。

        Args:
            topic: 公共订阅主题。
        """
        if topic in self._subscriptions:
            return
        self._subscriptions.append(topic)
        if self.connected:
            await self._send_public_subscription(topic)

    async def _remove_public(self, topic: str) -> None:
        """退订公共主题；已连接时立即发送退订消息。

        Args:
            topic: 公共订阅主题。
        """
        if topic not in self._subscriptions:
            return
        self._subscriptions.remove(topic)
        ws = self._ws
        if self.connected and ws is not None:
            await ws.send(json.dumps({"unsub": topic, "id": uuid.uuid4().hex[:12]}))

    async def _add_private(self, subscription: HtxPrivateSubscription) -> None:
        """登记私有订阅；已连接时立即发送订阅消息。

        Args:
            subscription: 私有主题订阅。

        Raises:
            HtxProtocolError: 当前是公共连接。
        """
        if not self.private:
            raise HtxProtocolError("私有主题只能用于私有 WebSocket 连接")
        if subscription in self._private_subscriptions:
            return
        self._private_subscriptions.append(subscription)
        if self.connected:
            await self._send_private_subscription(subscription)

    # ------------------------------------------------------------------
    # 连接循环
    # ------------------------------------------------------------------
    async def _run(self) -> None:
        """维护连接、心跳与指数退避重连的后台循环。"""
        backoff = self.reconnect_initial_seconds
        has_connected_once = False
        while not self._closed:
            try:
                async with self._factory(self.url) as ws:
                    self._ws = ws
                    self._last_error = None
                    if self.private:
                        await self._authenticate(ws)
                    await self._resubscribe(ws)
                    if has_connected_once:
                        self.reconnect_count += 1
                    has_connected_once = True
                    self._last_rx_monotonic = time.monotonic()
                    self._connected_event.set()
                    backoff = self.reconnect_initial_seconds
                    heartbeat = asyncio.create_task(self._heartbeat_loop(ws))
                    try:
                        while not self._closed:
                            try:
                                raw = await asyncio.wait_for(
                                    ws.recv(), timeout=self.pong_timeout_seconds
                                )
                            except TimeoutError as exc:
                                raise TimeoutError(
                                    f"WebSocket 超过 {self.pong_timeout_seconds:.1f}s 未收到任何消息或心跳响应"
                                ) from exc
                            self._last_rx_monotonic = time.monotonic()
                            await self._handle_raw(ws, raw)
                    finally:
                        heartbeat.cancel()
                        with suppress(asyncio.CancelledError):
                            await heartbeat
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = exc
                logger.warning("htx_ws_disconnected", url=self.url, error=str(exc))
                await self._enqueue(
                    HtxWsMessage(
                        kind="error",
                        error_code=type(exc).__name__,
                        error_message=str(exc),
                    )
                )
            finally:
                self._connected_event.clear()
                self._ws = None
            if self._closed:
                break
            await self._sleep(backoff)
            backoff = min(backoff * 2, self.reconnect_max_seconds)

    async def _authenticate(self, ws: WebSocketLike) -> None:
        """发送鉴权消息并等待交易所确认。

        Args:
            ws: 已建立的私有 WebSocket 连接。

        Raises:
            HtxAuthError: 鉴权失败或超时。
        """
        payload = ws_auth_payload(
            self.config.api_key,
            self.config.api_secret,
            self.config.ws_private_hostname,
            self.config.ws_private_path,
        )
        await ws.send(json.dumps(payload))
        deadline = asyncio.get_running_loop().time() + self.auth_timeout_seconds
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise HtxAuthError("2003", "私有 WebSocket 鉴权超时")
            raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
            message = self._decode_json(raw)
            if "ping" in message:
                await self._send_pong(ws, as_int(message.get("ping")))
                continue
            if message.get("op") == "auth":
                code = as_text(message.get("err-code") or message.get("err_code"))
                if code and code != "0":
                    raise HtxAuthError(
                        code, as_text(message.get("err-msg") or message.get("err_msg"))
                    )
                return
            # 鉴权确认前收到其他消息，交给统一处理器，避免丢失数据。
            await self._handle_payload(ws, message)

    async def _resubscribe(self, ws: WebSocketLike) -> None:
        """连接建立或重连后恢复所有订阅。

        Args:
            ws: 当前 WebSocket 连接。
        """
        if self.private:
            for subscription in self._private_subscriptions:
                await ws.send(json.dumps(subscription.to_payload(uuid.uuid4().hex[:12])))
        else:
            for topic in self._subscriptions:
                await ws.send(json.dumps({"sub": topic, "id": uuid.uuid4().hex[:12]}))

    async def _send_public_subscription(self, topic: str) -> None:
        """立即发送单个公共订阅。

        Args:
            topic: 公共订阅主题。
        """
        ws = self._ws
        if ws is None:
            return
        await ws.send(json.dumps({"sub": topic, "id": uuid.uuid4().hex[:12]}))

    async def _send_private_subscription(self, subscription: HtxPrivateSubscription) -> None:
        """立即发送单个私有订阅。

        Args:
            subscription: 私有主题订阅。
        """
        ws = self._ws
        if ws is None:
            return
        await ws.send(json.dumps(subscription.to_payload(uuid.uuid4().hex[:12])))

    async def _heartbeat_loop(self, ws: WebSocketLike) -> None:
        """按固定间隔发送心跳，保持连接活跃。

        Args:
            ws: 当前 WebSocket 连接。
        """
        while not self._closed:
            try:
                # 使用 stop 事件代替 sleep，避免测试注入的 sleep 变成忙循环。
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.heartbeat_interval)
                return
            except TimeoutError:
                pass
            if self._closed:
                return
            try:
                if self.private:
                    await ws.send(json.dumps({"op": "ping", "ts": int(time.time() * 1000)}))
                else:
                    await ws.send(json.dumps({"ping": int(time.time() * 1000)}))
            except Exception:
                return

    # ------------------------------------------------------------------
    # 消息处理
    # ------------------------------------------------------------------
    async def _handle_raw(self, ws: WebSocketLike, raw: str | bytes) -> None:
        """解码并分发一条原始 WebSocket 消息。

        Args:
            ws: 当前 WebSocket 连接。
            raw: 原始文本或压缩二进制帧。
        """
        await self._handle_payload(ws, self._decode_json(raw))

    @staticmethod
    def _decode_json(raw: str | bytes) -> Mapping[str, Any]:
        """解压并解析 WebSocket 消息。

        Args:
            raw: 原始文本或 gzip 压缩的二进制帧。

        Returns:
            解析后的 JSON 对象。

        Raises:
            HtxProtocolError: 消息不是合法 JSON 对象。
        """
        text = decode_payload(raw)
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise HtxProtocolError(f"HTX WebSocket 返回非 JSON 消息: {text[:200]!r}") from exc
        if not isinstance(payload, Mapping):
            raise HtxProtocolError("HTX WebSocket 消息不是 JSON 对象")
        return payload

    async def _handle_payload(self, ws: WebSocketLike, payload: Mapping[str, Any]) -> None:
        """处理心跳、响应与业务推送。

        Args:
            ws: 当前 WebSocket 连接。
            payload: 已解析的 JSON 消息。
        """
        if "ping" in payload:
            await self._send_pong(ws, as_int(payload.get("ping")))
            return
        if payload.get("op") == "pong" or "pong" in payload:
            return

        op = as_text(payload.get("op"))
        if op in {"auth", "sub", "unsub"}:
            code = as_text(payload.get("err-code") or payload.get("err_code"))
            if code and code != "0":
                await self._enqueue(
                    HtxWsMessage(
                        kind="error",
                        channel=as_text(payload.get("topic")),
                        raw=payload,
                        error_code=code,
                        error_message=as_text(payload.get("err-msg") or payload.get("err_msg")),
                    )
                )
                return
            await self._enqueue(
                HtxWsMessage(kind="response", channel=as_text(payload.get("topic")), raw=payload)
            )
            return

        if op == "notify" or self.private:
            await self._enqueue(_parse_private_message(payload))
            return
        await self._enqueue(_parse_public_message(payload))

    async def _send_pong(self, ws: WebSocketLike, timestamp: int) -> None:
        """回复交易所心跳。

        Args:
            ws: 当前 WebSocket 连接。
            timestamp: 对方心跳中的时间戳。
        """
        if self.private:
            await ws.send(json.dumps({"op": "pong", "ts": timestamp}))
        else:
            await ws.send(json.dumps({"pong": timestamp}))

    async def _enqueue(self, message: HtxWsMessage) -> None:
        """把消息放入消费队列。

        Args:
            message: 待投递的消息。
        """
        await self._queue.put(message)


__all__ = [
    "DEFAULT_DEPTH_STEP",
    "DEPTH_STEPS",
    "HtxPrivateSubscription",
    "HtxWebSocketClient",
    "HtxWsMessage",
    "decode_payload",
    "depth_topic",
    "kline_topic",
    "ticker_topic",
    "trade_topic",
]
