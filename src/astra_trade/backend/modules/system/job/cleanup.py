"""系统定期清理任务：内存回收 + 过期已收盘 K 线清理。"""

from __future__ import annotations

import asyncio
import gc
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import structlog

from astra_trade.backend.modules.system.common import (
    DEFAULT_CLEANUP_INTERVAL_SECONDS,
    DEFAULT_MARKET_HISTORY_KEEP_DAYS,
    KEEP_DAYS_MAX,
    KEEP_DAYS_MIN,
)
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class SystemCleanupResult:
    """一次系统定期清理的执行结果。"""

    cleaned_at_ms: int
    keep_days: int
    deleted_market_klines: int = 0
    archived_before_prune: bool = False
    archive_error: str = ""
    worker_cleanup: dict[str, Any] | None = None
    worker_cleanup_error: str = ""


class SystemCleanupJob:
    """定期清理内存残留与过期 K 线数据的后台任务。"""

    def __init__(
        self,
        *,
        interval_seconds: float = DEFAULT_CLEANUP_INTERVAL_SECONDS,
        keep_days: int = DEFAULT_MARKET_HISTORY_KEEP_DAYS,
        worker_cleanup: Callable[[bool], Awaitable[dict[str, Any]]] | None = None,
        market_history_archiver: Callable[[int], Awaitable[tuple[bool, int, str] | bool]]
        | None = None,
        market_history_pruner: Callable[[int], Awaitable[int]] | None = None,
        memory_shrinker: Callable[[], Awaitable[None]] | None = None,
        save_last_cleanup: Callable[[int], Awaitable[None]] | None = None,
    ) -> None:
        """绑定清理回调与保留策略。"""
        self._interval_seconds = max(0.01, float(interval_seconds))
        self._keep_days = max(KEEP_DAYS_MIN, min(KEEP_DAYS_MAX, int(keep_days)))
        self._worker_cleanup = worker_cleanup
        self._market_history_archiver = market_history_archiver
        self._market_history_pruner = market_history_pruner
        self._memory_shrinker = memory_shrinker
        self._save_last_cleanup = save_last_cleanup
        self.last_run_ms: int | None = None
        self.last_result: SystemCleanupResult | None = None

    @property
    def interval_seconds(self) -> float:
        """当前清理间隔（秒）。"""
        return self._interval_seconds

    @property
    def keep_days(self) -> int:
        """当前 K 线历史保留天数。"""
        return self._keep_days

    async def run_once(self, *, now_ms: int | None = None) -> SystemCleanupResult:
        """执行一次清理。

        - 先归档并校验超过保留期的已收盘 K 线，仅在校验通过后裁剪热表；
        - 再清理交易运行时行情缓存（其内部完成 GC 与 WAL 回收）；
        - 未注入 worker 清理或清理失败时，改用线程池 GC + 本地 shrink 兜底；
        - 最后记录清理时间。
        """
        ts = now_ms if now_ms is not None else utc_now_ms()
        deleted = 0
        archived_ok = False
        archive_error = ""
        cutoff_ms = ts - self._keep_days * 86_400_000
        can_prune = True
        if self._market_history_archiver is not None:
            try:
                arch_res = await self._market_history_archiver(cutoff_ms)
                if isinstance(arch_res, tuple):
                    archived_ok = bool(arch_res[0])
                    archive_error = str(arch_res[2]) if len(arch_res) > 2 else ""
                else:
                    archived_ok = bool(arch_res)
                if not archived_ok:
                    can_prune = False
                    logger.error(
                        "system.cleanup_archive_failed_skip_prune",
                        cutoff_ms=cutoff_ms,
                        error=archive_error or "archive returned False",
                    )
            except Exception as exc:
                archived_ok = False
                can_prune = False
                archive_error = str(exc) or type(exc).__name__
                logger.error(
                    "system.cleanup_archive_error_skip_prune",
                    cutoff_ms=cutoff_ms,
                    error=archive_error,
                )
        if can_prune and self._market_history_pruner is not None:
            deleted = int(await self._market_history_pruner(cutoff_ms))

        worker_cleanup_details: dict[str, Any] | None = None
        worker_cleanup_error = ""
        memory_reclaimed = False
        if self._worker_cleanup is not None:
            try:
                worker_cleanup_details = await self._worker_cleanup(False)
                memory_reclaimed = True
            except Exception as exc:
                worker_cleanup_error = str(exc) or type(exc).__name__
                logger.warning("system.cleanup_worker_failed", error=worker_cleanup_error)

        if not memory_reclaimed:
            # worker 清理不可用或失败时本地兜底；GC 放进线程池避免阻塞事件循环。
            await asyncio.to_thread(gc.collect)
            await self._shrink_memory()

        if self._save_last_cleanup is not None:
            try:
                await self._save_last_cleanup(ts)
            except Exception as exc:
                logger.warning(
                    "system.cleanup_time_save_failed",
                    error=str(exc) or type(exc).__name__,
                )

        result = SystemCleanupResult(
            cleaned_at_ms=ts,
            keep_days=self._keep_days,
            deleted_market_klines=deleted,
            archived_before_prune=archived_ok,
            archive_error=archive_error,
            worker_cleanup=worker_cleanup_details,
            worker_cleanup_error=worker_cleanup_error,
        )
        self.last_run_ms = ts
        self.last_result = result
        return result

    async def _shrink_memory(self) -> None:
        """回收 SQLite 页缓存；默认调用主库基础设施实现。"""
        if self._memory_shrinker is not None:
            await self._memory_shrinker()
            return
        from astra_trade.backend.infra.db import shrink_memory

        await shrink_memory()

    async def run_loop(self, stop_event: asyncio.Event) -> None:
        """周期运行清理任务直至 ``stop_event`` 被设置。

        单次清理异常向上抛出，由 bootstrap 的受管 job 统一记录并退避重启。
        """
        while not stop_event.is_set():
            await self.run_once()
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=self._interval_seconds)


__all__ = ["SystemCleanupJob", "SystemCleanupResult"]
