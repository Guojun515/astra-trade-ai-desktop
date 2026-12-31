"""多源舆情信号综合评分与快照聚合器。

结合主库 HTX 衍生品指标、主库 F&G 情绪指标以及按时间半衰期衰减的
新闻情绪，计算归一化综合分 ``composite_score`` 并写入 ``sentiment_snapshot``。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from astra_trade.backend.modules.intel.repository import IntelRepository
from astra_trade.backend.modules.intel.service.pipeline.narrative import NarrativeGenerator
from astra_trade.common.domain.sentiment import label_from_score
from astra_trade.common.utils.money import clean_decimal
from astra_trade.common.utils.time import utc_now_ms

_HALF_LIFE_HOURS = 1.5
_NEWS_WINDOW_MS = 6 * 3_600_000
_TOP_EVENT_WINDOW_MS = 4 * 3_600_000


def news_time_decay_weight(age_hours: float, *, half_life_hours: float = _HALF_LIFE_HOURS) -> float:
    """计算新闻时间半衰期权重（越久越低）。"""
    if age_hours <= 0:
        return 1.0
    return float(math.exp(-math.log(2.0) * age_hours / max(0.5, half_life_hours)))


class SentimentAggregator:
    """定时聚合各币种的 ``sentiment_snapshot``。"""

    def __init__(
        self,
        intel_repository: IntelRepository,
        derivative_repository: Any | None = None,
        narrative_generator: NarrativeGenerator | None = None,
    ) -> None:
        """初始化综合聚合器。"""
        self._intel = intel_repository
        self._deriv = derivative_repository
        self._narrative = narrative_generator or NarrativeGenerator()

    async def aggregate_symbol(
        self,
        symbol: str,
        *,
        freshness: Mapping[str, str] | None = None,
        exchange_id: int = 0,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """聚合指定币种当前态势快照并写入主库 ``sentiment_snapshot`` 表。"""
        ts = now_ms if now_ms is not None else utc_now_ms()
        since_window = ts - _NEWS_WINDOW_MS
        top_since_window = ts - _TOP_EVENT_WINDOW_MS

        # 1. 新闻情绪分（最近 6 小时内按重要度 × 1.5 小时半衰期加权平均）。
        news_items = await self._intel.list_news(
            symbol=symbol,
            since_ms=since_window,
            min_importance=1,
            limit=30,
        )
        # 若该币种专属新闻较少，补充全市场高重要度事件。
        if len(news_items) < 3:
            macro_items = await self._intel.list_news(
                symbol=None,
                since_ms=since_window,
                min_importance=3,
                limit=10,
            )
            seen_ids = {item["item_id"] for item in news_items}
            for item in macro_items:
                if item["item_id"] not in seen_ids and not item["symbols"]:
                    news_items.append(item)
                    seen_ids.add(item["item_id"])

        news_score = _weighted_news_score(news_items, now_ms=ts)
        recent_events = [
            item for item in news_items if int(item.get("published_at_ms") or 0) >= top_since_window
        ]
        top_events = sorted(
            recent_events,
            key=lambda x: (int(x.get("importance", 1)), int(x.get("published_at_ms", 0))),
            reverse=True,
        )[:3]

        # 2. 恐惧贪婪指数 F&G（映射 0..100 -> -1..1）。
        fng_series = await self._intel.list_metrics("fng", symbol="MARKET", limit=1)
        fng_value = str(fng_series[-1]["value"]) if fng_series else None
        fng_score = (
            max(
                Decimal("-1"),
                min(Decimal("1"), (Decimal(fng_value) - Decimal("50")) / Decimal("50")),
            )
            if fng_value is not None
            else Decimal("0")
        )

        # 3. 主库 HTX 衍生品指标（只读）。
        deriv_summary: dict[str, Any] = {}
        if self._deriv is not None:
            deriv_summary = await self._deriv.summarize_symbol(
                symbol, exchange_id=exchange_id, now_ms=ts
            )
        deriv_score = _derivatives_sentiment_score(deriv_summary)

        # 4. 加权合成综合分（有新闻：衍生品 0.50 + 新闻 0.30 + F&G 0.20；无新闻时按比例归一化）。
        if news_items:
            composite = (
                news_score * Decimal("0.30")
                + deriv_score * Decimal("0.50")
                + fng_score * Decimal("0.20")
            )
        else:
            composite = (deriv_score * Decimal("0.50") + fng_score * Decimal("0.20")) / Decimal(
                "0.70"
            )
        composite = max(Decimal("-1"), min(Decimal("1"), composite)).quantize(Decimal("0.0001"))
        label = label_from_score(composite)

        prev_snap = await self._intel.latest_snapshot(symbol)
        has_high_impact_news = any(int(item.get("importance") or 0) >= 4 for item in top_events)
        if has_high_impact_news:
            narrative, fingerprint, _ = await self._narrative.generate_if_dirty(
                symbol=symbol,
                top_events=top_events,
                derivatives=deriv_summary,
                fng_value=fng_value,
                previous_fingerprint=(
                    str(prev_snap.get("data_fingerprint") or "") if prev_snap else ""
                ),
                previous_narrative=str(prev_snap.get("narrative") or "") if prev_snap else "",
            )
        else:
            # 无高重要度突发事件时沿用上次叙事，避免衍生品/F&G 轻微波动频繁触发 LLM。
            narrative = str(prev_snap.get("narrative") or "") if prev_snap else ""
            fingerprint = str(prev_snap.get("data_fingerprint") or "") if prev_snap else ""

        components = {
            "news_score": str(clean_decimal(news_score)),
            "derivatives_score": str(clean_decimal(deriv_score)),
            "fng": fng_value,
            "funding_rate": deriv_summary.get("funding_rate"),
            "elite_account_ls": deriv_summary.get("elite_account_ls"),
            "elite_position_ls": deriv_summary.get("elite_position_ls"),
        }
        top_event_ids = [str(item["item_id"]) for item in top_events]
        freshness_dict = dict(freshness or {})

        await self._intel.save_snapshot(
            symbol=symbol,
            window_end_ms=ts,
            composite_score=composite,
            label=label,
            narrative=narrative,
            data_fingerprint=fingerprint,
            components=components,
            top_event_ids=top_event_ids,
            freshness=freshness_dict,
        )
        return {
            "symbol": symbol,
            "window_end_ms": ts,
            "composite_score": str(clean_decimal(composite)),
            "label": label,
            "narrative": narrative,
            "components": components,
            "top_events": top_events,
            "freshness": freshness_dict,
        }


def _weighted_news_score(items: Sequence[Mapping[str, Any]], *, now_ms: int) -> Decimal:
    if not items:
        return Decimal("0")
    weighted_sum = 0.0
    total_weight = 0.0
    for item in items:
        imp = max(1, int(item.get("importance", 1)))
        pub_ms = int(item.get("published_at_ms") or now_ms)
        age_hours = max(0.0, (now_ms - pub_ms) / 3_600_000.0)
        w = imp * news_time_decay_weight(age_hours)
        score = float(item.get("sentiment") or 0.0)
        weighted_sum += score * w
        total_weight += w
    if total_weight <= 0:
        return Decimal("0")
    val = max(-1.0, min(1.0, weighted_sum / total_weight))
    return Decimal(str(round(val, 4)))


def _derivatives_sentiment_score(summary: Mapping[str, Any]) -> Decimal:
    """根据资金费率与精英多空比估算衍生品情绪分 [-1, 1]。"""
    parts: list[Decimal] = []
    raw_fr = summary.get("funding_rate")
    if raw_fr is not None:
        # 典型资金费率 +/- 0.001 (0.1%) 映射到 +/- 1.0。
        fr_norm = max(Decimal("-1"), min(Decimal("1"), Decimal(str(raw_fr)) / Decimal("0.001")))
        parts.append(fr_norm)
    raw_ls = summary.get("elite_account_ls")
    if raw_ls is not None:
        # 多空买方占比 0.5 为中性，0.7 偏多，0.3 偏空。
        ls_norm = max(
            Decimal("-1"),
            min(Decimal("1"), (Decimal(str(raw_ls)) - Decimal("0.5")) * Decimal("4")),
        )
        parts.append(ls_norm)
    if not parts:
        return Decimal("0")
    return (sum(parts, Decimal("0")) / Decimal(len(parts))).quantize(Decimal("0.0001"))


__all__ = ["SentimentAggregator", "news_time_decay_weight"]
