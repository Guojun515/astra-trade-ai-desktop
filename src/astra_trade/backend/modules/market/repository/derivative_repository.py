"""HTX 衍生品情绪指标仓储。"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.market.models.entity import MarketDerivativeMetric
from astra_trade.common.domain.sentiment import DerivativeMetricPoint
from astra_trade.common.utils.money import clean_decimal, to_decimal
from astra_trade.common.utils.time import utc_now_ms


class DerivativeRepository(BaseRepository[MarketDerivativeMetric]):
    """读写 ``market_derivative_metric`` 表。"""

    model = MarketDerivativeMetric

    async def upsert_metrics(self, points: Sequence[DerivativeMetricPoint]) -> int:
        """幂等写入一批衍生品采样点。"""
        if not points:
            return 0
        rows = [
            {
                "exchange_id": item.exchange_id,
                "symbol": item.symbol,
                "metric": item.metric,
                "period": item.period,
                "value_text": str(clean_decimal(item.value)),
                "ts_ms": item.ts_ms,
            }
            for item in points
        ]
        stmt = sqlite_insert(MarketDerivativeMetric).values(rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=["exchange_id", "symbol", "metric", "period", "ts_ms"],
            set_={"value_text": stmt.excluded.value_text},
        )

        async def _op(session: AsyncSession) -> int:
            await session.execute(stmt)
            return len(rows)

        return await self._write(_op)

    async def list_series(
        self,
        symbol: str,
        metric: str,
        *,
        exchange_id: int | None = 0,
        since_ms: int = 0,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """按时间升序查询指定币种与指标的时间序列。"""

        async def _op(session: AsyncSession) -> list[dict[str, Any]]:
            stmt = select(MarketDerivativeMetric).where(
                MarketDerivativeMetric.symbol == symbol,
                MarketDerivativeMetric.metric == metric,
            )
            if exchange_id is not None and exchange_id > 0:
                stmt = stmt.where(MarketDerivativeMetric.exchange_id == exchange_id)
            if since_ms > 0:
                stmt = stmt.where(MarketDerivativeMetric.ts_ms >= since_ms)
            stmt = stmt.order_by(desc(MarketDerivativeMetric.ts_ms)).limit(limit)
            rows = list(await session.scalars(stmt))
            rows.reverse()
            return [
                {
                    "exchange_id": row.exchange_id,
                    "symbol": row.symbol,
                    "metric": row.metric,
                    "period": row.period,
                    "value": row.value_text,
                    "ts_ms": row.ts_ms,
                }
                for row in rows
            ]

        return await self._read(_op)

    async def summarize_symbol(
        self,
        symbol: str,
        *,
        exchange_id: int | None = 0,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """汇总某币种当前衍生品指标、24h 变化与 30 天历史分位。"""
        ts_now = now_ms if now_ms is not None else utc_now_ms()
        since_30d = ts_now - 30 * 86_400_000
        since_24h = ts_now - 86_400_000
        metrics = (
            "funding_rate",
            "open_interest",
            "elite_account_ls",
            "elite_position_ls",
        )
        summary: dict[str, Any] = {
            "symbol": symbol,
            "changes_24h": {},
            "percentiles_30d": {},
            "updated_at_ms": 0,
        }
        latest_ts = 0
        for metric in metrics:
            series = await self.list_series(
                symbol,
                metric,
                exchange_id=exchange_id,
                since_ms=since_30d,
                limit=10_000,
            )
            if not series:
                summary[metric] = None
                continue
            latest = series[-1]
            latest_val = to_decimal(latest["value"])
            summary[metric] = str(clean_decimal(latest_val))
            latest_ts = max(latest_ts, int(latest["ts_ms"]))

            # 24h 变化：找最接近 24 小时前的样本。
            base_24h = next(
                (item for item in series if int(item["ts_ms"]) >= since_24h),
                series[0],
            )
            prev_val = to_decimal(base_24h["value"])
            summary["changes_24h"][metric] = str(clean_decimal(latest_val - prev_val))

            # 30 天历史分位（0~1 区间）。
            values = [to_decimal(item["value"]) for item in series]
            le_count = sum(1 for v in values if v <= latest_val)
            pct = (Decimal(le_count) / Decimal(len(values))).quantize(Decimal("0.0001"))
            summary["percentiles_30d"][metric] = str(clean_decimal(pct))

        summary["updated_at_ms"] = latest_ts
        return summary


__all__ = ["DerivativeRepository"]
