"""行情查询服务：批量行情、单合约行情、K 线与衍生品查询的进程内实现。"""

from __future__ import annotations

import asyncio
import gc
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from astra_trade.backend.modules.market.common import TTLCache
from astra_trade.common.domain.kline_session import (
    compute_session_change_pct,
    day_bucket_open_ms,
    normalize_kline_session_mode,
    session_offset_ms,
)
from astra_trade.common.utils.time import utc_now_ms

# 行情缓存有效期（秒）：UI 定时刷新频率远高于数据变化速度，
# 缓存可避免同一份行情被反复打到交易所。
_TICKER_TTL_SECONDS = 3.0
_KLINE_TTL_SECONDS = {"15m": 5.0, "1h": 10.0, "4h": 20.0, "1d": 30.0}
_DEFAULT_KLINE_TTL_SECONDS = 10.0
_TICKERS_CACHE_KEY = "tickers:all"


class MarketDataError(RuntimeError):
    """行情数据获取失败（由 API 层转换为 502）。"""


@dataclass
class MarketQueryState:
    """绑定到交易运行时的行情查询缓存状态。"""

    market_cache: TTLCache = field(default_factory=TTLCache)
    day_open_cache: dict[tuple[str, str, int], Decimal] = field(default_factory=dict)
    day_open_retry_after: dict[tuple[str, str, int], float] = field(default_factory=dict)
    day_open_inflight: set[tuple[str, str, int]] = field(default_factory=set)
    day_open_tasks: set[asyncio.Task[Any]] = field(default_factory=set)


def market_query_state(runtime: Any) -> MarketQueryState:
    """读取或初始化运行时挂载的行情查询缓存。"""
    state = getattr(runtime, "_market_query_state", None)
    if not isinstance(state, MarketQueryState):
        state = MarketQueryState()
        runtime._market_query_state = state
    return state


async def load_all_tickers(market_source: Any) -> dict[str, dict[str, Any]]:
    """加载指定账户的行情快照；行情实现不支持批量时返回空。"""
    batch = getattr(market_source, "tickers", None)
    if batch is None:
        return {}
    items = await batch()
    return {str(code): dict(value) for code, value in items.items()}


def current_session_mode(runtime: Any) -> str:
    """读取运行时当前 K 线与涨跌幅基准模式。"""
    return normalize_kline_session_mode(getattr(runtime, "kline_session_mode", "utc_8")).value


async def _resolve_day_open(
    runtime: Any,
    symbol: str,
    *,
    mode: str,
    account: str | None = None,
) -> Decimal | None:
    """读取当日开盘价（按交易日划分基准），带超时与失败冷却避免反复打爆 REST。"""
    if mode == "rolling_24h":
        return None
    state = market_query_state(runtime)
    offset_ms = session_offset_ms(mode)
    bucket_ms = day_bucket_open_ms(utc_now_ms(), offset_ms)
    cache_key = (symbol.upper(), mode, bucket_ms)
    if cache_key in state.day_open_cache:
        return state.day_open_cache[cache_key]
    now_mono = time.monotonic()
    if state.day_open_retry_after.get(cache_key, 0.0) > now_mono:
        return None
    service = runtime.account_service_for(account)
    try:
        items = await asyncio.wait_for(service.get_kline(symbol, "1d", 3), timeout=2.0)
        for bar in reversed(list(items or [])):
            if not isinstance(bar, dict):
                continue
            if int(bar.get("open_time_ms") or 0) == bucket_ms and bar.get("open") is not None:
                val = Decimal(str(bar["open"]))
                state.day_open_cache[cache_key] = val
                state.day_open_retry_after.pop(cache_key, None)
                return val
    except Exception:
        state.day_open_retry_after[cache_key] = now_mono + 60.0
        return None
    state.day_open_retry_after[cache_key] = now_mono + 60.0
    return None


