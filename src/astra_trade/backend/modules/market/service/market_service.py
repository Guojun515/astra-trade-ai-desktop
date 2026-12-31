"""行情查询辅助服务与运行时装配工厂。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from astra_trade.backend.modules.market.common import KlineStore, MarketFreshnessGuard
from astra_trade.backend.modules.market.job import DerivativeCollector, MarketStreamHub
from astra_trade.backend.modules.market.repository import (
    DerivativeRepository,
    MarketKlineRepository,
)

# 每个 (exchange, symbol, timeframe) 至少保留的已收盘 K 线根数，确保 EMA200 等长周期指标不被按天清理误删。
DEFAULT_MIN_KEEP_BARS_PER_SERIES = 250


def _market_repository() -> MarketKlineRepository:
    """延迟创建 K 线仓储（与 Worker 共用同一 SQLite 文件）。"""
    return MarketKlineRepository.default()


async def archive_closed_klines(
    cutoff_ms: int,
    *,
    archive_dir: str | None = None,
    min_keep_per_series: int = DEFAULT_MIN_KEEP_BARS_PER_SERIES,
    batch_size: int = 50_000,
) -> tuple[bool, int, str]:
    """分批循环归档全部待裁剪已收盘 K 线并回读校验至 Parquet 冷湖。

    消除单次 50k 上限与无界裁剪之间的丢数风险：遍历每个序列游标直至所有符合条件的
    过期已收盘 K 线均通过数量与时间范围校验。

    Returns:
        ``(ok, archived_count, error_message)``；仅当 ``ok=True`` 时调用方才允许裁剪热表。
    """
    from pathlib import Path

    from astra_trade.backend.modules.market.common import (
        verify_parquet_archive_detailed,
        write_klines_parquet,
    )
    from astra_trade.common.config import get_settings

    repo = _market_repository()
    target = (
        Path(archive_dir) if archive_dir is not None else Path(get_settings().data_dir) / "research"
    )
    cutoffs = await repo.list_closed_series_cutoffs(
        cutoff_ms, min_keep_per_series=min_keep_per_series
    )
    if not cutoffs:
        return True, 0, ""

    total_archived = 0
    for ex, sym, tf, series_cutoff in cutoffs:
        cursor = -1
        while True:
            rows = await repo.list_closed_series_batch(
                ex,
                sym,
                tf,
                before_ms=series_cutoff,
                after_open_time_ms=cursor,
                limit=batch_size,
            )
            if not rows:
                break
            try:
                write_klines_parquet(target, rows)
                diag = verify_parquet_archive_detailed(target, rows)
            except Exception as exc:
                return False, total_archived, str(exc) or type(exc).__name__
            if not diag["ok"]:
                return False, total_archived, str(diag["error"])
            total_archived += len(rows)
            cursor = int(str(rows[-1]["open_time_ms"]))
            if len(rows) < batch_size:
                break

    return True, total_archived, ""


async def prune_closed_klines(
    cutoff_ms: int,
    *,
    min_keep_per_series: int = DEFAULT_MIN_KEEP_BARS_PER_SERIES,
) -> int:
    """删除截止时间之前已收盘的 K 线（按序列保底保留最少根数），返回删除行数。"""
    return await _market_repository().prune_closed(
        cutoff_ms,
        min_keep_per_series=min_keep_per_series,
    )


def create_freshness_guard() -> MarketFreshnessGuard:
    """构造行情新鲜度守卫（供交易运行时使用）。"""
    return MarketFreshnessGuard()


def build_kline_store(
    session_factory: Any,
    backfill: Callable[[str, str, int, int], Awaitable[list[dict[str, Any]]]],
) -> KlineStore:
    """构造本地优先 K 线服务（内部自建仓储）。"""
    return KlineStore(MarketKlineRepository(session_factory), backfill)


def build_market_stream_hub(
    *,
    flush_interval: float = 0.1,
    queue_size: int = 200,
) -> MarketStreamHub:
    """构造公共行情流总线。"""
    return MarketStreamHub(flush_interval=flush_interval, queue_size=queue_size)


def build_derivative_collector(
    session_factory: Any,
    market_provider: Callable[[], Any],
) -> DerivativeCollector:
    """构造衍生品情绪指标采集器（内部自建仓储）。"""
    return DerivativeCollector(
        DerivativeRepository(session_factory),
        market_provider,
    )


__all__ = [
    "DEFAULT_MIN_KEEP_BARS_PER_SERIES",
    "archive_closed_klines",
    "build_derivative_collector",
    "build_kline_store",
    "build_market_stream_hub",
    "create_freshness_guard",
    "prune_closed_klines",
]
