"""进程内异步事件总线，按 channel 分组并隔离队列容量。"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Mapping
from typing import Any


class EventHub:
    """按 channel 分组的进程内发布/订阅中心。

    队列满时丢弃最旧事件，保证慢订阅者不会阻塞发布方；不同 channel 使用
    各自的订阅者集合与独立队列容量（如状态与高频行情隔离）。
    """

    def __init__(
        self,
        queue_size: int = 100,
        channel_sizes: Mapping[str, int] | None = None,
    ) -> None:
        """创建事件中心。

        Args:
            queue_size: 默认订阅队列容量。
            channel_sizes: 按 channel 覆盖队列容量（可选）。
        """
        self._queue_size = queue_size
        self._channel_sizes: dict[str, int] = dict(channel_sizes or {})
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}

    def subscribe(
        self,
        channel: str = "default",
        *,
        queue_size: int | None = None,
    ) -> asyncio.Queue[dict[str, Any]]:
        """创建并注册某 channel 的订阅队列。

        Args:
            channel: 事件通道名，默认 ``default``。
            queue_size: 覆盖该订阅队列容量；缺省取 channel 配置或默认容量。

        Returns:
            新注册的事件队列。
        """
        size = queue_size or self._channel_sizes.get(channel, self._queue_size)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=size)
        self._subscribers.setdefault(channel, set()).add(queue)
        return queue

    def unsubscribe(
        self,
        queue: asyncio.Queue[dict[str, Any]],
        channel: str | None = None,
    ) -> None:
        """移除订阅队列。

        Args:
            queue: 要注销的事件队列。
            channel: 指定 channel；缺省时在所有 channel 中查找。
        """
        channels = [channel] if channel is not None else list(self._subscribers)
        for name in channels:
            subscribers = self._subscribers.get(name)
            if subscribers is not None:
                subscribers.discard(queue)
                if not subscribers:
                    self._subscribers.pop(name, None)

    async def publish(
        self,
        event: dict[str, Any],
        *,
        channel: str = "default",
    ) -> None:
        """向指定 channel 的所有订阅者广播事件。

        Args:
            event: 待广播的事件字典。
            channel: 目标通道名，默认 ``default``。
        """
        for queue in list(self._subscribers.get(channel, set())):
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(event)

    def subscriber_count(self, channel: str = "default") -> int:
        """返回指定 channel 当前订阅者数量。"""
        return len(self._subscribers.get(channel, set()))


__all__ = ["EventHub"]
