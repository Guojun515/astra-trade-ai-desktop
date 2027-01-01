"""HTX WebSocket 客户端测试（使用伪连接，不需要网络）。"""

from __future__ import annotations

import asyncio
import gzip
import json
from decimal import Decimal
from typing import Any

from astra_trade.backend.modules.exchange.adapters.htx.client.ws import (
    HtxWebSocketClient,
    decode_payload,
    depth_topic,
    kline_topic,
    ticker_topic,
    trade_topic,
)
from astra_trade.backend.modules.exchange.adapters.htx.common.auth import ws_auth_payload
from astra_trade.backend.modules.exchange.adapters.htx.common.config import HtxConfig


async def no_sleep(_: float) -> None:
    """替代真实休眠，供重连逻辑在测试中立即返回。

    Args:
        _: 本应休眠的秒数，此处忽略。
    """
    return None


class FakeWebSocket:
    """可注入的 WebSocket 替身。"""

    def __init__(
        self,
        incoming: asyncio.Queue[str | bytes] | None = None,
        *,
        fail_recv: int | None = None,
    ) -> None:
        """初始化伪连接的收发状态。

        Args:
            incoming: 预置的接收消息队列。
            fail_recv: 接收指定次数后模拟断线；None 表示不断线。
        """
        self.incoming = incoming or asyncio.Queue()
        self.sent: list[dict[str, Any]] = []
        self.fail_recv = fail_recv
        self.recv_calls = 0
        self.closed = False

    async def send(self, message: str | bytes) -> None:
        """解析并记录客户端发送的消息。

        Args:
            message: JSON 文本或经过编码的字节消息。
        """
        if isinstance(message, bytes):
            self.sent.append(json.loads(message.decode()))
        else:
            self.sent.append(json.loads(message))

    async def recv(self) -> str | bytes:
        """从队列取出一条消息，并按需模拟连接断开。

        Returns:
            接收到的 JSON 文本或字节消息。

        Raises:
            ConnectionError: 当接收次数超过 fail_recv 或收到断线信号时模拟断线。
        """
        self.recv_calls += 1
        if self.fail_recv is not None and self.recv_calls > self.fail_recv:
            raise ConnectionError("fake disconnect")
        item = await self.incoming.get()
        if item == "__DISCONNECT__":
            raise ConnectionError("fake disconnect")
        return item

    async def close(self) -> None:
        """标记伪连接为已关闭。"""
        self.closed = True


class FakeContext:
    """模拟 websockets 连接的异步上下文管理器。"""

    def __init__(self, ws: FakeWebSocket) -> None:
        """保存被包装的伪连接。

        Args:
            ws: 需要由上下文管理的伪连接。
        """
        self.ws = ws

    async def __aenter__(self) -> FakeWebSocket:
        """进入上下文并返回伪连接。

        Returns:
            被包装的伪连接。
        """
        return self.ws

    async def __aexit__(self, *_: object) -> None:
        """退出上下文时关闭伪连接。

        Args:
            *_: 异步上下文管理器传入的异常信息，此处忽略。
        """
        await self.ws.close()


class FakeFactory:
    """按调用顺序返回预置连接。"""

    def __init__(self, sockets: list[FakeWebSocket]) -> None:
        """保存预置连接序列。

        Args:
            sockets: 依次返回的伪连接列表。
        """
        self.sockets = sockets
        self.calls = 0

    def __call__(self, url: str, **_: object) -> FakeContext:
        """返回下一个伪连接的上下文，超出序列时复用最后一个。

        Args:
            url: 连接地址，仅用于记录调用。
            **_: 其他连接参数，此处忽略。

        Returns:
            包装所选伪连接的异步上下文。
        """
        self.calls += 1
        index = min(self.calls - 1, len(self.sockets) - 1)
        return FakeContext(self.sockets[index])


def build_config() -> HtxConfig:
    """构造关闭限频并带测试凭证的 WebSocket 配置。

    Returns:
        测试用 HTX 配置。
    """
    return HtxConfig(
        api_key="test-key",
        api_secret="test-secret",
        rate_limit_enabled=False,
    )