def _schedule_day_open_warmup(
    runtime: Any,
    symbol: str,
    *,
    mode: str,
    account: str | None = None,
) -> None:
    """后台异步预热当日开盘价缓存，避免阻塞 ``/api/market/tickers`` 列表返回。"""
    state = market_query_state(runtime)
    offset_ms = session_offset_ms(mode)
    bucket_ms = day_bucket_open_ms(utc_now_ms(), offset_ms)
    cache_key = (symbol.upper(), mode, bucket_ms)
    if cache_key in state.day_open_cache or cache_key in state.day_open_inflight:
        return
    if state.day_open_retry_after.get(cache_key, 0.0) > time.monotonic():
        return
    state.day_open_inflight.add(cache_key)

    async def _runner() -> None:
        try:
            await _resolve_day_open(runtime, symbol, mode=mode, account=account)
        finally:
            state.day_open_inflight.discard(cache_key)

    try:
        task = asyncio.create_task(_runner(), name=f"day-open-{symbol.upper()}")
    except RuntimeError:
        state.day_open_inflight.discard(cache_key)
        return
    state.day_open_tasks.add(task)
    task.add_done_callback(state.day_open_tasks.discard)


async def _apply_session_change(
    runtime: Any,
    symbol: str,
    ticker: dict[str, Any],
    *,
    account: str | None = None,
    warm_only: bool = False,
) -> dict[str, Any]:
    """按交易日基准改写 ticker 的当日涨跌幅与开盘价。"""
    mode = current_session_mode(runtime)
    if mode == "rolling_24h":
        return ticker
    state = market_query_state(runtime)
    offset_ms = session_offset_ms(mode)
    bucket_ms = day_bucket_open_ms(utc_now_ms(), offset_ms)
    cache_key = (symbol.upper(), mode, bucket_ms)
    if cache_key in state.day_open_cache:
        day_open: Decimal | None = state.day_open_cache[cache_key]
    elif warm_only:
        _schedule_day_open_warmup(runtime, symbol, mode=mode, account=account)
        return ticker
    else:
        day_open = await _resolve_day_open(runtime, symbol, mode=mode, account=account)
    updated = dict(ticker)
    if day_open is not None:
        updated["day_open"] = str(day_open)
        pct = compute_session_change_pct(
            updated.get("last_price"),
            mode=mode,
            ticker_change_24h=updated.get("change_percent_24h"),
            day_open=day_open,
        )
        if pct is not None:
            updated["change_percent_24h"] = pct
    return updated


async def market_tickers(
    runtime: Any,
    *,
    wanted: Sequence[str],
    account: str | None = None,
) -> dict[str, dict[str, Any]]:
    """批量行情快照；优先读取行情总线，缺失项回退 REST 并在 TTL 内缓存。"""
    state = market_query_state(runtime)
    source = runtime.account(account).market if account else runtime.market
    snapshot: dict[str, dict[str, Any]] = {}
    # 行情总线是全局公共流，不区分账户，仅未指定账户时可用。
    hub = getattr(runtime, "market_hub", None) if not account else None
    if hub is not None:
        snapshot = dict(hub.snapshot_tickers(list(wanted)))
    missing = [code for code in wanted if code not in snapshot]
    if missing:
        try:
            loaded = await state.market_cache.get_or_load(
                f"{_TICKERS_CACHE_KEY}:{account or 'primary'}",
                lambda: load_all_tickers(source),
                _TICKER_TTL_SECONDS,
            )
        except Exception as exc:
            if not snapshot:
                raise MarketDataError(f"行情获取失败: {exc}") from exc
            loaded = {}
        snapshot.update({code: loaded[code] for code in missing if code in loaded})
    mode = current_session_mode(runtime)
    if mode != "rolling_24h" and snapshot:
        enriched = await asyncio.gather(
            *(
                _apply_session_change(runtime, code, data, account=account, warm_only=True)
                for code, data in snapshot.items()
            )
        )
        snapshot = {code: item for code, item in zip(snapshot.keys(), enriched, strict=True)}
    return snapshot


async def market_derivatives(
    runtime: Any,
    *,
    symbol: str,
    metric: str | None,
    limit: int,
) -> dict[str, Any]:
    """查询衍生品情绪汇总与可选指标历史序列。"""
    exchange_id = runtime.primary.config.exchange_id
    repository = runtime.derivative_repository
    summary = await repository.summarize_symbol(symbol, exchange_id=exchange_id)
    if metric:
        series = await repository.list_series(symbol, metric, exchange_id=exchange_id, limit=limit)
        return {"summary": summary, "series": series}
    return {"summary": summary}


