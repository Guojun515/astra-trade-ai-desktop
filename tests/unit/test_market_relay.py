"""进程内行情中继测试：订阅转发、兴趣路由与断开清理（不需要网络）。"""

from __future__ import annotations

import asyncio
from typing import Any

from astra_trade.backend.infra.events import InProcessMarketRelay


class _FakeHub:
    """只提供订阅队列与 stale 状态的假行情总线。"""

    def __init__(self) -> None:
        self.stale = False
        self.subscribed: list[asyncio.Queue[dict[str, Any]]] = []
        self.unsubscribed: list[asyncio.Queue[dict[str, Any]]] = []

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        """记录并返回一个新订阅队列。"""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.subscribed.append(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """记录被移除的订阅队列。"""
        self.unsubscribed.append(queue)


class _FakeRouter:
    """记录订阅消息与回滚次数的假兴趣路由器。"""

    def __init__(self, hub: Any) -> None:
        self.hub = hub
        self.applied: list[Any] = []
        self.rollbacks = 0

    async def apply(self, message: Any) -> str | None:
        """记录订阅消息并返回成功。"""
        self.applied.append(message)
        return None

    async def rollback(self) -> None:
        """记录一次回滚。"""
        self.rollbacks += 1


def test_in_process_relay_forwards_subscription_interfaces() -> None:
    """订阅队列与连接状态直接委托给行情总线。"""
    hub = _FakeHub()
    relay = InProcessMarketRelay(hub, router_factory=_FakeRouter)  # type: ignore[arg-type]
    assert relay.connected is True
    queue = relay.subscribe()
    assert hub.subscribed == [queue]
    relay.unsubscribe(queue)
    assert hub.unsubscribed == [queue]
    relay.start()
    hub.stale = True
    assert relay.connected is False


async def test_in_process_relay_routes_interest_and_rolls_back() -> None:
    """按客户端路由订阅消息，断开与停止时回滚全部兴趣。"""
    hub = _FakeHub()
    routers: list[_FakeRouter] = []

    def _factory(inner_hub: Any) -> _FakeRouter:
        router = _FakeRouter(inner_hub)
        routers.append(router)
        return router

    relay = InProcessMarketRelay(hub, router_factory=_factory)  # type: ignore[arg-type]
    message = {"op": "sub", "channel": "tickers", "symbol": "BTC-USDT"}
    assert await relay.apply_interest("c1", message) is None
    assert len(routers) == 1
    assert routers[0].applied == [message]
    assert await relay.apply_interest("c2", "not-a-dict") == "消息不是 JSON 对象"  # type: ignore[arg-type]

    await relay.drop_client("c1")
    assert routers[0].rollbacks == 1
    await relay.drop_client("missing")

    assert (
        await relay.apply_interest("c3", {"op": "sub", "channel": "depth", "symbol": "ETH-USDT"})
        is None
    )
    assert len(routers) == 2
    await relay.stop()
    assert routers[1].rollbacks == 1
