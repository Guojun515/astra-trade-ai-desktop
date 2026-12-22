"""HTX 请求限频测试。"""

from __future__ import annotations

import pytest

from astra_trade.backend.modules.exchange.adapters.htx.common.config import HtxConfig
from astra_trade.backend.modules.exchange.adapters.htx.common.rate_limit import (
    AsyncRateLimiter,
    DisabledRateLimiter,
    HtxRateLimiter,
)


class FakeClock:
    """可手动推进的单调时钟。"""

    def __init__(self) -> None:
        """初始化起始时间为零并清空休眠记录。"""
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        """返回当前单调时间。

        Returns:
            当前累计的秒数。
        """
        return self.now

    async def sleep(self, seconds: float) -> None:
        """记录并推进指定秒数，模拟异步休眠。

        Args:
            seconds: 需要休眠的秒数。
        """
        self.sleeps.append(seconds)
        self.now += seconds


async def test_sliding_window_waits_after_limit() -> None:
    """验证超过窗口内配额后，下一次获取会等待完整窗口时长。"""
    clock = FakeClock()
    limiter = AsyncRateLimiter(2, 10.0, clock=clock, sleep=clock.sleep)

    await limiter.acquire()
    await limiter.acquire()
    await limiter.acquire()

    assert clock.sleeps == [10.0]
    assert clock.now == 10.0


async def test_window_allows_calls_after_period() -> None:
    """验证窗口时间过去后配额恢复，不再产生额外休眠。"""
    clock = FakeClock()
    limiter = AsyncRateLimiter(1, 5.0, clock=clock, sleep=clock.sleep)

    await limiter.acquire()
    clock.now = 5.0
    await limiter.acquire()

    assert clock.sleeps == []


async def test_disabled_limiter_never_sleeps() -> None:
    """验证禁用状态的限频器允许连续调用且从不休眠。"""
    clock = FakeClock()
    limiter = DisabledRateLimiter()
    for _ in range(10):
        await limiter.acquire()
    assert clock.sleeps == []


def test_invalid_limits_rejected() -> None:
    """验证调用次数上限或时间窗口非正数时构造限频器会报错。"""
    with pytest.raises(ValueError):
        AsyncRateLimiter(0, 3.0)
    with pytest.raises(ValueError):
        AsyncRateLimiter(1, 0)


async def test_group_selects_by_kind() -> None:
    """验证限频分组在禁用时对各请求类型都返回禁用实现。"""
    config = HtxConfig(rate_limit_enabled=False)
    group = HtxRateLimiter(config)
    assert isinstance(group.for_kind("read"), DisabledRateLimiter)
    assert isinstance(group.for_kind("trade"), DisabledRateLimiter)
    assert isinstance(group.for_kind("public"), DisabledRateLimiter)
    await group.acquire("read")
