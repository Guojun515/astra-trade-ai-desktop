"""行情 K 线仓储测试：按保留期裁剪历史数据。"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.market.repository.market_repository import MarketKlineRepository


def _bar(open_time_ms: int, *, closed: bool = True) -> dict[str, object]:
    """构造一根 BTC-USDT 1h K 线。"""
    return {
        "exchange": "htx",
        "symbol": "BTC-USDT",
        "timeframe": "1h",
        "open_time_ms": open_time_ms,
        "open": "100",
        "high": "101",
        "low": "99",
        "close": "100.5",
        "volume": "1",
        "closed": closed,
    }


async def test_prune_closed_removes_only_expired_closed_rows(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证只删超期的已收盘 K 线，保留超期但仍在形成的行。"""
    repository = MarketKlineRepository(session_factory)
    await repository.upsert_many(
        [
            _bar(1_000),
            _bar(2_000, closed=False),
            _bar(9_000),
        ]
    )

    assert await repository.prune_closed(5_000) == 1

    remaining = await repository.load_range("BTC-USDT", "1h", start_ms=0, end_ms=10_000)
    assert [row["open_time_ms"] for row in remaining] == [2_000, 9_000]


async def test_prune_closed_batches_and_ignores_invalid_cutoff(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证分批删除累积行数，且非正数截止时间不删任何数据。"""
    repository = MarketKlineRepository(session_factory)
    await repository.upsert_many([_bar(1_000), _bar(2_000), _bar(3_000)])

    # 截止时间非法时直接跳过，避免误删全表。
    assert await repository.prune_closed(0) == 0
    assert await repository.prune_closed(-1) == 0

    assert await repository.prune_closed(4_000, batch_size=1) == 3
    assert await repository.load_range("BTC-USDT", "1h", start_ms=0, end_ms=10_000) == []


async def test_prune_closed_preserves_min_keep_per_series(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """按序列保底保留最少已收盘根数，避免 90 天清理误删日线等大周期指标历史。"""
    repository = MarketKlineRepository(session_factory)
    await repository.upsert_many(
        [
            {**_bar(1_000), "timeframe": "1d"},
            {**_bar(2_000), "timeframe": "1d"},
            {**_bar(3_000), "timeframe": "1d"},
            {**_bar(4_000), "timeframe": "1d"},
            {**_bar(1_000), "timeframe": "15m"},
            {**_bar(2_000), "timeframe": "15m"},
        ]
    )

    # 1d 有 4 根、保底 3 根：只删最老的 1_000；15m 只有 2 根 <= 3：全部保留。
    deleted = await repository.prune_closed(10_000, min_keep_per_series=3)
    assert deleted == 1

    daily = await repository.load_range("BTC-USDT", "1d", start_ms=0, end_ms=10_000)
    assert [row["open_time_ms"] for row in daily] == [2_000, 3_000, 4_000]
    m15 = await repository.load_range("BTC-USDT", "15m", start_ms=0, end_ms=10_000)
    assert [row["open_time_ms"] for row in m15] == [1_000, 2_000]
