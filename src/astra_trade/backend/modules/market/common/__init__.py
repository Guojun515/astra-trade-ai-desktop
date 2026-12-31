"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.market.common.cache import TTLCache as TTLCache
    from astra_trade.backend.modules.market.common.freshness import (
        MarketFreshnessGuard as MarketFreshnessGuard,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        DEFAULT_RESEARCH_ROOT as DEFAULT_RESEARCH_ROOT,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        backtest_report_path as backtest_report_path,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        compute_kline_quality_report as compute_kline_quality_report,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        derivative_partition_path as derivative_partition_path,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        kline_partition_path as kline_partition_path,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        quality_report_path as quality_report_path,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        read_derivatives_parquet as read_derivatives_parquet,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        read_klines_parquet as read_klines_parquet,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        short_timeframe as short_timeframe,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        verify_parquet_archive as verify_parquet_archive,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        verify_parquet_archive_detailed as verify_parquet_archive_detailed,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        write_backtest_report as write_backtest_report,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        write_derivatives_parquet as write_derivatives_parquet,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        write_klines_parquet as write_klines_parquet,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        write_quality_report as write_quality_report,
    )
    from astra_trade.backend.modules.market.common.store import KlineStore as KlineStore
    from astra_trade.common.domain.market import PERIOD_MS as PERIOD_MS
    from astra_trade.common.domain.market import period_ms as period_ms

_EXPORT_MODULES: dict[str, str] = {
    "DEFAULT_RESEARCH_ROOT": "astra_trade.backend.modules.market.common.parquet_store",
    "KlineStore": "astra_trade.backend.modules.market.common.store",
    "MarketFreshnessGuard": "astra_trade.backend.modules.market.common.freshness",
    "PERIOD_MS": "astra_trade.common.domain.market",
    "TTLCache": "astra_trade.backend.modules.market.common.cache",
    "backtest_report_path": "astra_trade.backend.modules.market.common.parquet_store",
    "compute_kline_quality_report": "astra_trade.backend.modules.market.common.parquet_store",
    "derivative_partition_path": "astra_trade.backend.modules.market.common.parquet_store",
    "kline_partition_path": "astra_trade.backend.modules.market.common.parquet_store",
    "period_ms": "astra_trade.common.domain.market",
    "quality_report_path": "astra_trade.backend.modules.market.common.parquet_store",
    "read_derivatives_parquet": "astra_trade.backend.modules.market.common.parquet_store",
    "read_klines_parquet": "astra_trade.backend.modules.market.common.parquet_store",
    "short_timeframe": "astra_trade.backend.modules.market.common.parquet_store",
    "verify_parquet_archive": "astra_trade.backend.modules.market.common.parquet_store",
    "verify_parquet_archive_detailed": "astra_trade.backend.modules.market.common.parquet_store",
    "write_backtest_report": "astra_trade.backend.modules.market.common.parquet_store",
    "write_derivatives_parquet": "astra_trade.backend.modules.market.common.parquet_store",
    "write_klines_parquet": "astra_trade.backend.modules.market.common.parquet_store",
    "write_quality_report": "astra_trade.backend.modules.market.common.parquet_store",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "DEFAULT_RESEARCH_ROOT",
    "PERIOD_MS",
    "KlineStore",
    "MarketFreshnessGuard",
    "TTLCache",
    "backtest_report_path",
    "compute_kline_quality_report",
    "derivative_partition_path",
    "kline_partition_path",
    "period_ms",
    "quality_report_path",
    "read_derivatives_parquet",
    "read_klines_parquet",
    "short_timeframe",
    "verify_parquet_archive",
    "verify_parquet_archive_detailed",
    "write_backtest_report",
    "write_derivatives_parquet",
    "write_klines_parquet",
    "write_quality_report",
]
