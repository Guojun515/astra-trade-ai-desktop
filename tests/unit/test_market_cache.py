"""行情 TTL 缓存测试：命中、过期、并发去重与失败不缓存。"""

from __future__ import annotations

import asyncio

import pytest

from astra_trade.backend.modules.market.common.cache import TTLCache


class FakeClock:
    """可手动推进的假时钟。"""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        """推进时间。"""
        self.now += seconds


async def test_cache_hit_within_ttl() -> None:
    """验证未过期时直接命中缓存，加载器只调用一次。"""
    cache = TTLCache(clock=FakeClock())
    calls = 0

    async def loader() -> str:
        nonlocal calls
        calls += 1
        return "value"

    assert await cache.get_or_load("k", loader, 5.0) == "value"
    assert await cache.get_or_load("k", loader, 5.0) == "value"
    assert calls == 1


async def test_cache_reloads_after_ttl() -> None:
    """验证过期后重新加载。"""
    clock = FakeClock()
    cache = TTLCache(clock=clock)
    calls = 0

    async def loader() -> int:
        nonlocal calls
        calls += 1
        return calls

    assert await cache.get_or_load("k", loader, 5.0) == 1
    clock.advance(4.9)
    assert await cache.get_or_load("k", loader, 5.0) == 1
    clock.advance(0.2)
    assert await cache.get_or_load("k", loader, 5.0) == 2


async def test_concurrent_loads_are_deduplicated() -> None:
    """验证同一 key 的并发请求只触发一次真实加载。"""
    cache = TTLCache(clock=FakeClock())
    calls = 0
    started = asyncio.Event()
    release = asyncio.Event()

    async def loader() -> str:
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return "value"

    tasks = [asyncio.create_task(cache.get_or_load("k", loader, 5.0)) for _ in range(5)]
    await started.wait()
    release.set()
    results = await asyncio.gather(*tasks)

    assert results == ["value"] * 5
    assert calls == 1


async def test_failed_load_is_not_cached() -> None:
    """验证加载失败不会写入缓存，后续请求会重试。"""
    cache = TTLCache(clock=FakeClock())
    calls = 0

    async def loader() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")
        return "value"

    with pytest.raises(RuntimeError):
        await cache.get_or_load("k", loader, 5.0)
    assert await cache.get_or_load("k", loader, 5.0) == "value"
    assert calls == 2


async def test_invalidate_and_clear() -> None:
    """验证主动失效与清空会强制重新加载。"""
    cache = TTLCache(clock=FakeClock())
    calls = 0

    async def loader() -> int:
        nonlocal calls
        calls += 1
        return calls

    assert await cache.get_or_load("a", loader, 5.0) == 1
    assert await cache.get_or_load("b", loader, 5.0) == 2
    cache.invalidate("a")
    assert await cache.get_or_load("a", loader, 5.0) == 3
    cache.clear()
    assert await cache.get_or_load("b", loader, 5.0) == 4


async def test_purge_expired_removes_only_expired() -> None:
    """验证批量清理只删除过期条目，未过期项继续命中。"""
    clock = FakeClock()
    cache = TTLCache(clock=clock)
    calls = 0

    async def loader() -> int:
        nonlocal calls
        calls += 1
        return calls

    assert await cache.get_or_load("old", loader, 5.0) == 1
    clock.advance(5.0)
    assert await cache.get_or_load("fresh", loader, 5.0) == 2

    assert cache.purge_expired() == 1
    # 未过期项仍然命中，不重新加载。
    assert await cache.get_or_load("fresh", loader, 5.0) == 2
    assert calls == 2

    clock.advance(10.0)
    assert cache.purge_expired() == 1
    # 再清一次没有可删的条目。
    assert cache.purge_expired() == 0


async def test_cancel_one_waiter_keeps_shared_load() -> None:
    """验证单个等待者被取消时不影响其他等待者复用同一次加载。"""
    cache = TTLCache(clock=FakeClock())
    calls = 0
    release = asyncio.Event()

    async def loader() -> str:
        nonlocal calls
        calls += 1
        await release.wait()
        return "value"

    first = asyncio.create_task(cache.get_or_load("k", loader, 5.0))
    await asyncio.sleep(0)
    second = asyncio.create_task(cache.get_or_load("k", loader, 5.0))
    await asyncio.sleep(0)
    first.cancel()
    release.set()

    with pytest.raises(asyncio.CancelledError):
        await first
    assert await second == "value"
    assert calls == 1
