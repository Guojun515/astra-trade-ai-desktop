"""舆情数据源抖动调度器与指数退避控制器。"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass

import structlog

from astra_trade.backend.modules.intel.adapters import FetchResult, SentimentProvider
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

_MAX_BACKOFF_SECONDS = 1800.0  # 30 分钟退避上限


@dataclass(slots=True)
class SourceRuntimeState:
    """单个数据源的运行时健康与退避状态。"""

    source_id: str
    interval_seconds: float
    consecutive_failures: int = 0
    last_success_ms: int = 0
    last_error: str = ""

    @property
    def freshness(self) -> str:
        """根据最近成功拉取时间计算新鲜度标签（``fresh`` / ``stale``）。"""
        if self.last_success_ms <= 0 or self.consecutive_failures >= 3:
            return "stale"
        age_ms = utc_now_ms() - self.last_success_ms
        # 超过 3 倍采样周期仍未成功更新则标为 stale。
        if age_ms > max(self.interval_seconds, 60.0) * 3000:
            return "stale"
        return "fresh"

    def next_delay_seconds(self) -> float:
        """计算下一次拉取的等待秒数（含随机抖动或指数退避）。"""
        if self.consecutive_failures > 0:
            backoff = min(
                _MAX_BACKOFF_SECONDS,
                max(5.0, self.interval_seconds) * (2 ** (self.consecutive_failures - 1)),
            )
            return float(backoff)
        jitter = random.uniform(0.0, min(10.0, self.interval_seconds * 0.1))
        return float(self.interval_seconds + jitter)


class IntelScheduler:
    """管理所有启用的定时舆情源采集循环。"""

    def __init__(
        self,
        on_result: Callable[[str, FetchResult], Awaitable[None]],
        on_error: Callable[[str, str], Awaitable[None]] | None = None,
    ) -> None:
        """初始化调度器。"""
        self._on_result = on_result
        self._on_error = on_error
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._states: dict[str, SourceRuntimeState] = {}

    def register_and_start(
        self,
        source_id: str,
        provider: SentimentProvider,
        *,
        interval_seconds: float,
        stop_event: asyncio.Event,
    ) -> None:
        """为指定数据源注册并启动独立定时采集任务。"""
        if source_id in self._tasks:
            return
        state = SourceRuntimeState(
            source_id=source_id, interval_seconds=max(10.0, interval_seconds)
        )
        self._states[source_id] = state
        self._tasks[source_id] = asyncio.create_task(self._run_source(state, provider, stop_event))

    async def stop_all(self) -> None:
        """取消全部采集任务。"""
        for task in self._tasks.values():
            task.cancel()
        for task in self._tasks.values():
            with suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()

    def freshness_map(self) -> dict[str, str]:
        """返回各数据源当前新鲜度快照。"""
        return {sid: state.freshness for sid, state in self._states.items()}

    async def _run_source(
        self,
        state: SourceRuntimeState,
        provider: SentimentProvider,
        stop_event: asyncio.Event,
    ) -> None:
        cursor: str | None = None
        while not stop_event.is_set():
            try:
                result = await provider.fetch(cursor=cursor)
                if result.next_cursor is not None:
                    cursor = result.next_cursor
                state.consecutive_failures = 0
                state.last_success_ms = utc_now_ms()
                state.last_error = ""
                await self._on_result(state.source_id, result)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                state.consecutive_failures += 1
                state.last_error = str(exc)
                logger.warning(
                    "intel.source_fetch_failed",
                    source=state.source_id,
                    failures=state.consecutive_failures,
                    error=str(exc),
                )
                if self._on_error is not None:
                    with suppress(Exception):
                        await self._on_error(state.source_id, str(exc))

            delay = state.next_delay_seconds()
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=delay)


__all__ = ["IntelScheduler", "SourceRuntimeState"]
