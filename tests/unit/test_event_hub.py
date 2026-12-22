"""Supervisor 事件广播测试。"""

from __future__ import annotations

from astra_trade.backend.infra.events.bus import EventHub


async def test_publish_and_unsubscribe() -> None:
    """验证订阅者能收到广播事件，且退订后不再收到后续事件。"""
    hub = EventHub(queue_size=2)
    queue = hub.subscribe()

    await hub.publish({"type": "process"})
    assert await queue.get() == {"type": "process"}

    hub.unsubscribe(queue)
    await hub.publish({"type": "ignored"})
    assert queue.empty()


async def test_slow_subscriber_drops_oldest_event() -> None:
    """验证队列满时慢速订阅者会丢弃最旧事件，只保留最新事件。"""
    hub = EventHub(queue_size=1)
    queue = hub.subscribe()

    await hub.publish({"seq": 1})
    await hub.publish({"seq": 2})

    assert await queue.get() == {"seq": 2}
