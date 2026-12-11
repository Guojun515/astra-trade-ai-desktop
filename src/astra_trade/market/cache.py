"""行情内存缓存：按 key 缓存异步结果，带过期时间与并发去重。

UI 的行情刷新属于高频重复读取：同一个交易对在几秒内会被列表、图表、
定时刷新反复拉取，而每次都要跨网络请求交易所。这里提供按 key 的 TTL 缓存，
并保证同一 key 的并发请求只触发一次真实加载，避免请求被放大。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar, cast

T = TypeVar("T")


@dataclass(slots=True)
class _Entry(Generic[T]):
    """缓存条目：值与过期时刻（单调时钟秒）。"""

    value: T
    expires_at: float


class TTLCache:
    """异步结果缓存：未过期直接命中，同 key 并发只加载一次。"""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        """创建缓存。

        Args:
            clock: 时间源；默认单调时钟，测试可注入假时钟。
        """
        self._clock = clock
        self._entries: dict[str, _Entry[Any]] = {}
        self._inflight: dict[str, asyncio.Future[Any]] = {}
        self._lock = asyncio.Lock()

    async def get_or_load(
        self,
        key: str,
        loader: Callable[[], Awaitable[T]],
        ttl_seconds: float,
    ) -> T:
        """命中未过期缓存直接返回，否则加载并写入缓存。

        Args:
            key: 缓存键。
            loader: 实际加载的协程工厂。
            ttl_seconds: 缓存有效期（秒）。

        Returns:
            缓存命中或新加载的值。

        Raises:
            Exception: 加载失败时原样抛出，且不写入缓存。
        """
        entry = self._entries.get(key)
        if entry is not None and entry.expires_at > self._clock():
            return cast("T", entry.value)
        async with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry.expires_at > self._clock():
                return cast("T", entry.value)
            future = self._inflight.get(key)
            if future is None:
                future = asyncio.ensure_future(self._load(key, loader, ttl_seconds))
                self._inflight[key] = future
        # shield：调用方被取消时不影响仍在进行的加载，其他等待者可继续复用。
        return await asyncio.shield(future)

    async def _load(
        self,
        key: str,
        loader: Callable[[], Awaitable[T]],
        ttl_seconds: float,
    ) -> T:
        """执行加载并写入缓存；失败时不缓存。"""
        try:
            value = await loader()
        finally:
            self._inflight.pop(key, None)
        self._entries[key] = _Entry(value, self._clock() + ttl_seconds)
        return value

    def invalidate(self, key: str) -> None:
        """主动失效单个键。"""
        self._entries.pop(key, None)

    def purge_expired(self) -> int:
        """删除全部已过期条目，返回删除数量。

        缓存只在命中与写入时覆写单个键，过期项本身不会自动消失；
        长期运行时由「清理内存」主动回收。
        """
        now = self._clock()
        expired = [key for key, entry in self._entries.items() if entry.expires_at <= now]
        for key in expired:
            self._entries.pop(key, None)
        return len(expired)

    def clear(self) -> None:
        """清空全部缓存。"""
        self._entries.clear()


__all__ = ["TTLCache"]
