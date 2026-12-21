"""舆情与衍生品能力模块定义（供 Agent Runtime 挂载）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from astra_trade.apps.agent.capabilities.base import AiTaskSpec, Capability, ContextProvider
from astra_trade.libs.common.config.settings import Settings
from astra_trade.libs.common.ipc.health import TOKEN_HEADER
from astra_trade.libs.common.services import ServiceCatalog
from astra_trade.libs.common.time import utc_now_ms


def _compact_event(ev: dict[str, Any], now_ms: int) -> dict[str, Any]:
    """裁剪单条新闻事件并附带发布时间与距今小时数，便于模型识别旧闻。"""
    item: dict[str, Any] = {
        "id": ev.get("item_id"),
        "summary": ev.get("ai_summary") or ev.get("title"),
        "importance": ev.get("importance"),
        "sentiment": ev.get("sentiment"),
    }
    raw_pub = ev.get("published_at_ms")
    if isinstance(raw_pub, (int, float)) and raw_pub > 0:
        pub_ms = int(raw_pub)
        item["published_at"] = datetime.fromtimestamp(pub_ms / 1000.0, tz=UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        item["age_hours"] = round(max(0.0, (now_ms - pub_ms) / 3_600_000.0), 1)
    return item


def build_sentiment_capability(settings: Settings, token: str) -> Capability:
    """构建舆情能力模块，启用 ``intel_enabled`` 时向 Agent 注入上下文与任务定义。"""
    catalog = ServiceCatalog(settings)

    async def fetch_sentiment_context(symbols: list[str]) -> dict[str, Any] | None:
        if not symbols:
            return None
        intel_url = catalog.url_for("intel", "/api/snapshot")
        query = ",".join(symbols)
        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            resp = await client.get(
                intel_url,
                params={"symbols": query},
                headers={TOKEN_HEADER: token},
            )
            resp.raise_for_status()
            payload = resp.json()
        raw_items = payload.get("items") or {}
        now_ms = utc_now_ms()
        compact: dict[str, Any] = {}
        for sym, snap in raw_items.items():
            if not isinstance(snap, dict):
                continue
            comp = snap.get("components") or {}
            compact[sym] = {
                "composite_score": snap.get("composite_score", "0"),
                "label": snap.get("label", "中性"),
                "narrative": str(snap.get("narrative") or "")[:240],
                "funding_rate": comp.get("funding_rate"),
                "elite_account_ls": comp.get("elite_account_ls"),
                "fng": comp.get("fng"),
                "top_events": [
                    _compact_event(ev, now_ms)
                    for ev in (snap.get("top_events") or [])[:3]
                    if isinstance(ev, dict)
                ],
                "freshness": snap.get("freshness") or {},
            }
        return compact or None

    return Capability(
        name="sentiment",
        service="intel",
        context_providers=(
            ContextProvider(
                name="sentiment",
                fetch=fetch_sentiment_context,
                timeout_seconds=2.0,
                optional=True,
            ),
        ),
        ai_tasks=(AiTaskSpec(code="sentiment_analysis", label="舆情打标与总结"),),
        trigger_reasons=("sentiment_event",),
        enabled_when=lambda cfg: cfg.intel_enabled,
    )


__all__ = ["build_sentiment_capability"]
