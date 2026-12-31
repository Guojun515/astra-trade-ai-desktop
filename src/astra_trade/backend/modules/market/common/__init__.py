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
        compute_kline_quality_report as compute_kline_quality_report,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        read_klines_parquet as read_klines_parquet,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        verify_parquet_archive as verify_parquet_archive,
    )
    from astra_trade.backend.modules.market.common.parquet_store import (
        write_klines_parquet as write_klines_parquet,
    )
    from astra_trade.backend.modules.market.common.store import KlineStore as KlineStore
    from astra_trade.common.domain.market import PERIOD_MS as PERIOD_MS
    from astra_trade.common.domain.market import period_ms as period_ms

_EXPORT_MODULES: dict[str, str] = {
    "KlineStore": "astra_trade.backend.modules.market.common.store",
    "MarketFreshnessGuard": "astra_trade.backend.modules.market.common.freshness",
    "PERIOD_MS": "astra_trade.common.domain.market",
    "TTLCache": "astra_trade.backend.modules.market.common.cache",
    "compute_kline_quality_report": "astra_trade.backend.modules.market.common.parquet_store",
    "period_ms": "astra_trade.common.domain.market",
    "read_klines_parquet": "astra_trade.backend.modules.market.common.parquet_store",
    "verify_parquet_archive": "astra_trade.backend.modules.market.common.parquet_store",
    "write_klines_parquet": "astra_trade.backend.modules.market.common.parquet_store",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "PERIOD_MS",
    "KlineStore",
    "MarketFreshnessGuard",
    "TTLCache",
    "compute_kline_quality_report",
    "period_ms",
    "read_klines_parquet",
    "verify_parquet_archive",
    "write_klines_parquet",
]
