"""周期收盘驱动的扫盘调度器（BarCloseScheduler）。

支持按 ``ScanProfile`` 及单币种覆盖（``symbol_overrides``）自适应计算下一个
K 线闭合边界（日内 15m / 波段 1h / 中长线 4h / 自定义），并在收盘延迟后触发扫描。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from typing import Any

import structlog

from astra_trade.backend.modules.agent.auto.job.outcome_tracker import OutcomeTracker
from astra_trade.backend.modules.agent.auto.job.setup_scanner import (
    ScanSymbolResult,
    SetupScanner,
    resolve_symbol_profile,
)
from astra_trade.backend.modules.agent.common import AnalysisRequest
from astra_trade.backend.modules.agent.repository import SignalRepository
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)


def next_bar_close_ms(
    now_ms: int,
    step_ms: int,
    delay_ms: int = 2_000,
    offset_ms: int = 0,
) -> int:
    """计算 ``now_ms`` 之后最近的下一个周期闭合触发时刻（含闭合落定延迟与时区偏移）。"""
    delay = max(0, delay_ms)
    aligned_now = now_ms + offset_ms
    current_trigger = (aligned_now // step_ms) * step_ms - offset_ms + delay
    if now_ms < current_trigger:
        return current_trigger
    return ((aligned_now // step_ms) + 1) * step_ms - offset_ms + delay


def due_symbols_at(
    now_ms: int,
    symbol_profiles: Mapping[str, tuple[int, int] | tuple[int, int, int]],
    last_scanned_boundary: Mapping[str, int],
) -> list[str]:
    """返回在 ``now_ms`` 时刻已越过闭合延迟且尚未扫描过的币种列表。"""
    due: list[str] = []
    for sym, spec in symbol_profiles.items():
        step_ms, delay_ms = spec[0], spec[1]
        offset_ms = spec[2] if len(spec) > 2 else 0
        latest_boundary = ((now_ms + offset_ms) // step_ms) * step_ms - offset_ms
        if latest_boundary <= 0:
            continue
        if (
            now_ms >= latest_boundary + delay_ms
            and last_scanned_boundary.get(sym, 0) < latest_boundary
        ):
            due.append(sym)
    return due


class BarCloseScheduler:
    """按 K 线收盘事件驱动 ``SetupScanner`` 与 ``OutcomeTracker`` 的后台调度器。"""

    def __init__(
        self,
        *,
        scanner: SetupScanner,
        signal_repository: SignalRepository,
        outcome_tracker: OutcomeTracker | None = None,
        symbols_provider: Callable[[], Sequence[str]],
        scope_provider: Callable[[], Awaitable[Mapping[str, Any]]],
        on_candidate: Callable[[AnalysisRequest], Any] | None = None,
        on_scan_complete: Callable[[list[ScanSymbolResult], str, str], Awaitable[None]]
        | None = None,
    ) -> None:
        """绑定扫描器、仓储、结果追踪器与候选/扫描完成回调。"""
        self._scanner = scanner
        self._repo = signal_repository
        self._outcome = outcome_tracker
        self._symbols_provider = symbols_provider
        self._scope_provider = scope_provider
        self._on_candidate = on_candidate
        self._on_scan_complete = on_scan_complete
        self._stop_event = asyncio.Event()
        self._bar_wake_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._last_boundary: dict[str, int] = {}
        self._active_symbols: tuple[str, ...] = ()

    @staticmethod
    def _normalize_symbols(raw: Sequence[Any]) -> list[str]:
        """规范化并去重币种列表。"""
        result: list[str] = []
        seen: set[str] = set()
        for item in raw:
            sym = str(item).strip().upper()
            if sym and sym not in seen:
                seen.add(sym)
                result.append(sym)
        return result

    def _resolve_symbols(self, setup_cfg: Mapping[str, Any]) -> list[str]:
        """优先读取账户级 ``setup_config.symbols``，为空时回退至默认 ``symbols_provider``。"""
        raw = setup_cfg.get("symbols")
        if isinstance(raw, (list, tuple)):
            acct_symbols = self._normalize_symbols(raw)
            if acct_symbols:
                self._active_symbols = tuple(acct_symbols)
                return acct_symbols
        fallback = self._normalize_symbols(self._symbols_provider())
        self._active_symbols = tuple(fallback)
        return fallback

    def notify_bar_closed(self, bar: Mapping[str, Any]) -> None:
        """接收 ``MarketStreamHub`` 的 K 线闭合事件并按币种/周期过滤后唤醒扫盘循环。"""
        sym = str(bar.get("symbol") or "").strip().upper()
        if not sym:
            return
        tf = str(bar.get("timeframe") or "").strip().lower()
        watched_source: Sequence[str] = (
            self._active_symbols if self._active_symbols else self._symbols_provider()
        )
        watched = {str(s).strip().upper() for s in watched_source if str(s).strip()}
        if watched and sym not in watched:
            return
        if tf:
            # 忽略 1min 等超短周期非触发收盘事件，避免无效空转；保留空 timeframe 兼容单测。
            allowed = {
                "1m",
                "1min",
                "5m",
                "5min",
                "15m",
                "15min",
                "30m",
                "30min",
                "1h",
                "60min",
                "4h",
                "4hour",
                "1d",
                "1day",
                "1w",
                "1week",
            }
            if tf not in allowed:
                return
        self._bar_wake_event.set()

    def start(self) -> None:
        """启动后台周期收盘扫描任务。"""
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        """停止后台扫描任务。"""
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def run_due_scan(self, *, now_ms: int | None = None) -> list[ScanSymbolResult]:
        """检查并扫描当前时刻所有已收盘的币种，必要时投递候选到 Agent 队列。"""
        ts = now_ms if now_ms is not None else utc_now_ms()
        with suppress(Exception):
            await self._repo.expire_stale_candidates(now_ms=ts)
        scope = await self._scope_provider()
        exchange_id = int(scope.get("exchange_id") or 0)
        account_id = int(scope.get("account_id") or 0)
        setup_cfg = await self._repo.get_setup_config(
            exchange_id=exchange_id, account_id=account_id
        )
        symbols = self._resolve_symbols(setup_cfg)
        if not symbols:
            return []
        mode = str(setup_cfg.get("mode") or "off").strip().lower()
        if mode != "live":
            return []

        profiles = {
            sym: (
                resolve_symbol_profile(sym, setup_cfg).trigger_step_ms,
                resolve_symbol_profile(sym, setup_cfg).bar_close_delay_seconds * 1000,
            )
            for sym in symbols
        }
        due = due_symbols_at(ts, profiles, self._last_boundary)
        if not due:
            return []

        results: list[ScanSymbolResult] = []
        for sym in due:
            step_ms, _ = profiles[sym]
            self._last_boundary[sym] = (ts // step_ms) * step_ms
            try:
                res = await self._scanner.scan_symbol(
                    sym, now_ms=ts, exchange_id=exchange_id, account_id=account_id
                )
            except Exception as exc:
                logger.warning("scheduler.scan_symbol_failed", symbol=sym, error=str(exc))
                continue
            results.append(res)
            if res.mode == "live" and res.winner is not None and self._on_candidate is not None:
                cand = res.winner
                self._on_candidate(
                    AnalysisRequest(
                        reason="setup_candidate",
                        symbols=(sym,),
                        priority=1,
                        payload={
                            "signal_id": cand.signal_id,
                            "setup_type": cand.setup_type,
                            "direction": cand.direction,
                            "regime": cand.regime.value,
                            "score": cand.score,
                        },
                    )
                )

        if self._outcome is not None:
            try:
                await self._outcome.run_once(now_ms=ts)
            except Exception as exc:
                logger.warning("scheduler.outcome_tracker_failed", error=str(exc))
        if results and self._on_scan_complete is not None:
            logger.info(
                "scheduler.scan_completed",
                source="bar_close",
                mode=mode,
                scanned=len(results),
                signals_created=sum(len(r.persisted_signal_ids) for r in results),
                candidates=sum(1 for r in results if r.winner is not None),
            )
            try:
                await self._on_scan_complete(results, "bar_close", mode)
            except Exception as exc:
                logger.warning("scheduler.scan_complete_callback_failed", error=str(exc))
        return results

    async def run_manual_scan(
        self,
        *,
        symbols: Sequence[str] | None = None,
        now_ms: int | None = None,
    ) -> list[ScanSymbolResult]:
        """立即手动扫描指定（或全部关注）币种，不等待下一个 K 线收盘边界。"""
        ts = now_ms if now_ms is not None else utc_now_ms()
        with suppress(Exception):
            await self._repo.expire_stale_candidates(now_ms=ts)
        scope = await self._scope_provider()
        exchange_id = int(scope.get("exchange_id") or 0)
        account_id = int(scope.get("account_id") or 0)
        setup_cfg = await self._repo.get_setup_config(
            exchange_id=exchange_id, account_id=account_id
        )
        targets = (
            self._normalize_symbols(symbols)
            if symbols is not None
            else self._resolve_symbols(setup_cfg)
        )
        if not targets:
            return []
        mode = str(setup_cfg.get("mode") or "off").strip().lower()
        if mode != "live":
            return []

        results: list[ScanSymbolResult] = []
        for sym in targets:
            try:
                res = await self._scanner.scan_symbol(
                    sym, now_ms=ts, exchange_id=exchange_id, account_id=account_id
                )
            except Exception as exc:
                logger.warning("scheduler.manual_scan_symbol_failed", symbol=sym, error=str(exc))
                continue
            results.append(res)
            if res.mode == "live" and res.winner is not None and self._on_candidate is not None:
                cand = res.winner
                self._on_candidate(
                    AnalysisRequest(
                        reason="setup_candidate",
                        symbols=(sym,),
                        priority=1,
                        payload={
                            "signal_id": cand.signal_id,
                            "setup_type": cand.setup_type,
                            "direction": cand.direction,
                            "regime": cand.regime.value,
                            "score": cand.score,
                        },
                    )
                )

        if self._outcome is not None:
            try:
                await self._outcome.run_once(now_ms=ts)
            except Exception as exc:
                logger.warning("scheduler.outcome_tracker_failed", error=str(exc))
        if results and self._on_scan_complete is not None:
            try:
                await self._on_scan_complete(results, "manual", mode)
            except Exception as exc:
                logger.warning("scheduler.scan_complete_callback_failed", error=str(exc))
        return results

    async def next_scan_ms(self) -> int | None:
        """返回下一次计划自动扫盘的 UTC 毫秒时间戳。"""
        ts = utc_now_ms()
        symbols = [str(s).strip().upper() for s in self._symbols_provider() if str(s).strip()]
        if not symbols:
            return None
        try:
            scope = await self._scope_provider()
            setup_cfg = await self._repo.get_setup_config(
                exchange_id=int(scope.get("exchange_id") or 0),
                account_id=int(scope.get("account_id") or 0),
            )
        except Exception:
            return None
        if str(setup_cfg.get("mode") or "off").strip().lower() != "live":
            return None
        next_times = [
            next_bar_close_ms(
                ts,
                resolve_symbol_profile(sym, setup_cfg).trigger_step_ms,
                resolve_symbol_profile(sym, setup_cfg).bar_close_delay_seconds * 1000,
            )
            for sym in symbols
        ]
        return min(next_times) if next_times else None

    async def next_sleep_seconds(self) -> float:
        """返回到下一次扫盘还需要等待的秒数（供受管 job 调度使用）。"""
        ts = utc_now_ms()
        earliest = await self.next_scan_ms()
        if earliest is None:
            return 60.0
        # 额外加 250ms 缓冲，避免 Windows 定时器提前几毫秒唤醒导致错过边界；上限 3s 兜底。
        return min(3.0, max(0.25, (earliest - ts) / 1000.0 + 0.25))

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            self._bar_wake_event.clear()
            try:
                await self.run_due_scan()
            except Exception:
                logger.exception("scheduler.unexpected_error")
            delay = await self.next_sleep_seconds()
            stop_wait = asyncio.create_task(self._stop_event.wait())
            wake_wait = asyncio.create_task(self._bar_wake_event.wait())
            try:
                done, pending = await asyncio.wait(
                    {stop_wait, wake_wait},
                    timeout=delay,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
                if stop_wait in done:
                    return
            except asyncio.CancelledError:
                for task in (stop_wait, wake_wait):
                    task.cancel()
                raise


__all__ = ["BarCloseScheduler", "due_symbols_at", "next_bar_close_ms"]
