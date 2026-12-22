"""行情流总线测试：引用计数订阅、状态聚合与兴趣路由（不需要网络）。"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from astra_trade.backend.modules.exchange.adapters.htx.client.ws import HtxWsMessage
from astra_trade.backend.modules.exchange.models.dto.exchange import (
    DepthLevel,
    Kline,
    MarketDepth,
    MarketTrade,
    Ticker,
)
from astra_trade.backend.modules.market.common.freshness import MarketFreshnessGuard
from astra_trade.backend.modules.market.job.market_stream import (
    TRADE_BUFFER_LIMIT,
    MarketInterestRouter,
    MarketStreamHub,
)
from astra_trade.backend.modules.trading.service.runtime import TradingWorkerRuntime
from astra_trade.common.utils.time import utc_now_ms


class FakeStreamClient:
    """记录订阅并回放预置消息的伪公共客户端。"""

    def __init__(self) -> None:
        self.subscriptions: list[str] = []
        self.unsubscriptions: list[str] = []
        self.incoming: asyncio.Queue[Any] = asyncio.Queue()
        self.connected = True

    async def start(self) -> None:
        """无需真实连接。"""
        return None

    async def stop(self) -> None:
        """无需真实断开。"""
        return None

    async def messages(self):  # type: ignore[no-untyped-def]
        """按队列持续产出消息。"""
        while True:
            item = await self.incoming.get()
            if item is None:
                return
            yield item

    async def subscribe_ticker(self, symbol: str) -> None:
        self.subscriptions.append(f"market.{symbol}.detail")

    async def subscribe_kline(self, symbol: str, period: str) -> None:
        self.subscriptions.append(f"market.{symbol}.kline.{period}")

    async def subscribe_depth(self, symbol: str) -> None:
        self.subscriptions.append(f"market.{symbol}.depth.step6")

    async def subscribe_trades(self, symbol: str) -> None:
        self.subscriptions.append(f"market.{symbol}.trade.detail")

    async def unsubscribe_ticker(self, symbol: str) -> None:
        self.unsubscriptions.append(f"market.{symbol}.detail")

    async def unsubscribe_kline(self, symbol: str, period: str) -> None:
        self.unsubscriptions.append(f"market.{symbol}.kline.{period}")

    async def unsubscribe_depth(self, symbol: str) -> None:
        self.unsubscriptions.append(f"market.{symbol}.depth.step6")

    async def unsubscribe_trades(self, symbol: str) -> None:
        self.unsubscriptions.append(f"market.{symbol}.trade.detail")


def ticker_message(symbol: str, price: str) -> HtxWsMessage:
    """构造一条 detail 行情推送消息。"""
    return HtxWsMessage(
        kind="ticker",
        ticker=Ticker(
            symbol=symbol,
            last_price=Decimal(price),
            change_percent_24h=Decimal("1.5"),
            volume_24h=Decimal("123"),
            timestamp_ms=1700000000000,
        ),
    )


def trade_message(symbol: str, index: int) -> HtxWsMessage:
    """构造一条逐笔成交推送消息。"""
    return HtxWsMessage(
        kind="trade_detail",
        trades=(
            MarketTrade(
                symbol=symbol,
                price=Decimal("100"),
                volume=Decimal("1"),
                contracts=Decimal("1000"),
                direction="buy",
                trade_id=str(index),
                ts_ms=1700000000000 + index,
            ),
        ),
    )


async def wait_until(predicate: Any, timeout: float = 2.0) -> None:
    """轮询等待条件成立。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("等待条件超时")
        await asyncio.sleep(0.01)


