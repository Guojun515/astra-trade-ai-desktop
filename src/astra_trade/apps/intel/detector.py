"""舆情与衍生品异动检测器：满足条件时唤醒 Agent Runtime。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

import httpx
import structlog

from astra_trade.libs.common.ipc.health import TOKEN_HEADER
from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.storage.intel.repositories import IntelRepository

logger = structlog.get_logger(__name__)


class AnomalyDetector:
    """检测高重要度新闻与衍生品异动，带本地冷却并通过 ``POST /api/trigger`` 唤醒 Agent。"""

    def __init__(
        self,
        intel_repository: IntelRepository,
        *,
        agent_url: str,
        token: str,
        min_importance: int = 4,
        funding_rate_threshold: Decimal = Decimal("0.0008"),
        cooldown_seconds: float = 600.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """初始化异动检测器。"""
        self._repo = intel_repository
        self._agent_url = agent_url.rstrip("/")
        self._token = token
        self._min_importance = max(1, min(5, int(min_importance)))
        self._funding_threshold = abs(funding_rate_threshold)
        self._cooldown_ms = max(0, int(cooldown_seconds * 1000))
        self._client = client
        self._last_trigger_ms: dict[str, int] = {}

    async def evaluate_and_trigger(
        self,
        *,
        watched_symbols: Sequence[str],
        new_items: Sequence[Mapping[str, Any]] = (),
        derivatives_by_symbol: Mapping[str, Mapping[str, Any]] | None = None,
        now_ms: int | None = None,
    ) -> bool:
        """评估新入库事件与衍生品指标，若命中异常则向 Agent 发送唤醒请求。"""
        ts = now_ms if now_ms is not None else utc_now_ms()
        watched = {s.strip().upper() for s in watched_symbols if s.strip()}
        hit_symbols: list[str] = []
        event_ids: list[str] = []
        reasons: list[str] = []

        for item in new_items:
            imp = int(item.get("importance") or 0)
            if imp < self._min_importance:
                continue
            item_syms = {str(s).upper() for s in (item.get("symbols") or [])}
            overlap = sorted(watched & item_syms) if watched and item_syms else sorted(watched)
            if not overlap:
                continue
            event_ids.append(str(item.get("item_id") or ""))
            for s in overlap:
                if s not in hit_symbols:
                    hit_symbols.append(s)
            reasons.append(f"high_importance_news(imp={imp})")

        for sym, deriv in (derivatives_by_symbol or {}).items():
            raw_fr = deriv.get("funding_rate")
            if raw_fr is not None and abs(Decimal(str(raw_fr))) >= self._funding_threshold:
                if sym not in hit_symbols:
                    hit_symbols.append(sym)
                reasons.append(f"extreme_funding_rate({sym}={raw_fr})")

        if not hit_symbols:
            return False

        # 本地冷却检查。
        active_symbols = [
            sym
            for sym in hit_symbols
            if ts - self._last_trigger_ms.get(sym, -self._cooldown_ms - 1) >= self._cooldown_ms
        ]
        if not active_symbols:
            return False

        payload = {
            "reason": "sentiment_event",
            "symbols": active_symbols,
            "priority": 2,
            "payload": {
                "event_ids": [eid for eid in event_ids if eid],
                "details": reasons[:5],
            },
        }
        accepted = False
        merged = False
        reject_reason = ""
        url = f"{self._agent_url}/api/trigger"
        try:
            if self._client is not None:
                resp = await self._client.post(
                    url,
                    json=payload,
                    headers={TOKEN_HEADER: self._token},
                    timeout=3.0,
                )
            else:
                async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
                    resp = await client.post(
                        url,
                        json=payload,
                        headers={TOKEN_HEADER: self._token},
                    )
            if resp.status_code < 400:
                data = resp.json()
                accepted = bool(data.get("accepted"))
                merged = bool(data.get("merged"))
                reject_reason = str(data.get("reject_reason") or "")
            else:
                reject_reason = f"http_{resp.status_code}"
        except Exception as exc:
            reject_reason = str(exc)
            logger.warning("intel.agent_trigger_failed", error=reject_reason)

        if accepted:
            for sym in active_symbols:
                self._last_trigger_ms[sym] = ts

        await self._repo.add_trigger_log(
            reason="sentiment_event",
            symbols=active_symbols,
            event_ids=[eid for eid in event_ids if eid],
            accepted=accepted,
            merged=merged,
            reject_reason=reject_reason,
        )
        return accepted


__all__ = ["AnomalyDetector"]
