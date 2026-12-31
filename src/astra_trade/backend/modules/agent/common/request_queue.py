"""统一分析请求队列：合并多源触发、同币种冷却与每日配额控制。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import structlog

from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class AnalysisRequest:
    """一次分析调度请求。"""

    reason: str = "scheduled"
    symbols: tuple[str, ...] = ()
    priority: int = 10  # 数值越小优先级越高（例如 1=反向研判/重大事件，10=定时轮询）
    payload: dict[str, Any] = field(default_factory=dict)
    created_at_ms: int = field(default_factory=utc_now_ms)


@dataclass(frozen=True, slots=True)
class TriggerSubmitResult:
    """投递分析请求的受理结果。"""

    accepted: bool
    merged: bool = False
    reject_reason: str = ""


class AnalysisRequestQueue:
    """线程/协程安全的统一分析请求队列（支持同币种冷却、运行期合并与每日上限）。"""

    def __init__(
        self,
        *,
        symbol_cooldown_seconds: float = 600.0,
        daily_external_limit: int = 50,
    ) -> None:
        """初始化队列策略。

        Args:
            symbol_cooldown_seconds: 外部事件触发同一币种的冷却秒数。
            daily_external_limit: 每日外部事件触发的全局次数上限。
        """
        self._cooldown_ms = max(0, int(symbol_cooldown_seconds * 1000))
        self._daily_limit = max(0, daily_external_limit)
        self._pending: AnalysisRequest | None = None
        self._wakeup = asyncio.Event()
        self._last_symbol_trigger_ms: dict[str, int] = {}
        self._daily_date: str = ""
        self._daily_count: int = 0

    def _today_key(self, now_ms: int) -> str:
        """按 UTC 日期生成每日配额桶键。"""
        return datetime.fromtimestamp(now_ms / 1000.0, tz=UTC).strftime("%Y-%m-%d")

    def submit(
        self,
        request: AnalysisRequest,
        *,
        enforce_limits: bool = True,
        now_ms: int | None = None,
    ) -> TriggerSubmitResult:
        """提交一次分析请求，必要时与队列中未执行的请求合并。"""
        ts = now_ms if now_ms is not None else utc_now_ms()
        if enforce_limits:
            day = self._today_key(ts)
            if day != self._daily_date:
                self._daily_date = day
                self._daily_count = 0
            if self._daily_limit > 0 and self._daily_count >= self._daily_limit:
                return TriggerSubmitResult(
                    accepted=False,
                    reject_reason=f"已达到每日外部触发上限 ({self._daily_limit})",
                )
            if request.symbols and self._cooldown_ms > 0:
                cooling = [
                    sym
                    for sym in request.symbols
                    if ts - self._last_symbol_trigger_ms.get(sym, -self._cooldown_ms - 1)
                    < self._cooldown_ms
                ]
                if len(cooling) == len(request.symbols):
                    return TriggerSubmitResult(
                        accepted=False,
                        reject_reason=f"币种处于触发冷却中: {', '.join(cooling)}",
                    )
            self._daily_count += 1
            for sym in request.symbols:
                self._last_symbol_trigger_ms[sym] = ts

        def _candidate_map(req: AnalysisRequest) -> dict[str, dict[str, Any]]:
            existing = req.payload.get("candidates_by_symbol")
            if isinstance(existing, dict):
                return {
                    str(k).strip().upper(): dict(v)
                    for k, v in existing.items()
                    if isinstance(v, dict)
                }
            if len(req.symbols) == 1 and req.payload.get("signal_id"):
                sym = str(req.symbols[0]).strip().upper()
                if sym:
                    return {
                        sym: {k: v for k, v in req.payload.items() if k != "candidates_by_symbol"}
                    }
            return {}

        merged = False
        if self._pending is None:
            cand_map = _candidate_map(request)
            if cand_map and "candidates_by_symbol" not in request.payload:
                self._pending = AnalysisRequest(
                    reason=request.reason,
                    symbols=request.symbols,
                    priority=request.priority,
                    payload={**request.payload, "candidates_by_symbol": cand_map},
                    created_at_ms=request.created_at_ms,
                )
            else:
                self._pending = request
        else:
            merged = True
            prev = self._pending
            merged_symbols = tuple(dict.fromkeys([*prev.symbols, *request.symbols]))
            merged_payload = {**prev.payload, **request.payload}
            prev_cand_map = _candidate_map(prev)
            new_cand_map = _candidate_map(request)
            for sym, new_meta in new_cand_map.items():
                old_meta = prev_cand_map.get(sym)
                old_id = old_meta.get("signal_id") if old_meta else None
                new_id = new_meta.get("signal_id")
                if old_id and new_id and old_id != new_id:
                    logger.warning(
                        "agent.queue_candidate_overwritten",
                        symbol=sym,
                        old_signal_id=old_id,
                        new_signal_id=new_id,
                    )
            cand_map = {**prev_cand_map, **new_cand_map}
            if cand_map:
                merged_payload["candidates_by_symbol"] = cand_map
            merged_reason = request.reason if request.priority <= prev.priority else prev.reason
            self._pending = AnalysisRequest(
                reason=merged_reason,
                symbols=merged_symbols,
                priority=min(prev.priority, request.priority),
                payload=merged_payload,
                created_at_ms=min(prev.created_at_ms, request.created_at_ms),
            )
        self._wakeup.set()
        return TriggerSubmitResult(accepted=True, merged=merged)

    def has_pending(self) -> bool:
        """当前是否有待处理的分析请求。"""
        return self._pending is not None

    def pop_pending(self) -> AnalysisRequest | None:
        """取出并清空当前合并后的待处理请求。"""
        req = self._pending
        self._pending = None
        self._wakeup.clear()
        return req

    async def wait_for_trigger(self, timeout: float | None = None) -> bool:
        """等待新请求唤醒；超时返回 False。"""
        if self._pending is not None:
            return True
        try:
            await asyncio.wait_for(self._wakeup.wait(), timeout=timeout)
            return True
        except TimeoutError:
            return False


__all__ = ["AnalysisRequest", "AnalysisRequestQueue", "TriggerSubmitResult"]
