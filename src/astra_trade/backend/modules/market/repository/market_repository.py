"""行情 K 线仓储：本地持久化、区间读取与缺口检测。

参考 Java 版 ``MarketKlineEntity``：交易所行情 K 线按
``交易所 + 合约 + 周期 + 开盘时间`` 唯一落库（SQLite），
历史查询优先读本地、缺口回源交易所后回填。
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from astra_trade.backend.infra.db import BaseRepository, upsert_rows
from astra_trade.backend.modules.market.models.entity import MarketKline
from astra_trade.common.utils.time import utc_now_ms


class MarketKlineRepository(BaseRepository[MarketKline]):
    """行情 K 线仓储（异步会话）。"""

    model = MarketKline

    async def upsert_many(self, bars: list[dict[str, object]]) -> None:
        """批量写入 K 线；同键覆盖（形成中 K 线随推送滚动更新）。

        Args:
            bars: ``{exchange, symbol, timeframe, open_time_ms, open, high,
                low, close, volume, closed, source}`` 字典列表。
        """
        if not bars:
            return
        now = utc_now_ms()
        rows: list[dict[str, object]] = [
            {
                "exchange": str(bar["exchange"]),
                "symbol": str(bar["symbol"]),
                "timeframe": str(bar["timeframe"]),
                "open_time_ms": int(str(bar["open_time_ms"])),
                "open": Decimal(str(bar["open"])),
                "high": Decimal(str(bar["high"])),
                "low": Decimal(str(bar["low"])),
                "close": Decimal(str(bar["close"])),
                "volume": Decimal(str(bar["volume"])),
                "closed": bool(bar.get("closed", False)),
                "updated_at_ms": now,
                "source": str(bar.get("source", "ws")),
            }
            for bar in bars
        ]

        async def _op(session: AsyncSession) -> None:
            # 按 50 条分批执行方言无关批量 UPSERT，兼顾绑定变量上限与低写锁争抢。
            await upsert_rows(
                session,
                MarketKline,
                rows,
                index_elements=("exchange", "symbol", "timeframe", "open_time_ms"),
                update_fields=("open", "high", "low", "close", "volume", "closed", "source"),
                static_updates={"updated_at_ms": now},
                chunk_size=50,
            )

        await self._write(_op)

    async def load_range(
        self,
        symbol: str,
        timeframe: str,
        *,
        start_ms: int,
        end_ms: int,
        limit: int = 1000,
        exchange: str = "htx",
    ) -> list[dict[str, object]]:
        """读取时间区间内的 K 线（升序）。"""

        async def _op(session: AsyncSession) -> list[dict[str, object]]:
            rows = await session.scalars(
                select(MarketKline)
                .where(
                    MarketKline.exchange == exchange,
                    MarketKline.symbol == symbol,
                    MarketKline.timeframe == timeframe,
                    MarketKline.open_time_ms >= start_ms,
                    MarketKline.open_time_ms <= end_ms,
                )
                .order_by(MarketKline.open_time_ms)
                .limit(limit)
            )
            return [self._to_dict(row) for row in rows]

        return await self._read(_op)

    async def latest_open_time(
        self,
        symbol: str,
        timeframe: str,
        *,
        exchange: str = "htx",
    ) -> int | None:
        """最新一根 K 线的开盘时间；没有任何记录返回 None。"""

        async def _op(session: AsyncSession) -> int | None:
            row = await session.scalar(
                select(MarketKline.open_time_ms)
                .where(
                    MarketKline.exchange == exchange,
                    MarketKline.symbol == symbol,
                    MarketKline.timeframe == timeframe,
                )
                .order_by(MarketKline.open_time_ms.desc())
                .limit(1)
            )
            return int(row) if row is not None else None

        return await self._read(_op)

    async def list_closed_series_cutoffs(
        self,
        before_ms: int,
        *,
        min_keep_per_series: int = 0,
    ) -> list[tuple[str, str, str, int]]:
        """计算每个 ``(exchange, symbol, timeframe)`` 序列可归档/裁剪的截止时间（不含）。"""
        if before_ms <= 0:
            return []

        async def _op(session: AsyncSession) -> list[tuple[str, str, str, int]]:
            series_rows = (
                await session.execute(
                    select(
                        MarketKline.exchange,
                        MarketKline.symbol,
                        MarketKline.timeframe,
                    )
                    .where(MarketKline.closed.is_(True))
                    .distinct()
                )
            ).all()
            if min_keep_per_series <= 0:
                return [(str(ex), str(sym), str(tf), before_ms) for ex, sym, tf in series_rows]
            keep_n = int(min_keep_per_series)
            cutoffs: list[tuple[str, str, str, int]] = []
            for ex, sym, tf in series_rows:
                boundary = await session.scalar(
                    select(MarketKline.open_time_ms)
                    .where(
                        MarketKline.exchange == ex,
                        MarketKline.symbol == sym,
                        MarketKline.timeframe == tf,
                        MarketKline.closed.is_(True),
                    )
                    .order_by(MarketKline.open_time_ms.desc())
                    .offset(keep_n - 1)
                    .limit(1)
                )
                if boundary is None:
                    continue
                cutoffs.append((str(ex), str(sym), str(tf), min(before_ms, int(boundary))))
            return cutoffs

        return await self._read(_op)

    async def list_closed_series_batch(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        *,
        before_ms: int,
        after_open_time_ms: int = -1,
        limit: int = 50_000,
    ) -> list[dict[str, object]]:
        """按游标 ``open_time_ms > after_open_time_ms`` 分批读取某序列待归档已收盘 K 线。"""
        if before_ms <= 0 or limit <= 0:
            return []

        async def _op(session: AsyncSession) -> list[dict[str, object]]:
            rows = (
                await session.scalars(
                    select(MarketKline)
                    .where(
                        MarketKline.exchange == exchange,
                        MarketKline.symbol == symbol,
                        MarketKline.timeframe == timeframe,
                        MarketKline.closed.is_(True),
                        MarketKline.open_time_ms < before_ms,
                        MarketKline.open_time_ms > after_open_time_ms,
                    )
                    .order_by(MarketKline.open_time_ms.asc())
                    .limit(limit)
                )
            ).all()
            return [
                {
                    "exchange": str(r.exchange),
                    "symbol": str(r.symbol),
                    "timeframe": str(r.timeframe),
                    "open_time_ms": int(r.open_time_ms),
                    "open": str(r.open),
                    "high": str(r.high),
                    "low": str(r.low),
                    "close": str(r.close),
                    "volume": str(r.volume),
                    "closed": bool(r.closed),
                    "source": str(r.source),
                }
                for r in rows
            ]

        return await self._read(_op)

    async def list_closed_before(
        self,
        before_ms: int,
        *,
        min_keep_per_series: int = 0,
        limit: int = 50_000,
    ) -> list[dict[str, object]]:
        """列出即将被裁剪的已收盘 K 线（用于归档并校验至 Parquet 研究冷湖）。"""
        if before_ms <= 0:
            return []

        async def _op(session: AsyncSession) -> list[dict[str, object]]:
            if min_keep_per_series <= 0:
                rows = (
                    await session.scalars(
                        select(MarketKline)
                        .where(MarketKline.closed.is_(True), MarketKline.open_time_ms < before_ms)
                        .order_by(MarketKline.open_time_ms.asc())
                        .limit(limit)
                    )
                ).all()
                return [
                    {
                        "exchange": str(r.exchange),
                        "symbol": str(r.symbol),
                        "timeframe": str(r.timeframe),
                        "open_time_ms": int(r.open_time_ms),
                        "open": str(r.open),
                        "high": str(r.high),
                        "low": str(r.low),
                        "close": str(r.close),
                        "volume": str(r.volume),
                        "closed": bool(r.closed),
                        "source": str(r.source),
                    }
                    for r in rows
                ]

            series_rows = (
                await session.execute(
                    select(
                        MarketKline.exchange,
                        MarketKline.symbol,
                        MarketKline.timeframe,
                    )
                    .where(MarketKline.closed.is_(True))
                    .distinct()
                )
            ).all()
            collected: list[dict[str, object]] = []
            keep_n = int(min_keep_per_series)
            for ex, sym, tf in series_rows:
                remaining = limit - len(collected)
                if remaining <= 0:
                    break
                boundary = await session.scalar(
                    select(MarketKline.open_time_ms)
                    .where(
                        MarketKline.exchange == ex,
                        MarketKline.symbol == sym,
                        MarketKline.timeframe == tf,
                        MarketKline.closed.is_(True),
                    )
                    .order_by(MarketKline.open_time_ms.desc())
                    .offset(keep_n - 1)
                    .limit(1)
                )
                if boundary is None:
                    continue
                series_cutoff = min(before_ms, int(boundary))
                rows = (
                    await session.scalars(
                        select(MarketKline)
                        .where(
                            MarketKline.exchange == ex,
                            MarketKline.symbol == sym,
                            MarketKline.timeframe == tf,
                            MarketKline.closed.is_(True),
                            MarketKline.open_time_ms < series_cutoff,
                        )
                        .order_by(MarketKline.open_time_ms.asc())
                        .limit(remaining)
                    )
                ).all()
                collected.extend(
                    {
                        "exchange": str(r.exchange),
                        "symbol": str(r.symbol),
                        "timeframe": str(r.timeframe),
                        "open_time_ms": int(r.open_time_ms),
                        "open": str(r.open),
                        "high": str(r.high),
                        "low": str(r.low),
                        "close": str(r.close),
                        "volume": str(r.volume),
                        "closed": bool(r.closed),
                        "source": str(r.source),
                    }
                    for r in rows
                )
            return collected

        return await self._read(_op)

    async def prune_closed(
        self,
        before_ms: int,
        *,
        batch_size: int = 5000,
        min_keep_per_series: int = 0,
    ) -> int:
        """删除开盘时间早于 ``before_ms`` 的已收盘 K 线，返回删除行数。

        只删 ``closed=True`` 的终值行：形成中的 K 线还在被推送覆写，
        删掉会让图表下一帧缺一根。分批提交避免长时间持有写锁。

        Args:
            before_ms: 回收截止时间（Unix 毫秒，不含）。
            batch_size: 单批删除行数。
            min_keep_per_series: 每个 ``(exchange, symbol, timeframe)`` 序列至少
                保留的已收盘 K 线根数（如 ``250``，避免 90 天裁剪误删日线/周线导致
                ``EMA200`` 等长周期指标失效）；``<= 0`` 表示不按序列保底。

        Returns:
            实际删除的行数。
        """
        if before_ms <= 0:
            return 0
        deleted = 0

        if min_keep_per_series <= 0:

            async def _delete_batch(session: AsyncSession) -> int:
                ids = (
                    await session.scalars(
                        select(MarketKline.id)
                        .where(
                            MarketKline.closed.is_(True),
                            MarketKline.open_time_ms < before_ms,
                        )
                        .limit(batch_size)
                    )
                ).all()
                if not ids:
                    return 0
                await session.execute(delete(MarketKline).where(MarketKline.id.in_(ids)))
                return len(ids)

            while True:
                batch_deleted = await self._write(_delete_batch)
                if batch_deleted == 0:
                    break
                deleted += batch_deleted
            return deleted

        keep_n = int(min_keep_per_series)

        async def _load_series_cutoffs(
            session: AsyncSession,
        ) -> list[tuple[str, str, str, int]]:
            series_rows = (
                await session.execute(
                    select(
                        MarketKline.exchange,
                        MarketKline.symbol,
                        MarketKline.timeframe,
                    )
                    .where(MarketKline.closed.is_(True))
                    .distinct()
                )
            ).all()
            cutoffs: list[tuple[str, str, str, int]] = []
            for ex, sym, tf in series_rows:
                boundary = await session.scalar(
                    select(MarketKline.open_time_ms)
                    .where(
                        MarketKline.exchange == ex,
                        MarketKline.symbol == sym,
                        MarketKline.timeframe == tf,
                        MarketKline.closed.is_(True),
                    )
                    .order_by(MarketKline.open_time_ms.desc())
                    .offset(keep_n - 1)
                    .limit(1)
                )
                if boundary is None:
                    continue
                cutoffs.append((str(ex), str(sym), str(tf), min(before_ms, int(boundary))))
            return cutoffs

        cutoffs = await self._read(_load_series_cutoffs)
        for ex, sym, tf, series_cutoff in cutoffs:

            async def _delete_series_batch(
                session: AsyncSession,
                _ex: str = ex,
                _sym: str = sym,
                _tf: str = tf,
                _cutoff: int = series_cutoff,
            ) -> int:
                ids = (
                    await session.scalars(
                        select(MarketKline.id)
                        .where(
                            MarketKline.exchange == _ex,
                            MarketKline.symbol == _sym,
                            MarketKline.timeframe == _tf,
                            MarketKline.closed.is_(True),
                            MarketKline.open_time_ms < _cutoff,
                        )
                        .limit(batch_size)
                    )
                ).all()
                if not ids:
                    return 0
                await session.execute(delete(MarketKline).where(MarketKline.id.in_(ids)))
                return len(ids)

            while True:
                batch_deleted = await self._write(_delete_series_batch)
                if batch_deleted == 0:
                    break
                deleted += batch_deleted
        return deleted

    @staticmethod
    def _to_dict(row: MarketKline) -> dict[str, object]:
        """行转字典（与 Worker 行情接口的 K 线字段对齐）。"""
        return {
            "symbol": row.symbol,
            "timeframe": row.timeframe,
            "open_time_ms": row.open_time_ms,
            "open": str(row.open),
            "high": str(row.high),
            "low": str(row.low),
            "close": str(row.close),
            "volume": str(row.volume),
            "closed": row.closed,
        }


__all__ = ["MarketKlineRepository"]
