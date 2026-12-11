"""Supervisor 事件广播中心。

WebSocket 客户端通过队列订阅状态变化；
队列满时丢弃最旧事件，保证慢客户端不会阻塞进程管理。
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any


class EventHub:
    """简单的进程内发布/订阅中心。"""

    def __init__(self, queue_size: int = 100) -> None:
        """创建事件中心并指定订阅队列容量。

        Args:
            queue_size: 每个订阅队列的最大长度，默认 100。
        """
        self._queue_size = queue_size
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        """创建一个订阅队列。

        Returns:
            新注册的事件队列。
        """
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._queue_size)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """移除订阅队列。

        Args:
            queue: 要注销的事件队列。
        """
        self._subscribers.discard(queue)

    async def publish(self, event: dict[str, Any]) -> None:
        """向所有订阅者广播事件。

        队列满时丢弃最旧的一条事件，再放入新事件。

        Args:
            event: 待广播的事件字典。
        """
        # 遍历副本，避免订阅者在回调中修改集合。
        for queue in list(self._subscribers):
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(event)
