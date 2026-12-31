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
) -> tuple[bool, int, str]:
    """将待裁剪的已收盘 K 线先归档并回读校验至 Parquet 冷湖。

    Returns:
        ``(ok, archived_count, error_message)``；仅当 ``ok=True`` 时调用方才允许裁剪热表。
    """
    from pathlib import Path

    from astra_trade.backend.modules.market.common import (
        verify_parquet_archive,
        write_klines_parquet,
    )
    from astra_trade.common.config import get_settings

    repo = _market_repository()
    rows = await repo.list_closed_before(cutoff_ms, min_keep_per_series=min_keep_per_series)
    if not rows:
        return True, 0, ""
    target = (
        Path(archive_dir)
        if archive_dir is not None
        else Path(get_settings().data_dir) / "research" / "klines"
    )
    try:
        write_klines_parquet(target, rows)
        ok, err = verify_parquet_archive(target, rows)
    except Exception as exc:
        return False, 0, str(exc) or type(exc).__name__
    return ok, len(rows) if ok else 0, err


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
    "build_derivative_collector",
    "build_kline_store",
    "build_market_stream_hub",
    "create_freshness_guard",
    "prune_closed_klines",
]