async def wait_for_event(
    queue: asyncio.Queue[dict[str, Any]], channel: str, timeout: float = 2.0
) -> dict[str, Any]:
    """从订阅队列取出第一条指定类型的事件。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        try:
            event = queue.get_nowait()
        except asyncio.QueueEmpty:
            if loop.time() > deadline:
                raise AssertionError(f"等待 {channel} 事件超时") from None
            await asyncio.sleep(0.01)
            continue
        if event["channel"] == channel:
            return event


async def test_hub_refcounts_and_flush() -> None:
    """验证引用计数订阅与聚合冲洗产出 ticker 事件。"""
    client = FakeStreamClient()
    hub = MarketStreamHub(client_factory=lambda: client, flush_interval=0.02)
    hub.start()
    try:
        await hub.add_tickers(["BTC-USDT", "ETH-USDT"])
        # 重复订阅引用计数 +1，交易所侧只订一次。
        await hub.add_tickers(["BTC-USDT"])
        await hub.remove_tickers(["BTC-USDT"])
        assert "market.BTC-USDT.detail" in client.subscriptions
        assert "market.ETH-USDT.detail" in client.subscriptions
        # 还有 1 个引用，不应退订。
        assert "market.BTC-USDT.detail" not in client.unsubscriptions

        client.incoming.put_nowait(ticker_message("BTC-USDT", "101"))
        queue = hub.subscribe()
        event = await wait_for_event(queue, "ticker")
        assert event["data"]["last_price"] == "101"

        # 引用归零后退订交易所主题。
        await hub.remove_tickers(["BTC-USDT"])
        await wait_until(lambda: "market.BTC-USDT.detail" in client.unsubscriptions)
        # 状态表保留最后快照，供 REST 兜底读取。
        assert "BTC-USDT" in hub.snapshot_tickers(["BTC-USDT"])
        assert hub.snapshot_tickers(["ETH-USDT"]) == {}
    finally:
        await hub.stop()


async def test_hub_refresh_tickers_seeds_snapshot_and_freshness() -> None:
    """验证后台首次订阅立即获得 REST 快照与新鲜度。"""
    hub = MarketStreamHub(client_factory=FakeStreamClient)
    hub.freshness = MarketFreshnessGuard()

    async def fallback(symbol: str) -> Ticker:
        return Ticker(
            symbol=symbol,
            last_price=Decimal("100"),
            change_percent_24h=Decimal("1"),
            volume_24h=Decimal("10"),
            timestamp_ms=utc_now_ms(),
        )

    hub.ticker_fallback = fallback

    await hub.refresh_tickers(["BTC-USDT"])

    assert hub.tickers["BTC-USDT"]["last_price"] == "100"
    assert hub.freshness.is_stale("BTC-USDT") is False


async def test_hub_refresh_tickers_continues_after_one_failure() -> None:
    """验证单个品种刷新失败不阻断其他后台订阅。"""
    hub = MarketStreamHub(client_factory=FakeStreamClient)

    async def fallback(symbol: str) -> Ticker:
        if symbol == "BAD-USDT":
            raise RuntimeError("行情不可用")
        return Ticker(
            symbol=symbol,
            last_price=Decimal("200"),
            change_percent_24h=Decimal("0"),
            volume_24h=Decimal("1"),
            timestamp_ms=utc_now_ms(),
        )

    hub.ticker_fallback = fallback

    await hub.refresh_tickers(["BAD-USDT", "ETH-USDT"])

    assert "BAD-USDT" not in hub.tickers
    assert hub.tickers["ETH-USDT"]["last_price"] == "200"


async def test_worker_maintains_background_interest_once() -> None:
    """验证后台行情合并 Agent 与运行策略兴趣且不重复订阅。"""
    runtime = object.__new__(TradingWorkerRuntime)
    added: list[list[str]] = []
    refreshed: list[list[str]] = []

    async def get_config() -> Any:
        return SimpleNamespace(symbols=["btc-usdt"])

    async def list_running() -> list[Any]:
        return [SimpleNamespace(symbol="ETH-USDT")]

    async def add_tickers(symbols: list[str]) -> None:
        added.append(symbols)

    async def refresh_tickers(symbols: list[str]) -> None:
        refreshed.append(symbols)

    runtime.agent_config_repository = SimpleNamespace(get=get_config)  # type: ignore[attr-defined]
    runtime.accounts = {
        "demo": SimpleNamespace(strategy_repository=SimpleNamespace(list_running=list_running))
    }
    runtime.market_hub = SimpleNamespace(  # type: ignore[attr-defined]
        add_tickers=add_tickers, refresh_tickers=refresh_tickers
    )
    runtime._background_tickers = set()  # type: ignore[attr-defined]
    runtime._market_interest_lock = asyncio.Lock()  # type: ignore[attr-defined]

    await runtime.ensure_background_market(["SOL-USDT"])
    await runtime.ensure_background_market(["SOL-USDT"])

    assert added == [["BTC-USDT", "ETH-USDT", "SOL-USDT"]]
    assert refreshed == added


async def test_hub_trade_buffer() -> None:
    """验证逐笔成交环形窗口上限。"""
    client = FakeStreamClient()
    hub = MarketStreamHub(client_factory=lambda: client, flush_interval=0.02)
    hub.start()
    try:
        await hub.add_trades("BTC-USDT")
        for index in range(TRADE_BUFFER_LIMIT + 10):
            client.incoming.put_nowait(trade_message("BTC-USDT", index))
        await wait_until(lambda: len(hub.trades["BTC-USDT"]) == TRADE_BUFFER_LIMIT)
        # 最早 10 条被挤出窗口。
        assert hub.trades["BTC-USDT"][0]["trade_id"] == "10"
    finally:
        await hub.stop()


async def test_hub_depth_and_kline_state() -> None:
    """验证盘口快照整表替换与形成中 K 线按 (symbol, period) 存储。"""
    client = FakeStreamClient()
    hub = MarketStreamHub(client_factory=lambda: client, flush_interval=0.02)
    hub.start()
    try:
        await hub.add_depth("BTC-USDT")
        await hub.add_kline("BTC-USDT", "1h")
        client.incoming.put_nowait(
            HtxWsMessage(
                kind="depth",
                depth=MarketDepth(
                    symbol="BTC-USDT",
                    bids=(DepthLevel(price=Decimal("100"), volume=Decimal("5")),),
                    asks=(DepthLevel(price=Decimal("101"), volume=Decimal("7")),),
                    ts_ms=1700000000000,
                    version=42,
                ),
            )
        )
        client.incoming.put_nowait(
            HtxWsMessage(
                kind="kline",
                channel="market.BTC-USDT.kline.60min",
                kline=Kline(
                    open_time_ms=1700000000000,
                    open=Decimal("100"),
                    high=Decimal("102"),
                    low=Decimal("99"),
                    close=Decimal("101"),
                    volume=Decimal("12"),
                    closed=False,
                ),
            )
        )
        await wait_until(lambda: "BTC-USDT" in hub.depths and ("BTC-USDT", "60min") in hub.klines)
        assert hub.depths["BTC-USDT"]["version"] == 42
        assert hub.klines[("BTC-USDT", "60min")]["close"] == "101"
        assert hub.klines[("BTC-USDT", "60min")]["timeframe"] == "60min"
    finally:
        await hub.stop()


async def test_hub_clear_snapshots_keeps_subscriptions() -> None:
    """验证清理只删退订后的残留快照，不动仍在订阅的品种。"""
    client = FakeStreamClient()
    hub = MarketStreamHub(client_factory=lambda: client, flush_interval=0.02)
    hub.start()
    try:
        await hub.add_tickers(["BTC-USDT"])
        await hub.add_depth("BTC-USDT")
        await hub.add_trades("BTC-USDT")
        await hub.add_kline("BTC-USDT", "1h")
        client.incoming.put_nowait(ticker_message("BTC-USDT", "101"))
        client.incoming.put_nowait(ticker_message("ETH-USDT", "201"))
        client.incoming.put_nowait(trade_message("ETH-USDT", 1))
        await wait_until(
            lambda: (
                hub.tickers.get("BTC-USDT", {}).get("last_price") == "101"
                and "ETH-USDT" in hub.trades
            )
        )

        assert hub.clear_snapshots() >= 2
        # BTC-USDT 仍在订阅，快照保留；ETH-USDT 无引用，属于残留。
        assert "BTC-USDT" in hub.tickers
        assert "ETH-USDT" not in hub.tickers
        assert "ETH-USDT" not in hub.trades

        # 深清理连订阅品种一起清空（界面会重新拉取）。
        hub.clear_snapshots(deep=True)
        assert hub.tickers == {}
        assert hub.depths == {}
        assert hub.trades == {}
        assert hub.klines == {}
    finally:
        await hub.stop()


async def test_trades_drive_live_bar_subsecond() -> None:
    """验证逐笔成交实时合成当前 K 线：更新最后一根的高低收量。"""
    client = FakeStreamClient()
    hub = MarketStreamHub(client_factory=lambda: client, flush_interval=0.02)
    hub.start()
    try:
        await hub.add_kline("BTC-USDT", "1h")
        from decimal import Decimal

        # 权威 K 线（HTX kline 题材，60min 周期，开盘于整点）。
        client.incoming.put_nowait(
            HtxWsMessage(
                kind="kline",
                channel="market.BTC-USDT.kline.60min",
                kline=Kline(
                    open_time_ms=1700000000000,
                    open=Decimal("100"),
                    high=Decimal("102"),
                    low=Decimal("99"),
                    close=Decimal("101"),
                    volume=Decimal("12"),
                    closed=False,
                ),
            )
        )
        # 同一根 K 线内的三笔成交：价格 101.5 / 98.5 / 101.2，量累加。
        for price, volume, offset in (
            ("101.5", "1", 1000),
            ("98.5", "2", 2000),
            ("101.2", "3", 3000),
        ):
            client.incoming.put_nowait(
                HtxWsMessage(
                    kind="trade_detail",
                    trades=(
                        MarketTrade(
                            symbol="BTC-USDT",
                            price=Decimal(price),
                            volume=Decimal(volume),
                            contracts=Decimal("10"),
                            direction="buy",
                            trade_id=f"t-{offset}",
                            ts_ms=1700000000000 + offset,
                        ),
                    ),
                )
            )
        await wait_until(lambda: hub.klines.get(("BTC-USDT", "60min"), {}).get("close") == "101.2")
        bar = hub.klines[("BTC-USDT", "60min")]
        assert bar["high"] == "102"  # 权威高点不被逐笔拉低
        assert bar["low"] == "98.5"  # 逐笔更新低点
        assert bar["volume"] == "18"  # 12 + 1 + 2 + 3
        assert bar["open"] == "100"
        assert bar["open_time_ms"] == 1700000000000

        # 冲洗后下游收到 kline 增量事件。
        queue = hub.subscribe()
        event = await wait_for_event(queue, "kline")
        assert event["data"]["close"] == "101.2"
    finally:
        await hub.stop()


async def test_trade_opens_new_bar_on_period_boundary() -> None:
    """验证成交跨过周期边界时开新 K 线。"""
    client = FakeStreamClient()
    hub = MarketStreamHub(client_factory=lambda: client, flush_interval=0.02)
    hub.start()
    try:
        await hub.add_kline("BTC-USDT", "1min")
        from decimal import Decimal

        client.incoming.put_nowait(
            HtxWsMessage(
                kind="kline",
                channel="market.BTC-USDT.kline.1min",
                kline=Kline(
                    open_time_ms=1700000040000,  # 00:00:40 那根 1 分钟 K 线
                    open=Decimal("100"),
                    high=Decimal("100"),
                    low=Decimal("100"),
                    close=Decimal("100"),
                    volume=Decimal("1"),
                    closed=False,
                ),
            )
        )
        # 20 秒后（下一分钟）的成交：开新 K 线。
        client.incoming.put_nowait(
            HtxWsMessage(
                kind="trade_detail",
                trades=(
                    MarketTrade(
                        symbol="BTC-USDT",
                        price=Decimal("101"),
                        volume=Decimal("0.5"),
                        contracts=Decimal("5"),
                        direction="sell",
                        trade_id="t-next",
                        ts_ms=1700000100000,
                    ),
                ),
            )
        )
        await wait_until(
            lambda: hub.klines.get(("BTC-USDT", "1min"), {}).get("open_time_ms") == 1700000100000
        )
        bar = hub.klines[("BTC-USDT", "1min")]
        assert bar["open"] == "101"
        assert bar["close"] == "101"
        assert bar["volume"] == "0.5"
    finally:
        await hub.stop()


async def test_interest_router_apply_and_rollback() -> None:
    """验证兴趣路由登记/回滚与非法消息报错。"""
    client = FakeStreamClient()
    hub = MarketStreamHub(client_factory=lambda: client)
    hub.start()
    try:
        router = MarketInterestRouter(hub)

        assert (
            await router.apply(
                {"op": "sub", "channel": "tickers", "symbols": ["btc-usdt", "ETH-USDT"]}
            )
            is None
        )
        assert (
            await router.apply(
                {"op": "sub", "channel": "kline", "symbol": "BTC-USDT", "period": "1h"}
            )
            is None
        )
        assert await router.apply({"op": "sub", "channel": "depth", "symbol": "BTC-USDT"}) is None
        assert await router.apply({"op": "sub", "channel": "trades", "symbol": "BTC-USDT"}) is None
        assert len(router.interests) == 5

        failure = await router.apply({"op": "sub", "channel": "unknown", "symbol": "BTC-USDT"})
        assert failure is not None and "不支持的订阅" in failure

        await router.rollback()
        assert router.interests == []
        # 退订通过后台任务执行，给事件循环一点时间。
        await asyncio.sleep(0.05)
        assert client.unsubscriptions == [
            "market.BTC-USDT.detail",
            "market.ETH-USDT.detail",
            "market.BTC-USDT.kline.60min",
            "market.BTC-USDT.depth.step6",
            "market.BTC-USDT.trade.detail",
        ]
    finally:
        await hub.stop()


async def test_interest_router_reports_hub_errors() -> None:
    """验证 hub 抛错时路由返回失败原因而不是异常。"""
    client = FakeStreamClient()
    hub = MarketStreamHub(client_factory=lambda: client)
    router = MarketInterestRouter(hub)

    async def broken_add(symbol: str, period: str) -> None:
        raise ValueError("bad period")

    original = hub.add_kline
    hub.add_kline = broken_add  # type: ignore[method-assign]
    failure = await router.apply(
        {"op": "sub", "channel": "kline", "symbol": "BTC-USDT", "period": "bad"}
    )
    assert failure == "bad period"
    hub.add_kline = original  # type: ignore[method-assign]


def test_worker_ws_market_without_hub() -> None:
    """验证无行情中继（无行情总线）时 /ws/market 返回断开状态并关闭。"""
    from fastapi.testclient import TestClient

    from astra_trade.backend.app import create_app

    class _MinimalManager:
        def set_listener(self, listener: object) -> None:
            self.listener = listener

        async def stop_all(self) -> None:
            return None

    app = create_app(_MinimalManager(), "test-token", start_processes=False)  # type: ignore[arg-type]
    client = TestClient(app)
    with client.websocket_connect("/ws/market?token=test-token") as ws:
        event = ws.receive_json()
        assert event["channel"] == "state"
        assert event["connected"] is False
