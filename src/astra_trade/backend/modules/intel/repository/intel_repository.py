"""主库舆情数据（``sentiment_*`` 表）仓储。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, desc, func, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.intel.models.entity import (
    IntelFetchLog,
    IntelSentimentItem,
    IntelSentimentMetric,
    IntelSentimentSnapshot,
    IntelTriggerLog,
)
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.money import clean_decimal
from astra_trade.common.utils.time import utc_now_ms


class IntelRepository(BaseRepository[IntelSentimentItem]):
    """管理主库舆情数据的读写查询。"""

    model = IntelSentimentItem

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定主库异步会话工厂。"""
        super().__init__(session_factory)
        self._session_factory = session_factory

    async def insert_items(self, items: Sequence[Mapping[str, Any]]) -> list[str]:
        """按 ``content_hash`` 幂等插入新闻条目，返回本次新写入的 ``item_id`` 列表。"""
        if not items:
            return []
        now = utc_now_ms()
        inserted_ids: list[str] = []
        async with self._session_factory() as session:
            hashes = [str(item["content_hash"]) for item in items if item.get("content_hash")]
            existing_hashes = set(
                await session.scalars(
                    select(IntelSentimentItem.content_hash).where(
                        IntelSentimentItem.content_hash.in_(hashes)
                    )
                )
            )
            for item in items:
                c_hash = str(item["content_hash"])
                if c_hash in existing_hashes:
                    continue
                existing_hashes.add(c_hash)
                item_id = str(item.get("item_id") or new_id("news"))
                symbols = item.get("symbols") or []
                session.add(
                    IntelSentimentItem(
                        item_id=item_id,
                        source_id=str(item.get("source_id") or ""),
                        external_id=str(item.get("external_id") or ""),
                        content_hash=c_hash,
                        lang=str(item.get("lang") or "zh"),
                        title=str(item.get("title") or ""),
                        raw_content=(
                            str(item["raw_content"])
                            if item.get("raw_content") is not None
                            else None
                        ),
                        ai_summary=str(item.get("ai_summary") or ""),
                        url=str(item.get("url") or ""),
                        symbols_json=json.dumps(list(symbols), ensure_ascii=False),
                        event_type=str(item.get("event_type") or "general"),
                        sentiment_score=str(
                            clean_decimal(Decimal(str(item.get("sentiment", "0"))))
                        ),
                        importance=int(item.get("importance", 1)),
                        scored_by=str(item.get("scored_by") or "rule"),
                        published_at_ms=int(item.get("published_at_ms") or now),
                        fetched_at_ms=int(item.get("fetched_at_ms") or now),
                    )
                )
                inserted_ids.append(item_id)
            if inserted_ids:
                await session.commit()
        return inserted_ids

    async def list_unscored_items(
        self, *, min_importance: int = 2, limit: int = 20
    ) -> list[dict[str, Any]]:
        """读取仍为规则初评、尚未经 LLM 精标的新闻条目。"""
        async with self._session_factory() as session:
            rows = list(
                await session.scalars(
                    select(IntelSentimentItem)
                    .where(
                        IntelSentimentItem.scored_by == "rule",
                        IntelSentimentItem.importance >= min_importance,
                    )
                    .order_by(desc(IntelSentimentItem.published_at_ms))
                    .limit(limit)
                )
            )
            return [self._item_summary_dict(row, include_raw=True) for row in rows]

    async def update_item_tagging(
        self,
        item_id: str,
        *,
        sentiment: Decimal | str,
        importance: int,
        event_type: str,
        symbols: Sequence[str],
        ai_summary: str,
        scored_by: str,
    ) -> None:
        """回写 LLM 打标结果与一句话中文摘要 ``ai_summary``。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(IntelSentimentItem).where(IntelSentimentItem.item_id == item_id)
            )
            if row is None:
                return
            row.sentiment_score = str(clean_decimal(Decimal(str(sentiment))))
            row.importance = max(0, min(5, int(importance)))
            row.event_type = event_type or row.event_type
            row.symbols_json = json.dumps(list(symbols), ensure_ascii=False)
            if ai_summary.strip():
                row.ai_summary = ai_summary.strip()
            row.scored_by = scored_by
            await session.commit()

    async def list_news(
        self,
        *,
        symbol: str | None = None,
        since_ms: int = 0,
        min_importance: int = 0,
        lang: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """查询轻量新闻摘要列表（不包含长正文）。"""
        async with self._session_factory() as session:
            stmt = select(IntelSentimentItem).where(IntelSentimentItem.importance >= min_importance)
            if since_ms > 0:
                stmt = stmt.where(IntelSentimentItem.published_at_ms >= since_ms)
            if lang:
                stmt = stmt.where(IntelSentimentItem.lang == lang)
            stmt = stmt.order_by(desc(IntelSentimentItem.published_at_ms)).limit(
                max(1, min(limit * 4 if symbol else limit, 200))
            )
            rows = list(await session.scalars(stmt))
            result: list[dict[str, Any]] = []
            norm_sym = (symbol or "").strip().upper()
            base_sym = norm_sym.split("-")[0] if norm_sym else ""
            for row in rows:
                summary = self._item_summary_dict(row, include_raw=False)
                if norm_sym:
                    syms = {str(s).upper() for s in summary["symbols"]}
                    if norm_sym not in syms and base_sym not in syms:
                        continue
                result.append(summary)
                if len(result) >= limit:
                    break
            return result

    async def get_news_detail(self, item_id: str) -> dict[str, Any] | None:
        """按 ID 查询新闻详情（3 天内包含完整 ``raw_content``，过期后置空并标记）。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(IntelSentimentItem).where(IntelSentimentItem.item_id == item_id)
            )
            if row is None:
                return None
            return self._item_summary_dict(row, include_raw=True)

    async def upsert_metrics(self, rows: Sequence[Mapping[str, Any]]) -> int:
        """幂等写入第三方情绪指标序列。"""
        if not rows:
            return 0
        payload = [
            {
                "source_id": str(item["source_id"]),
                "symbol": str(item.get("symbol") or "MARKET"),
                "metric": str(item["metric"]),
                "period": str(item.get("period") or "1d"),
                "value_text": str(clean_decimal(Decimal(str(item["value"])))),
                "ts_ms": int(item["ts_ms"]),
            }
            for item in rows
        ]
        stmt = sqlite_insert(IntelSentimentMetric).values(payload)
        stmt = stmt.on_conflict_do_update(
            index_elements=["source_id", "symbol", "metric", "period", "ts_ms"],
            set_={"value_text": stmt.excluded.value_text},
        )
        async with self._session_factory() as session:
            await session.execute(stmt)
            await session.commit()
        return len(payload)

    async def list_metrics(
        self, metric: str, *, symbol: str = "MARKET", since_ms: int = 0, limit: int = 200
    ) -> list[dict[str, Any]]:
        """按时间升序查询第三方情绪指标序列。"""
        async with self._session_factory() as session:
            stmt = select(IntelSentimentMetric).where(
                IntelSentimentMetric.metric == metric,
                IntelSentimentMetric.symbol == symbol,
            )
            if since_ms > 0:
                stmt = stmt.where(IntelSentimentMetric.ts_ms >= since_ms)
            stmt = stmt.order_by(desc(IntelSentimentMetric.ts_ms)).limit(limit)
            rows = list(await session.scalars(stmt))
            rows.reverse()
            return [
                {
                    "source_id": row.source_id,
                    "symbol": row.symbol,
                    "metric": row.metric,
                    "period": row.period,
                    "value": row.value_text,
                    "ts_ms": row.ts_ms,
                }
                for row in rows
            ]

    async def save_snapshot(
        self,
        *,
        symbol: str,
        window_end_ms: int,
        composite_score: Decimal | str,
        label: str,
        narrative: str,
        data_fingerprint: str,
        components: Mapping[str, Any],
        top_event_ids: Sequence[str],
        freshness: Mapping[str, str],
    ) -> None:
        """幂等保存某币种的聚合舆情快照。"""
        stmt = sqlite_insert(IntelSentimentSnapshot).values(
            symbol=symbol,
            window_end_ms=window_end_ms,
            composite_score=str(clean_decimal(Decimal(str(composite_score)))),
            label=label,
            narrative=narrative,
            data_fingerprint=data_fingerprint,
            components_json=json.dumps(dict(components), ensure_ascii=False, default=str),
            top_event_ids_json=json.dumps(list(top_event_ids), ensure_ascii=False),
            freshness_json=json.dumps(dict(freshness), ensure_ascii=False),
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["symbol", "window_end_ms"],
            set_={
                "composite_score": stmt.excluded.composite_score,
                "label": stmt.excluded.label,
                "narrative": stmt.excluded.narrative,
                "data_fingerprint": stmt.excluded.data_fingerprint,
                "components_json": stmt.excluded.components_json,
                "top_event_ids_json": stmt.excluded.top_event_ids_json,
                "freshness_json": stmt.excluded.freshness_json,
            },
        )
        async with self._session_factory() as session:
            await session.execute(stmt)
            await session.commit()

    async def latest_snapshot(self, symbol: str) -> dict[str, Any] | None:
        """读取指定币种最新的聚合快照（并附带 top_events 摘要）。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(IntelSentimentSnapshot)
                .where(IntelSentimentSnapshot.symbol == symbol)
                .order_by(desc(IntelSentimentSnapshot.window_end_ms))
                .limit(1)
            )
            if row is None:
                return None
            event_ids = _safe_json_list(row.top_event_ids_json)
            top_events: list[dict[str, Any]] = []
            if event_ids:
                items = list(
                    await session.scalars(
                        select(IntelSentimentItem).where(IntelSentimentItem.item_id.in_(event_ids))
                    )
                )
                by_id = {
                    item.item_id: self._item_summary_dict(item, include_raw=False) for item in items
                }
                top_events = [by_id[eid] for eid in event_ids if eid in by_id]
            return {
                "symbol": row.symbol,
                "window_end_ms": row.window_end_ms,
                "composite_score": row.composite_score,
                "label": row.label,
                "narrative": row.narrative,
                "data_fingerprint": row.data_fingerprint,
                "components": _safe_json_dict(row.components_json),
                "top_events": top_events,
                "freshness": _safe_json_dict(row.freshness_json),
            }

    async def add_fetch_log(
        self,
        source_id: str,
        *,
        status: str,
        items_count: int = 0,
        cost_units: int = 0,
        error: str = "",
        started_at_ms: int | None = None,
    ) -> None:
        """写入数据源采集或搜索消耗日志。"""
        async with self._session_factory() as session:
            session.add(
                IntelFetchLog(
                    source_id=source_id,
                    started_at_ms=started_at_ms if started_at_ms is not None else utc_now_ms(),
                    status=status,
                    items_count=items_count,
                    cost_units=cost_units,
                    error=error,
                )
            )
            await session.commit()

    async def monthly_cost_units(self, source_id: str, *, now_ms: int | None = None) -> int:
        """统计指定数据源当前 UTC 自然月的累计配额消耗。"""
        ts = now_ms if now_ms is not None else utc_now_ms()
        dt = datetime.fromtimestamp(ts / 1000.0, tz=UTC)
        month_start_ms = int(datetime(dt.year, dt.month, 1, tzinfo=UTC).timestamp() * 1000)
        async with self._session_factory() as session:
            total = await session.scalar(
                select(func.coalesce(func.sum(IntelFetchLog.cost_units), 0)).where(
                    IntelFetchLog.source_id == source_id,
                    IntelFetchLog.started_at_ms >= month_start_ms,
                )
            )
            return int(total or 0)

    async def cleanup_retention(
        self,
        *,
        raw_cutoff_ms: int,
        summary_cutoff_ms: int,
        metric_cutoff_ms: int,
    ) -> dict[str, int]:
        """按保留阀值清理舆情历史数据，返回各类清理行数（供定时清理 job 调用）。"""

        async def _op(session: AsyncSession) -> dict[str, int]:
            res_raw = await session.execute(
                update(IntelSentimentItem)
                .where(
                    IntelSentimentItem.fetched_at_ms < raw_cutoff_ms,
                    IntelSentimentItem.raw_content.is_not(None),
                )
                .values(raw_content=None)
            )
            res_items = await session.execute(
                delete(IntelSentimentItem).where(
                    IntelSentimentItem.fetched_at_ms < summary_cutoff_ms
                )
            )
            res_snaps = await session.execute(
                delete(IntelSentimentSnapshot).where(
                    IntelSentimentSnapshot.window_end_ms < summary_cutoff_ms
                )
            )
            res_fetch = await session.execute(
                delete(IntelFetchLog).where(IntelFetchLog.started_at_ms < summary_cutoff_ms)
            )
            res_trig = await session.execute(
                delete(IntelTriggerLog).where(IntelTriggerLog.created_at_ms < summary_cutoff_ms)
            )
            res_metrics = await session.execute(
                delete(IntelSentimentMetric).where(IntelSentimentMetric.ts_ms < metric_cutoff_ms)
            )
            return {
                "cleared_raw_items": int(getattr(res_raw, "rowcount", 0) or 0),
                "deleted_items": int(getattr(res_items, "rowcount", 0) or 0),
                "deleted_snapshots": int(getattr(res_snaps, "rowcount", 0) or 0),
                "deleted_logs": int(getattr(res_fetch, "rowcount", 0) or 0)
                + int(getattr(res_trig, "rowcount", 0) or 0),
                "deleted_metrics": int(getattr(res_metrics, "rowcount", 0) or 0),
            }

        return await self._write(_op)

    async def add_trigger_log(
        self,
        *,
        reason: str,
        symbols: Sequence[str],
        event_ids: Sequence[str],
        accepted: bool,
        merged: bool = False,
        reject_reason: str = "",
    ) -> None:
        """记录舆情异动唤醒 Agent 的审计日志。"""
        async with self._session_factory() as session:
            session.add(
                IntelTriggerLog(
                    reason=reason,
                    symbols_json=json.dumps(list(symbols), ensure_ascii=False),
                    event_ids_json=json.dumps(list(event_ids), ensure_ascii=False),
                    accepted=accepted,
                    merged=merged,
                    reject_reason=reject_reason,
                    created_at_ms=utc_now_ms(),
                )
            )
            await session.commit()

    @staticmethod
    def _item_summary_dict(row: IntelSentimentItem, *, include_raw: bool) -> dict[str, Any]:
        """转换单条新闻 ORM 为字典。"""
        data: dict[str, Any] = {
            "item_id": row.item_id,
            "source_id": row.source_id,
            "lang": row.lang,
            "title": row.title,
            "ai_summary": row.ai_summary,
            "url": row.url,
            "symbols": _safe_json_list(row.symbols_json),
            "event_type": row.event_type,
            "sentiment": row.sentiment_score,
            "importance": row.importance,
            "scored_by": row.scored_by,
            "published_at_ms": row.published_at_ms,
        }
        if include_raw:
            data["raw_content"] = row.raw_content
            data["content_expired"] = row.raw_content is None
        return data


def _safe_json_list(raw: str) -> list[str]:
    try:
        parsed = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    return [str(x) for x in parsed] if isinstance(parsed, list) else []


def _safe_json_dict(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


__all__ = ["IntelRepository"]
