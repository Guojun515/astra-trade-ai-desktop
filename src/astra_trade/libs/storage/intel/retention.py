"""独立舆情库（``astra_intel.db``）分级保留与清理任务。

默认策略：
- ``raw_content``（完整新闻正文）：保留 3 天，到期置空释放存储；
- ``ai_summary``、``sentiment_snapshot``、各类日志：保留 30 天；
- ``sentiment_metric``（F&G 等情绪指标序列）：保留 365 天。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.storage.intel.models import (
    IntelFetchLog,
    IntelSentimentItem,
    IntelSentimentMetric,
    IntelSentimentSnapshot,
    IntelTriggerLog,
)


@dataclass(frozen=True, slots=True)
class RetentionCleanupResult:
    """一次分级清理的执行统计。"""

    cleared_raw_items: int = 0
    deleted_items: int = 0
    deleted_snapshots: int = 0
    deleted_logs: int = 0
    deleted_metrics: int = 0


async def cleanup_intel_data(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    raw_days: int = 3,
    summary_days: int = 30,
    metric_days: int = 365,
    now_ms: int | None = None,
) -> RetentionCleanupResult:
    """按保留期清理 ``astra_intel.db`` 历史数据。"""
    ts = now_ms if now_ms is not None else utc_now_ms()
    raw_cutoff = ts - max(1, raw_days) * 86_400_000
    summary_cutoff = ts - max(1, summary_days) * 86_400_000
    metric_cutoff = ts - max(1, metric_days) * 86_400_000

    async with session_factory() as session:
        # 1. 超过 raw_days 的记录置空完整正文，保留标题、ai_summary 与 url。
        res_raw = await session.execute(
            update(IntelSentimentItem)
            .where(
                IntelSentimentItem.fetched_at_ms < raw_cutoff,
                IntelSentimentItem.raw_content.is_not(None),
            )
            .values(raw_content=None)
        )
        # 2. 超过 summary_days 的记录整行删除。
        res_items = await session.execute(
            delete(IntelSentimentItem).where(IntelSentimentItem.fetched_at_ms < summary_cutoff)
        )
        res_snaps = await session.execute(
            delete(IntelSentimentSnapshot).where(
                IntelSentimentSnapshot.window_end_ms < summary_cutoff
            )
        )
        res_fetch = await session.execute(
            delete(IntelFetchLog).where(IntelFetchLog.started_at_ms < summary_cutoff)
        )
        res_trig = await session.execute(
            delete(IntelTriggerLog).where(IntelTriggerLog.created_at_ms < summary_cutoff)
        )
        # 3. 超过 metric_days 的第三方指标序列删除。
        res_metrics = await session.execute(
            delete(IntelSentimentMetric).where(IntelSentimentMetric.ts_ms < metric_cutoff)
        )
        await session.commit()

    return RetentionCleanupResult(
        cleared_raw_items=int(getattr(res_raw, "rowcount", 0) or 0),
        deleted_items=int(getattr(res_items, "rowcount", 0) or 0),
        deleted_snapshots=int(getattr(res_snaps, "rowcount", 0) or 0),
        deleted_logs=int(getattr(res_fetch, "rowcount", 0) or 0)
        + int(getattr(res_trig, "rowcount", 0) or 0),
        deleted_metrics=int(getattr(res_metrics, "rowcount", 0) or 0),
    )


__all__ = ["RetentionCleanupResult", "cleanup_intel_data"]
