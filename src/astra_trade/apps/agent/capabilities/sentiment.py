"""舆情与衍生品能力模块定义（供 Agent Runtime 挂载）。"""

from __future__ import annotations

from typing import Any

import httpx

from astra_trade.apps.agent.capabilities.base import AiTaskSpec, Capability, ContextProvider
from astra_trade.libs.common.config.settings import Settings
from astra_trade.libs.common.ipc.health import TOKEN_HEADER
from astra_trade.libs.common.services import ServiceCatalog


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
                    {
                        "id": ev.get("item_id"),
                        "summary": ev.get("ai_summary") or ev.get("title"),
                        "importance": ev.get("importance"),
                        "sentiment": ev.get("sentiment"),
                    }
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