async def market_contract(
    runtime: Any,
    *,
    symbol: str,
    account: str | None = None,
) -> dict[str, Any]:
    """返回交易所合约规格。"""
    try:
        result = await runtime.account(account).market.contract_info(symbol)
    except KeyError:
        raise
    except Exception as exc:
        raise MarketDataError(f"合约规则获取失败: {exc}") from exc
    return dict(result)


async def market_data(
    runtime: Any,
    *,
    symbol: str,
    timeframe: str,
    limit: int,
    account: str | None = None,
) -> dict[str, Any]:
    """行情与 K 线：按账户取数，两者并行并走 TTL 缓存。"""
    state = market_query_state(runtime)
    service = runtime.account_service_for(account)
    scope = account or "primary"
    mode = current_session_mode(runtime)
    try:
        # 行情与 K 线互不依赖，并行拉取；两者都走 TTL 缓存，
        # 避免 UI 定时刷新把同一份数据反复打到交易所。
        ticker, klines = await asyncio.gather(
            state.market_cache.get_or_load(
                f"ticker:{scope}:{symbol}",
                lambda: service.get_market_data(symbol),
                _TICKER_TTL_SECONDS,
            ),
            state.market_cache.get_or_load(
                f"kline:{scope}:{symbol}:{timeframe}:{limit}:{mode}",
                lambda: service.get_kline(symbol, timeframe, limit),
                _KLINE_TTL_SECONDS.get(timeframe, _DEFAULT_KLINE_TTL_SECONDS),
            ),
        )
        ticker = await _apply_session_change(runtime, symbol, dict(ticker), account=account)
    except Exception as exc:
        raise MarketDataError(f"行情获取失败: {exc}") from exc
    return {"ticker": ticker, "klines": klines}


def set_kline_session_mode(runtime: Any, mode: str) -> str:
    """更新运行时 K 线基准模式并清空行情查询缓存。"""
    normalized = normalize_kline_session_mode(mode).value
    runtime.kline_session_mode = normalized
    state = market_query_state(runtime)
    state.market_cache.clear()
    state.day_open_cache.clear()
    return normalized


def _collect_garbage() -> None:
    """在后台线程执行全量 GC，避免清理操作阻塞事件循环。"""
    for _ in range(2):
        gc.collect()


async def cleanup_market_state(runtime: Any, *, deep: bool = False) -> dict[str, Any]:
    """清理行情残留快照、过期缓存与落库节流表，并触发内存回收。

    退订只减引用计数，切过的交易对快照会一直留在状态表里；
    TTL 缓存也只在同键覆写时顺带淘汰。这里按引用清残留，
    默认不动仍在订阅的品种（``deep`` 为真时连订阅品种一起清）。

    Returns:
        各类型被清理的条目数与深清理标志。
    """
    from astra_trade.backend.infra.db import shrink_memory

    details: dict[str, Any] = {}
    hub = getattr(runtime, "market_hub", None)
    if hub is not None:
        details["market_snapshots"] = hub.clear_snapshots(deep=deep)
    state = getattr(runtime, "_market_query_state", None)
    details["expired_cache"] = (
        state.market_cache.purge_expired() if isinstance(state, MarketQueryState) else 0
    )
    # 落库节流表按 (symbol, timeframe) 累积，切换品种后同样会残留。
    reset = getattr(getattr(runtime, "kline_store", None), "reset_throttle", None)
    if reset is not None:
        reset()
    # GC 会遍历全部对象，放进线程池避免阻塞交易/行情事件循环。
    await asyncio.to_thread(_collect_garbage)
    await shrink_memory()
    return {"deep": deep, **details}


__all__ = [
    "MarketDataError",
    "MarketQueryState",
    "cleanup_market_state",
    "current_session_mode",
    "load_all_tickers",
    "market_contract",
    "market_data",
    "market_derivatives",
    "market_query_state",
    "market_tickers",
    "set_kline_session_mode",
]
