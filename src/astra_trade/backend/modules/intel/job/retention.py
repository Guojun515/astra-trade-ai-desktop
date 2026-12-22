"""主库舆情数据分级保留与清理任务。

默认策略：
- ``raw_content``（完整新闻正文）：保留 3 天，到期置空释放存储；
- ``ai_summary``、``sentiment_snapshot``、各类日志：保留 30 天；
- ``sentiment_metric``（F&G 等情绪指标序列）：保留 365 天。

清理 SQL 由 :class:`IntelRepository` 负责，本任务只负责计算保留阀值并调度。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from astra_trade.backend.modules.intel.repository import IntelRepository
from astra_trade.common.utils.time import utc_now_ms


@dataclass(frozen=True, slots=True)
class RetentionCleanupResult:
    """一次分级清理的执行统计。"""

    cleared_raw_items: int = 0
    deleted_items: int = 0
    deleted_snapshots: int = 0
    deleted_logs: int = 0
    deleted_metrics: int = 0


async def cleanup_intel_data(
    session_factory: Any | None = None,
    *,
    raw_days: int = 3,
    summary_days: int = 30,
    metric_days: int = 365,
    now_ms: int | None = None,
) -> RetentionCleanupResult:
    """按保留期清理主库舆情历史数据。"""
    ts = now_ms if now_ms is not None else utc_now_ms()
    raw_cutoff = ts - max(1, raw_days) * 86_400_000
    summary_cutoff = ts - max(1, summary_days) * 86_400_000
    metric_cutoff = ts - max(1, metric_days) * 86_400_000
    repository = (
        IntelRepository(session_factory)
        if session_factory is not None
        else IntelRepository.default()
    )
    stats = await repository.cleanup_retention(
        raw_cutoff_ms=raw_cutoff,
        summary_cutoff_ms=summary_cutoff,
        metric_cutoff_ms=metric_cutoff,
    )
    return RetentionCleanupResult(**stats)


__all__ = ["RetentionCleanupResult", "cleanup_intel_data"]