async def wait_until(predicate: Any, timeout: float = 2.0) -> None:
    """轮询等待条件成立，超时则抛出断言错误。

    Args:
        predicate: 无参数的可调用对象，返回真值时结束等待。
        timeout: 最长等待秒数，默认为 2 秒。

    Raises:
        AssertionError: 等待超过 timeout 后条件仍未成立。
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("等待条件超时")
        await asyncio.sleep(0.01)


def test_decode_payload_handles_gzip_and_text() -> None:
    """验证 gzip 压缩负载被解压，纯文本负载保持原样。"""
    payload = {"op": "notify", "topic": "account"}
    compressed = gzip.compress(json.dumps(payload).encode())
    assert json.loads(decode_payload(compressed)) == payload
    assert decode_payload('{"a":1}') == '{"a":1}'


async def test_public_kline_and_pong() -> None:
    """验证公开频道订阅 K 线、响应心跳并推送未完结的 K 线消息。"""
    queue: asyncio.Queue[str | bytes] = asyncio.Queue()
    ws = FakeWebSocket(queue)
    factory = FakeFactory([ws])
    client = HtxWebSocketClient(
        build_config(),
        websocket_factory=factory,  # type: ignore[arg-type]
        sleep=no_sleep,
        heartbeat_interval=3600,
    )

    await client.subscribe_kline("BTC-USDT", "1m")
    queue.put_nowait(json.dumps({"ping": 123}))
    queue.put_nowait(
        json.dumps(
            {
                "ch": "market.BTC-USDT.kline.1min",
                "ts": 1700000000000,
                "tick": {
                    "id": 1700000000,
                    "open": 100,
                    "high": 110,
                    "low": 90,
                    "close": 105,
                    "amount": 1.5,
                    "vol": 1500,
                },
            }
        )
    )

    await client.start()
    try:
        await client.wait_connected()
        stream = client.messages()
        message = await asyncio.wait_for(stream.__anext__(), timeout=2)
        assert message.kind == "kline"
        assert message.kline is not None
        assert message.kline.close == 105
        assert message.kline.closed is False
        await stream.aclose()

        assert ws.sent[0]["sub"] == kline_topic("BTC-USDT", "1m")
        assert {"pong": 123} in ws.sent
    finally:
        await client.stop()


async def test_private_auth_subscribe_and_positions() -> None:
    """验证私有连接先鉴权并订阅持仓，再推送解压后的持仓快照。"""
    queue: asyncio.Queue[str | bytes] = asyncio.Queue()
    ws = FakeWebSocket(queue)
    factory = FakeFactory([ws])
    client = HtxWebSocketClient(
        build_config(),
        private=True,
        websocket_factory=factory,  # type: ignore[arg-type]
        sleep=no_sleep,
        heartbeat_interval=3600,
    )

    queue.put_nowait(json.dumps({"op": "auth", "type": "api", "ts": 1}))
    queue.put_nowait(
        gzip.compress(
            json.dumps(
                {
                    "op": "notify",
                    "topic": "positions",
                    "contract_code": "BTC-USDT",
                    "ts": 1700000000000,
                    "event": "snapshot",
                    "data": [
                        {
                            "contract_code": "BTC-USDT",
                            "position_side": "both",
                            "direction": "buy",
                            "margin_mode": "cross",
                            "open_avg_price": "100",
                            "volume": "1",
                            "available": "1",
                            "lever_rate": 10,
                            "initial_margin": "10",
                            "maintenance_margin": "1",
                            "profit_unreal": "0.5",
                            "profit_rate": "0.01",
                            "margin_rate": "0.1",
                        }
                    ],
                }
            ).encode()
        )
    )

    await client.subscribe_positions("BTC-USDT")
    await client.start()
    try:
        await client.wait_connected()
        auth = ws.sent[0]
        assert auth["op"] == "auth"
        expected = ws_auth_payload(
            "test-key",
            "test-secret",
            "api.btcgateway.pro",
            "/ws/v5/notification",
            timestamp=auth["Timestamp"],
        )
        assert auth["Signature"] == expected["Signature"]
        assert auth["AccessKeyId"] == "test-key"

        subscription = next(message for message in ws.sent if message.get("op") == "sub")
        assert subscription["topic"] == "positions"
        assert subscription["contract_code"] == "BTC-USDT"

        stream = client.messages()
        message = await asyncio.wait_for(stream.__anext__(), timeout=2)
        assert message.kind == "positions"
        assert len(message.positions) == 1
        assert message.positions[0].contract_code == "BTC-USDT"
        assert message.positions[0].volume == 1
        await stream.aclose()
    finally:
        await client.stop()


async def test_reconnect_and_resubscribe() -> None:
    """验证连接断开后会自动重连并重新订阅原有行情频道。"""
    first = FakeWebSocket(fail_recv=0)
    second_queue: asyncio.Queue[str | bytes] = asyncio.Queue()
    second = FakeWebSocket(second_queue)
    second_queue.put_nowait(
        json.dumps(
            {
                "ch": "market.BTC-USDT.detail",
                "tick": {"open": "100", "close": "101", "amount": "2", "ts": 1700000000000},
            }
        )
    )
    factory = FakeFactory([first, second])
    client = HtxWebSocketClient(
        build_config(),
        websocket_factory=factory,  # type: ignore[arg-type]
        sleep=no_sleep,
        heartbeat_interval=3600,
    )

    await client.subscribe_ticker("BTC-USDT")
    await client.start()
    try:
        await wait_until(lambda: factory.calls >= 2)
        stream = client.messages()
        message = await asyncio.wait_for(stream.__anext__(), timeout=2)
        while message.kind == "error":
            message = await asyncio.wait_for(stream.__anext__(), timeout=2)
        assert message.kind == "ticker"
        assert message.ticker is not None
        assert message.ticker.last_price == 101
        assert client.reconnect_count >= 1
        assert any(item.get("sub") == ticker_topic("BTC-USDT") for item in second.sent)
        await stream.aclose()
    finally:
        await client.stop()


async def test_depth_subscription_and_parse() -> None:
    """验证深度订阅、推送解析与 20 档快照字段。"""
    queue: asyncio.Queue[str | bytes] = asyncio.Queue()
    ws = FakeWebSocket(queue)
    factory = FakeFactory([ws])
    client = HtxWebSocketClient(
        build_config(),
        websocket_factory=factory,  # type: ignore[arg-type]
        sleep=no_sleep,
        heartbeat_interval=3600,
    )

    await client.subscribe_depth("BTC-USDT")
    queue.put_nowait(
        json.dumps(
            {
                "ch": "market.BTC-USDT.depth.step6",
                "ts": 1700000000000,
                "tick": {
                    "mrid": 131596447,
                    "id": 1700000000,
                    "bids": [[13071.9, 38], [13068, 5]],
                    "asks": [[13081.9, 197], [13099.7, 371]],
                    "ts": 1700000000123,
                    "version": 1603707576,
                },
            }
        )
    )

    await client.start()
    try:
        await client.wait_connected()
        stream = client.messages()
        message = await asyncio.wait_for(stream.__anext__(), timeout=2)
        while message.kind in {"error", "response"}:
            message = await asyncio.wait_for(stream.__anext__(), timeout=2)
        assert message.kind == "depth"
        assert message.depth is not None
        assert message.depth.symbol == "BTC-USDT"
        assert message.depth.version == 1603707576
        assert message.depth.ts_ms == 1700000000123
        assert [level.price for level in message.depth.bids] == [
            Decimal("13071.9"),
            Decimal("13068"),
        ]
        assert [level.volume for level in message.depth.bids] == [Decimal("38"), Decimal("5")]
        assert message.depth.asks[0].price == Decimal("13081.9")
        assert ws.sent[0]["sub"] == depth_topic("BTC-USDT")
        assert ws.sent[0]["sub"] == "market.BTC-USDT.depth.step6"
        await stream.aclose()
    finally:
        await client.stop()


async def test_trade_detail_subscription_and_parse() -> None:
    """验证逐笔成交订阅与 taker 方向解析；优先使用币数量字段。"""
    queue: asyncio.Queue[str | bytes] = asyncio.Queue()
    ws = FakeWebSocket(queue)
    factory = FakeFactory([ws])
    client = HtxWebSocketClient(
        build_config(),
        websocket_factory=factory,  # type: ignore[arg-type]
        sleep=no_sleep,
        heartbeat_interval=3600,
    )

    await client.subscribe_trades("BTC-USDT")
    queue.put_nowait(
        json.dumps(
            {
                "ch": "market.BTC-USDT.trade.detail",
                "ts": 1700000000000,
                "tick": {
                    "id": 113843672389,
                    "ts": 1700000000123,
                    "data": [
                        {
                            "id": 1138436723890000,
                            "ts": 1700000000123,
                            "price": 27000.5,
                            "amount": 120,
                            "quantity": 0.157,
                            "direction": "sell",
                        },
                        {
                            "id": 1138436723890001,
                            "ts": 1700000000123,
                            "price": 27000.6,
                            "amount": 2,
                            "quantity": 0.003,
                            "direction": "buy",
                        },
                    ],
                },
            }
        )
    )

    await client.start()
    try:
        await client.wait_connected()
        stream = client.messages()
        message = await asyncio.wait_for(stream.__anext__(), timeout=2)
        while message.kind in {"error", "response"}:
            message = await asyncio.wait_for(stream.__anext__(), timeout=2)
        assert message.kind == "trade_detail"
        assert len(message.trades) == 2
        first = message.trades[0]
        assert first.symbol == "BTC-USDT"
        assert first.price == Decimal("27000.5")
        assert first.volume == Decimal("0.157")
        assert first.contracts == Decimal("120")
        assert first.direction == "sell"
        assert first.trade_id == "1138436723890000"
        assert first.ts_ms == 1700000000123
        assert ws.sent[0]["sub"] == trade_topic("BTC-USDT")
        assert ws.sent[0]["sub"] == "market.BTC-USDT.trade.detail"
        await stream.aclose()
    finally:
        await client.stop()


async def test_trade_detail_not_swallowed_by_ticker_branch() -> None:
    """验证 trade.detail 不会被 .detail 的 ticker 分支误解析。"""
    from astra_trade.backend.modules.exchange.adapters.htx.client.ws import _parse_public_message

    payload = {
        "ch": "market.BTC-USDT.trade.detail",
        "tick": {"id": 1, "ts": 1, "data": []},
    }
    message = _parse_public_message(payload)
    assert message.kind == "trade_detail"


async def test_unsubscribe_sends_unsub_and_updates_resubscribe_set() -> None:
    """验证退订发送 unsub 消息，且重连后不再重订阅已退订主题。"""
    first_queue: asyncio.Queue[str | bytes] = asyncio.Queue()
    first = FakeWebSocket(first_queue)
    second_queue: asyncio.Queue[str | bytes] = asyncio.Queue()
    second = FakeWebSocket(second_queue)
    factory = FakeFactory([first, second])
    client = HtxWebSocketClient(
        build_config(),
        websocket_factory=factory,  # type: ignore[arg-type]
        sleep=no_sleep,
        heartbeat_interval=3600,
    )

    await client.subscribe_ticker("BTC-USDT")
    await client.subscribe_depth("BTC-USDT")
    await client.subscribe_trades("BTC-USDT")
    await client.subscribe_kline("BTC-USDT", "1m")
    await client.start()
    try:
        await client.wait_connected()
        await client.unsubscribe_ticker("BTC-USDT")
        await client.unsubscribe_depth("BTC-USDT")
        await wait_until(
            lambda: (
                any(item.get("unsub") == ticker_topic("BTC-USDT") for item in first.sent)
                and any(item.get("unsub") == depth_topic("BTC-USDT") for item in first.sent)
            )
        )
        # 确认两条退订均已在首条连接发出后，再确定性触发断线重连。
        first_queue.put_nowait("__DISCONNECT__")
        await wait_until(lambda: factory.calls >= 2)
        await wait_until(
            lambda: {
                trade_topic("BTC-USDT"),
                kline_topic("BTC-USDT", "1m"),
            }.issubset({item.get("sub") for item in second.sent if "sub" in item})
        )
        resubscribed = {item.get("sub") for item in second.sent if "sub" in item}
        assert resubscribed == {
            trade_topic("BTC-USDT"),
            kline_topic("BTC-USDT", "1m"),
        }
    finally:
        await client.stop()


async def test_invalid_depth_step_rejected() -> None:
    """验证非法深度档位被拒绝。"""
    from astra_trade.backend.modules.exchange.adapters.htx.client.ws import depth_topic
    from astra_trade.backend.modules.exchange.adapters.htx.common.errors import HtxProtocolError

    try:
        depth_topic("BTC-USDT", "step99")
    except HtxProtocolError:
        pass
    else:
        raise AssertionError("step99 应当被拒绝")
