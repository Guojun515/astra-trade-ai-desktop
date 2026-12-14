"""Supervisor 行情中继测试：兴趣聚合与上游消息构造（不需要网络）。"""

from __future__ import annotations

import json

from astra_trade.apps.supervisor.market_relay import MarketRelay, interest_keys


def test_interest_key_parsing() -> None:
    """验证订阅消息到兴趣键与上游消息的转换。"""
    parsed = interest_keys({"op": "sub", "channel": "tickers", "symbol": "btc-usdt"})
    assert len(parsed) == 1
    key, upstream = parsed[0]
    assert key == "tickers:BTC-USDT"
    assert json.loads(upstream) == {"op": "sub", "channel": "tickers", "symbols": ["BTC-USDT"]}

    parsed = interest_keys({"op": "sub", "channel": "kline", "symbol": "BTC-USDT", "period": "1h"})
    assert parsed[0][0] == "kline:BTC-USDT:1h"

    parsed = interest_keys({"op": "unsub", "channel": "depth", "symbol": "BTC-USDT"})
    assert parsed[0][0] == "depth:BTC-USDT"
    assert json.loads(parsed[0][1])["op"] == "unsub"

    # 缺少必要参数 / 未知频道。
    assert interest_keys({"op": "sub", "channel": "kline", "symbol": "BTC-USDT"}) == []
    assert interest_keys({"op": "sub", "channel": "unknown", "symbol": "X"}) == []


def test_interest_key_tickers_symbols_array() -> None:
    """验证 tickers 频道的 symbols 数组按代码拆分为多个兴趣键。"""
    parsed = interest_keys({"op": "sub", "channel": "tickers", "symbols": ["BTC-USDT", "ETH-USDT"]})
    assert [key for key, _ in parsed] == ["tickers:BTC-USDT", "tickers:ETH-USDT"]
    assert [json.loads(upstream) for _, upstream in parsed] == [
        {"op": "sub", "channel": "tickers", "symbols": ["BTC-USDT"]},
        {"op": "sub", "channel": "tickers", "symbols": ["ETH-USDT"]},
    ]

    # 桌面端退订同样支持数组。
    parsed = interest_keys({"op": "unsub", "channel": "tickers", "symbols": ["BTC-USDT"]})
    assert json.loads(parsed[0][1])["op"] == "unsub"


async def test_relay_aggregates_interests_and_drops_client() -> None:
    """验证多客户端兴趣并集与断开时的退订。"""
    relay = MarketRelay("ws://127.0.0.1:1/ws/market", "token")

    # 两个客户端都订阅 BTC 行情：上游只需一次订阅。
    await relay.apply_interest("c1", {"op": "sub", "channel": "tickers", "symbol": "BTC-USDT"})
    await relay.apply_interest("c2", {"op": "sub", "channel": "tickers", "symbols": ["BTC-USDT"]})
    assert set(relay._interests) == {"tickers:BTC-USDT"}

    # 数组订阅多个代码。
    await relay.apply_interest(
        "c1", {"op": "sub", "channel": "tickers", "symbols": ["ETH-USDT", "SOL-USDT"]}
    )
    assert set(relay._interests) == {"tickers:BTC-USDT", "tickers:ETH-USDT", "tickers:SOL-USDT"}

    # c1 断开后 c2 仍在，不应退订。
    await relay.drop_client("c1")
    assert set(relay._interests) == {"tickers:BTC-USDT"}

    # c2 断开后兴趣清空。
    await relay.drop_client("c2")
    assert relay._interests == {}


async def test_relay_broadcasts_events_to_subscribers() -> None:
    """验证上游事件通过订阅队列扇出。"""
    relay = MarketRelay("ws://127.0.0.1:1/ws/market", "token")
    queue = relay.subscribe()
    await relay._market_hub.publish({"channel": "ticker", "data": {"last_price": "1"}})
    event = queue.get_nowait()
    assert event["channel"] == "ticker"
    relay.unsubscribe(queue)


async def test_relay_state_event_on_stop() -> None:
    """验证停止后连接状态为断开。"""
    relay = MarketRelay("ws://127.0.0.1:1/ws/market", "token")
    # 从未启动过时 connected 为 False，不产生状态事件。
    assert relay.connected is False
    await relay.stop()
    assert relay.connected is False
