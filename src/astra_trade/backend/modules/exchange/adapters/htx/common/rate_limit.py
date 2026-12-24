"""HTX 请求限频控制。

HTX 私有接口按 UID 限制：每 3 秒最多 144 次，交易与读取各 72 次/3 秒；
公共接口按 IP 限制 240 次/3 秒。这里使用本地滑动窗口，在发送请求前等待，
避免因突发流量触发交易所限频。
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Literal

from astra_trade.backend.modules.exchange.adapters.htx.common.config import HtxConfig

RateLimitKind = Literal["read", "trade", "public"]

Clock = Callable[[], float]
Sleeper = Callable[[float], Awaitable[None]]


class AsyncRateLimiter:
    """异步滑动窗口限频器。"""

    def __init__(
        self,
        max_calls: int,
        period_seconds: float,
        *,
        clock: Clock = time.monotonic,
        sleep: Sleeper = asyncio.sleep,
    ) -> None:
        """初始化滑动窗口限频器。

        Args:
            max_calls: 一个周期内允许的调用次数。
            period_seconds: 周期长度（秒）。
            clock: 单调时钟，测试时可注入。
            sleep: 异步等待函数，测试时可注入。

        Raises:
            ValueError: 调用次数或周期不是正数。
        """
        if max_calls <= 0:
            raise ValueError("max_calls 必须大于 0")
        if period_seconds <= 0:
            raise ValueError("period_seconds 必须大于 0")
        self.max_calls = max_calls
        self.period_seconds = period_seconds
        self._clock = clock
        self._sleep = sleep
        self._calls: deque[float] = deque()

    def _trim(self, now: float) -> None:
        """移除已经滑出当前窗口的调用记录。

        Args:
            now: 当前单调时钟时间。
        """
        cutoff = now - self.period_seconds
        while self._calls and self._calls[0] <= cutoff:
            self._calls.popleft()

    async def acquire(self) -> None:
        """获取一个调用配额；必要时等待到窗口释放。"""
        while True:
            now = self._clock()
            self._trim(now)
            if len(self._calls) < self.max_calls:
                self._calls.append(now)
                return
            wait_seconds = self.period_seconds - (now - self._calls[0])
            # 防止浮点误差导致忙等。
            await self._sleep(max(wait_seconds, 0.001))


class DisabledRateLimiter:
    """关闭限频时使用的空实现。"""

    async def acquire(self) -> None:
        """立即返回。"""


class HtxRateLimiter:
    """按接口类别分组的 HTX 限频器。"""

    def __init__(self, config: HtxConfig, *, enabled: bool | None = None) -> None:
        """根据配置创建读、交易与公共接口限频器。

        Args:
            config: HTX 连接配置。
            enabled: 是否启用限频；None 时使用配置中的开关。
        """
        is_enabled = config.rate_limit_enabled if enabled is None else enabled
        period = config.rate_limit_period_seconds
        self.read: AsyncRateLimiter | DisabledRateLimiter = (
            AsyncRateLimiter(config.read_rate_limit, period)
            if is_enabled
            else DisabledRateLimiter()
        )
        self.trade: AsyncRateLimiter | DisabledRateLimiter = (
            AsyncRateLimiter(config.trade_rate_limit, period)
            if is_enabled
            else DisabledRateLimiter()
        )
        self.public: AsyncRateLimiter | DisabledRateLimiter = (
            AsyncRateLimiter(config.public_rate_limit, period)
            if is_enabled
            else DisabledRateLimiter()
        )

    def for_kind(self, kind: RateLimitKind) -> AsyncRateLimiter | DisabledRateLimiter:
        """返回指定类别的限频器。

        Args:
            kind: 接口类别：``read``、``trade`` 或 ``public``。

        Returns:
            对应类别的限频器实例。
        """
        if kind == "read":
            return self.read
        if kind == "trade":
            return self.trade
        return self.public

    async def acquire(self, kind: RateLimitKind) -> None:
        """按类别获取配额。"""
        await self.for_kind(kind).acquire()
