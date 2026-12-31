"""行情流总线：把 HTX 公共 WebSocket 推送聚合并扇出给内部订阅者。

职责：
- 持有一条公共 ``HtxWebSocketClient`` 连接，按引用计数管理订阅
  （ticker / kline / depth / trades），重连后自动恢复；
- 维护最新状态表（行情快照、盘口快照、逐笔成交环形窗口），
  供 REST 接口在 WebSocket 断线时回读或兜底；
- 按 ``flush_interval`` 聚合窗口把变更以低频大批次推给下游订阅者，
  避免高频推送（盘口约 10 条/秒、逐笔成交突发数十条/秒）逐条穿透多跳。
"""

from __future__ import annotations

import asyncio
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from decimal import Decimal, InvalidOperation
from functools import partial
from typing import Any

import structlog

from astra_trade.backend.modules.exchange.adapters import (
    HtxWebSocketClient,
    HtxWsMessage,
    normalize_kline_period,
)
from astra_trade.backend.modules.exchange.models.dto import MarketDepth, MarketTrade, Ticker
from astra_trade.backend.modules.market.common import period_ms
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

# 逐笔成交面板滚动窗口：超出后丢弃最旧记录。
TRADE_BUFFER_LIMIT = 50
# K 线滚动窗口根数（Java 版 MAX_BUFFER_CANDLES）。
KLINE_BUFFER_LIMIT = 120


class MarketStreamHub:
    """行情订阅总线：引用计数订阅 + 最新状态表 + 聚合扇出。"""

    def __init__(
        self,
        client_factory: Callable[[], HtxWebSocketClient] | None = None,
        *,
        flush_interval: float = 0.1,
        queue_size: int = 200,
    ) -> None:
        """创建行情总线。

        Args:
            client_factory: 公共 WebSocket 客户端工厂；默认按全局配置构建。
            flush_interval: 聚合窗口秒数，默认 100ms。
            queue_size: 每个下游订阅队列容量；满时丢弃最旧事件。
        """
        self._client_factory = client_factory or (lambda: HtxWebSocketClient(private=False))
        self._flush_interval = flush_interval
        self._queue_size = queue_size
        self._client: HtxWebSocketClient | None = None

        # 引用计数（谁都不再订阅时退订交易所主题）。
        self._ticker_refs: dict[str, int] = {}
        self._kline_refs: dict[tuple[str, str], int] = {}
        self._depth_refs: dict[str, int] = {}
        self._trade_refs: dict[str, int] = {}

        # 最新状态表（JSON 友好字典，REST 兜底与推送共用同一份）。
        self.tickers: dict[str, dict[str, Any]] = {}
        self.depths: dict[str, dict[str, Any]] = {}
        self.klines: dict[tuple[str, str], dict[str, Any]] = {}
        self.trades: dict[str, deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=TRADE_BUFFER_LIMIT)
        )
        # 每品种×周期的 K 线滚动窗口（Java 版 candleBuffers 等价物）。
        self.bars: dict[tuple[str, str], deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=KLINE_BUFFER_LIMIT)
        )

        # 聚合窗口内的脏状态。
        self._dirty_tickers: set[str] = set()
        self._dirty_klines: set[tuple[str, str]] = set()
        self._dirty_depths: set[str] = set()
        self._pending_trades: dict[str, list[dict[str, Any]]] = defaultdict(list)
        # 周期滚动时定型的旧 K 线（closed=True），随下一次冲洗发布并落库。
        self._closed_bars: list[dict[str, Any]] = []
        # 未收盘 K 线落库微批缓冲（1s 聚合刷写，降低高频写锁争抢）。
        self._sink_buffer: dict[tuple[str, str, int], dict[str, Any]] = {}
        self._last_sink_flush_monotonic: float = 0.0
        self._sink_flush_interval: float = 1.0
        # K 线闭合事件监听器（供 BarCloseScheduler 即时唤醒扫盘）。
        self._bar_closed_listeners: list[Callable[[dict[str, Any]], Any]] = []
        # ticker 更新事件监听器（供 StopLossMonitor 即时唤醒检查）。
        self._ticker_listeners: list[Callable[[str, dict[str, Any]], Any]] = []

        # 下游订阅队列与生命周期任务。
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._background_tasks: set[asyncio.Task[None]] = set()
        self._consume_task: asyncio.Task[None] | None = None
        self._flush_task: asyncio.Task[None] | None = None
        self._fallback_task: asyncio.Task[None] | None = None
        self._started = False
        self._closed = asyncio.Event()
        self.connected = False
        # K 线落库出口（Worker 注入 KlineStore.persist_bars）；None 时只广播不落库。
        self.kline_sink: Callable[[list[dict[str, Any]]], Awaitable[None]] | None = None
        # 行情新鲜度守卫（Worker 注入；ticker/kline/逐笔推送更新时间戳）。
        self.freshness: Any | None = None
        # REST ticker 兜底出口（Worker 注入公共 REST get_ticker）；
        # WS 静默时主动续期新鲜度，对齐 Java 版 tickLoop 双通道设计。
        self.ticker_fallback: Callable[[str], Awaitable[Ticker]] | None = None
        self._last_fallback_ms: dict[str, int] = {}

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def start(self) -> None:
        """标记总线可用；真正的交易所连接延迟到第一个订阅出现。

        无人订阅时保持零连接：既不占用资源，也避免与交易所之间
        出现长时间空转的连接。
        """
        self._started = True

    async def stop(self) -> None:
        """停止任务、刷写待落库 K 线并断开交易所连接。"""
        self._started = False
        self._closed.set()
        if self._client is not None:
            await self._client.stop()
        for task in (self._consume_task, self._flush_task, self._fallback_task):
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        self._consume_task = None
        self._flush_task = None
        self._fallback_task = None
        # 停机前强制冲洗剩余队列中的已收盘与形成中 K 线，防止丢失。
        self._flush_once(force_sink=True)
        pending = list(self._background_tasks)
        if pending:
            with suppress(TimeoutError):
                await asyncio.wait_for(
                    asyncio.gather(*pending, return_exceptions=True),
                    timeout=5.0,
                )
        self._background_tasks.clear()
        self._client = None
        self.connected = False

    @property
    def stale(self) -> bool:
        """交易所连接是否处于断开状态。"""
        return self._client is None or not self._client.connected

    # ------------------------------------------------------------------
    # 下游订阅
    # ------------------------------------------------------------------
    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        """注册一个下游订阅队列。"""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._queue_size)
        self._subscribers.add(queue)
        return queue

    def publish_agent_event(self, event: dict[str, Any]) -> None:
        """把 Agent 日志扇出给行情中继，不创建交易所订阅。"""
        self._publish({"channel": "agent", "data": event})

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """移除下游订阅队列。"""
        self._subscribers.discard(queue)

    def add_bar_closed_listener(self, callback: Callable[[dict[str, Any]], Any]) -> None:
        """注册 K 线闭合回调（接收已定型 ``closed=True`` 的 K 线字典）。"""
        if callback not in self._bar_closed_listeners:
            self._bar_closed_listeners.append(callback)

    def remove_bar_closed_listener(self, callback: Callable[[dict[str, Any]], Any]) -> None:
        """移除 K 线闭合回调。"""
        with suppress(ValueError):
            self._bar_closed_listeners.remove(callback)

    def add_ticker_listener(self, callback: Callable[[str, dict[str, Any]], Any]) -> None:
        """注册 ticker 实时更新回调（参数：``symbol, ticker_dict``）。"""
        if callback not in self._ticker_listeners:
            self._ticker_listeners.append(callback)

    def remove_ticker_listener(self, callback: Callable[[str, dict[str, Any]], Any]) -> None:
        """移除 ticker 实时更新回调。"""
        with suppress(ValueError):
            self._ticker_listeners.remove(callback)

    # ------------------------------------------------------------------
    # 引用计数订阅（由 Worker API 层透传 UI 兴趣）
    # ------------------------------------------------------------------
    async def add_tickers(self, symbols: Sequence[str]) -> None:
        """增加行情快照订阅。"""
        await self._ensure_running()
        for symbol in symbols:
            self._ticker_refs[symbol] = self._ticker_refs.get(symbol, 0) + 1
            if self._client is not None:
                await self._client.subscribe_ticker(symbol)

    async def refresh_tickers(self, symbols: Sequence[str]) -> None:
        """立即用 REST 刷新订阅品种，避免首次风控等待 WebSocket。"""
        fallback = self.ticker_fallback
        if fallback is None:
            return
        for symbol in symbols:
            try:
                ticker = await fallback(symbol)
            except Exception as exc:
                logger.debug("market_initial_refresh_failed", symbol=symbol, error=str(exc))
                continue
            self._store_ticker(ticker)
            self._last_fallback_ms[symbol] = utc_now_ms()

    async def remove_tickers(self, symbols: Sequence[str]) -> None:
        """减少行情快照订阅，引用归零即退订。"""
        for symbol in symbols:
            self._decrement(self._ticker_refs, symbol, partial(self._client_unsub_ticker, symbol))

    async def add_kline(self, symbol: str, period: str) -> None:
        """增加 K 线订阅；周期名归一化为 HTX 官方写法。"""
        await self._ensure_running()
        canonical = normalize_kline_period(period)
        key = (symbol, canonical)
        self._kline_refs[key] = self._kline_refs.get(key, 0) + 1
        if self._client is not None:
            await self._client.subscribe_kline(symbol, canonical)

    async def remove_kline(self, symbol: str, period: str) -> None:
        """减少 K 线订阅，引用归零即退订。"""
        key = (symbol, normalize_kline_period(period))
        self._decrement(
            self._kline_refs,
            key,
            partial(self._client_unsub_kline, symbol, key[1]),
        )

    async def add_depth(self, symbol: str) -> None:
        """增加盘口深度订阅。"""
        await self._ensure_running()
        self._depth_refs[symbol] = self._depth_refs.get(symbol, 0) + 1
        if self._client is not None:
            await self._client.subscribe_depth(symbol)

    async def remove_depth(self, symbol: str) -> None:
        """减少盘口深度订阅，引用归零即退订。"""
        self._decrement(self._depth_refs, symbol, partial(self._client_unsub_depth, symbol))

    async def add_trades(self, symbol: str) -> None:
        """增加逐笔成交订阅。"""
        await self._ensure_running()
        self._trade_refs[symbol] = self._trade_refs.get(symbol, 0) + 1
        if self._client is not None:
            await self._client.subscribe_trades(symbol)

    async def remove_trades(self, symbol: str) -> None:
        """减少逐笔成交订阅，引用归零即退订。"""
        self._decrement(self._trade_refs, symbol, partial(self._client_unsub_trades, symbol))

    # ------------------------------------------------------------------
    # REST 兜底读取
    # ------------------------------------------------------------------
    def clear_snapshots(self, *, deep: bool = False) -> int:
        """清理行情快照内存，返回移除的条目数。

        退订只减引用计数，不会删除状态表里的快照；切过的交易对会一直
        残留在 ``tickers / depths / klines / bars / trades`` 里。这里按引用
        清掉无人使用的残留，``deep`` 为真时连仍在订阅的品种一起清空。

        Args:
            deep: 是否连当前订阅的品种一起清空。默认为假，只清残留。

        Returns:
            被移除的快照条目数（不含被拆掉的子项）。
        """
        keep_tickers = set() if deep else set(self._ticker_refs)
        keep_symbols = (
            set()
            if deep
            else set(self._depth_refs)
            | set(self._trade_refs)
            | {symbol for symbol, _ in self._kline_refs}
        )
        keep_bars = set() if deep else set(self._kline_refs)

        removed = 0
        for symbol in list(self.tickers):
            if symbol in keep_tickers:
                continue
            self.tickers.pop(symbol, None)
            self._dirty_tickers.discard(symbol)
            removed += 1
        for symbol in list(self.depths):
            if symbol in keep_symbols:
                continue
            self.depths.pop(symbol, None)
            self._dirty_depths.discard(symbol)
            removed += 1
        for symbol in list(self.trades):
            if symbol in keep_symbols:
                continue
            self.trades.pop(symbol, None)
            self._pending_trades.pop(symbol, None)
            removed += 1
        for key in list(self.klines):
            if key in keep_bars:
                continue
            self.klines.pop(key, None)
            self._dirty_klines.discard(key)
            removed += 1
        for key in list(self.bars):
            if key in keep_bars:
                continue
            self.bars.pop(key, None)
            removed += 1
        return removed

    def snapshot_tickers(self, symbols: Sequence[str]) -> dict[str, dict[str, Any]]:
        """返回行情快照表中命中的部分。"""
        return {symbol: dict(self.tickers[symbol]) for symbol in symbols if symbol in self.tickers}

    def snapshot_klines(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, Any]]:
        """返回滚动窗口内最近 ``limit`` 根 K 线（断线兜底回读）。"""
        if limit <= 0:
            return []
        key = (symbol, normalize_kline_period(timeframe))
        buffer = self.bars.get(key)
        if not buffer:
            return []
        return [dict(bar) for bar in list(buffer)[-limit:]]

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------
    async def _consume_loop(self) -> None:
        """消费交易所推送并更新状态。"""
        client = self._client
        if client is None:
            return
        async for message in client.messages():
            if self._closed.is_set():
                return
            self._apply_message(message)

    async def _ensure_running(self) -> None:
        """确保消费与冲洗任务在运行；总线未启动时什么都不做。

        每个订阅方法在登记引用后调用这里：连接按需建立，
        首个订阅触发连接，后续订阅由客户端自动合并/重放。
        """
        if not self._started:
            return
        self._closed.clear()
        if self._client is None:
            self._client = self._client_factory()
        await self._client.start()
        if self._consume_task is None or self._consume_task.done():
            self._consume_task = asyncio.create_task(
                self._consume_loop(), name="market-hub-consume"
            )
        if self._flush_task is None or self._flush_task.done():
            self._flush_task = asyncio.create_task(self._flush_loop(), name="market-hub-flush")
        if self._fallback_task is None or self._fallback_task.done():
            self._fallback_task = asyncio.create_task(
                self._fallback_loop(), name="market-hub-fallback"
            )

    def _apply_message(self, message: HtxWsMessage) -> None:
        """把一条解析后的推送合并进状态表。"""
        if message.kind == "error":
            # 连接异常：标记断开并通知下游进入陈旧状态。
            if self._client is not None and not self._client.connected and self.connected:
                self.connected = False
                self._publish({"channel": "state", "connected": False})
            return
        if message.kind == "closed":
            if self.connected:
                self.connected = False
                self._publish({"channel": "state", "connected": False})
            return
        if self._client is not None and self._client.connected and not self.connected:
            self.connected = True
            self._publish({"channel": "state", "connected": True})

        if message.kind == "ticker" and message.ticker is not None:
            self._store_ticker(message.ticker)
        elif message.kind == "depth" and message.depth is not None:
            self._store_depth(message.depth)
        elif message.kind == "trade_detail":
            for trade in message.trades:
                self._store_trade(trade)
        elif message.kind == "kline" and message.kline is not None:
            self._store_kline(message.kline, message.channel)

    def _store_ticker(self, ticker: Ticker) -> None:
        """记录行情快照并标记脏。"""
        self.tickers[ticker.symbol] = {
            "symbol": ticker.symbol,
            "last_price": str(ticker.last_price),
            "change_percent_24h": str(ticker.change_percent_24h),
            "volume_24h": str(ticker.volume_24h),
            "timestamp_ms": ticker.timestamp_ms,
        }
        self._dirty_tickers.add(ticker.symbol)
        if self.freshness is not None:
            self.freshness.record_update(ticker.symbol, ticker.timestamp_ms)

    def _store_depth(self, depth: MarketDepth) -> None:
        """记录盘口快照并标记脏。"""
        self.depths[depth.symbol] = {
            "symbol": depth.symbol,
            "bids": [[str(level.price), str(level.volume)] for level in depth.bids],
            "asks": [[str(level.price), str(level.volume)] for level in depth.asks],
            "ts_ms": depth.ts_ms,
            "version": depth.version,
        }
        self._dirty_depths.add(depth.symbol)

    def _store_trade(self, trade: MarketTrade) -> None:
        """追加逐笔成交并标记待冲洗；同时驱动当前 K 线亚秒级更新。"""
        if self.freshness is not None:
            self.freshness.record_update(trade.symbol, utc_now_ms())
        self.trades[trade.symbol].append(
            {
                "symbol": trade.symbol,
                "price": str(trade.price),
                "volume": str(trade.volume),
                "contracts": str(trade.contracts),
                "direction": trade.direction,
                "trade_id": trade.trade_id,
                "ts_ms": trade.ts_ms,
            }
        )
        self._pending_trades[trade.symbol].append(self.trades[trade.symbol][-1])
        # 逐笔合成当前 K 线：所有已订阅该交易对周期的最后一根实时更新，
        # HTX kline 题材（约 1s）仅作为周期边界的权威校准。
        for symbol, period in list(self._kline_refs):
            if symbol == trade.symbol:
                self._update_live_bar(symbol, period, trade)

    def _store_kline(self, kline: Any, channel: str) -> None:
        """记录形成中的 K 线并标记脏。period 从频道名解析。"""
        parts = channel.split(".")
        # market.<contract_code>.kline.<period>
        if len(parts) < 4:
            return
        key = (parts[1], parts[3])
        self._finalize_previous(key, kline.open_time_ms)
        self._record_bar(
            key,
            {
                "symbol": parts[1],
                "timeframe": parts[3],
                "open_time_ms": kline.open_time_ms,
                "open": str(kline.open),
                "high": str(kline.high),
                "low": str(kline.low),
                "close": str(kline.close),
                "volume": str(kline.volume),
                "closed": kline.closed,
            },
        )
        if self.freshness is not None:
            self.freshness.record_update(key[0], utc_now_ms())

    def _update_live_bar(self, symbol: str, period: str, trade: MarketTrade) -> None:
        """用一笔成交实时合成/更新当前 K 线（亚秒级）。

        成交时间落在新的周期边界时开新 K 线；否则更新最后一根的
        收盘价、高低点与累计成交量。HTX kline 推送到达时会整体
        校准为交易所权威值。
        """
        width = period_ms(period)
        if width is None or trade.ts_ms <= 0:
            return
        key = (symbol, period)
        current = self.klines.get(key)
        open_time = trade.ts_ms - trade.ts_ms % width
        if current is None or open_time > current["open_time_ms"]:
            self._finalize_previous(key, open_time)
            self._record_bar(
                key,
                {
                    "symbol": symbol,
                    "timeframe": period,
                    "open_time_ms": open_time,
                    "open": str(trade.price),
                    "high": str(trade.price),
                    "low": str(trade.price),
                    "close": str(trade.price),
                    "volume": str(trade.volume),
                    "closed": False,
                },
            )
        else:
            try:
                high = max(Decimal(current["high"]), trade.price)
                low = min(Decimal(current["low"]), trade.price)
                volume = Decimal(current["volume"]) + trade.volume
            except (InvalidOperation, TypeError, ValueError):
                return
            current.update(
                {
                    "close": str(trade.price),
                    "high": str(high),
                    "low": str(low),
                    "volume": str(volume),
                }
            )
            self._dirty_klines.add(key)

    def _record_bar(self, key: tuple[str, str], bar: dict[str, Any]) -> None:
        """把一根 K 线写入滚动窗口与最新状态表（Java 版 applyCandleUpdate 等价）。

        同周期起点覆盖最后一根，否则追加；窗口超出上限丢弃最旧。
        """
        buffer = self.bars[key]
        if buffer and buffer[-1]["open_time_ms"] == bar["open_time_ms"]:
            buffer[-1] = bar
        else:
            buffer.append(bar)
        self.klines[key] = bar
        self._dirty_klines.add(key)

    def _finalize_previous(self, key: tuple[str, str], new_open_time_ms: int) -> None:
        """周期滚动时把旧 bar 定型为 closed=True，随冲洗发布并强制落库。

        指标计算只允许使用已收盘 K 线（Java 版按 bucket end <= now 判定
        closed 且收盘立即持久化）；WS 推送本身不携带完成标记。
        """
        current = self.klines.get(key)
        if current is None or new_open_time_ms <= current["open_time_ms"]:
            return
        finalized = dict(current)
        finalized["closed"] = True
        buffer = self.bars.get(key)
        if buffer and buffer[-1]["open_time_ms"] == finalized["open_time_ms"]:
            buffer[-1] = finalized
        self._closed_bars.append(finalized)

    async def _flush_loop(self) -> None:
        """按固定窗口把脏状态批量推给下游。"""
        while not self._closed.is_set():
            try:
                await asyncio.wait_for(self._closed.wait(), timeout=self._flush_interval)
                return
            except TimeoutError:
                pass
            self._flush_once()

    def _flush_once(self, *, force_sink: bool = False) -> None:
        """冲洗一次聚合窗口（WS 推送保持低延迟，未收盘落库按 1s 微批合并）。"""
        for symbol in self._dirty_tickers:
            ticker = self.tickers.get(symbol)
            if ticker is not None:
                self._publish({"channel": "ticker", "data": ticker, "ts": ticker["timestamp_ms"]})
                for listener in list(self._ticker_listeners):
                    with suppress(Exception):
                        listener(symbol, ticker)
        self._dirty_tickers.clear()

        closed_bars = self._closed_bars
        self._closed_bars = []
        for bar in closed_bars:
            self._publish({"channel": "kline", "data": bar, "ts": bar["open_time_ms"]})
            for bar_listener in list(self._bar_closed_listeners):
                with suppress(Exception):
                    bar_listener(bar)
        for key in self._dirty_klines:
            kline = self.klines.get(key)
            if kline is not None:
                self._publish({"channel": "kline", "data": kline, "ts": kline["open_time_ms"]})
                if self.kline_sink is not None:
                    buf_key = (key[0], key[1], int(kline["open_time_ms"]))
                    self._sink_buffer[buf_key] = dict(kline)
        self._dirty_klines.clear()

        if self.kline_sink is not None and (closed_bars or self._sink_buffer):
            now_mono = asyncio.get_running_loop().time()
            should_flush_sink = (
                force_sink
                or bool(closed_bars)
                or (now_mono - self._last_sink_flush_monotonic >= self._sink_flush_interval)
            )
            if should_flush_sink:
                bars_to_sink = list(closed_bars)
                for buffered in self._sink_buffer.values():
                    bars_to_sink.append(buffered)
                self._sink_buffer.clear()
                self._last_sink_flush_monotonic = now_mono
                task = asyncio.create_task(self._safe_sink(bars_to_sink))
                self._background_tasks.add(task)
                task.add_done_callback(self._background_tasks.discard)

        for symbol in self._dirty_depths:
            depth = self.depths.get(symbol)
            if depth is not None:
                self._publish({"channel": "depth", "data": depth, "ts": depth["ts_ms"]})
        self._dirty_depths.clear()

        for symbol, items in self._pending_trades.items():
            if items:
                self._publish({"channel": "trades", "symbol": symbol, "items": list(items)})
        self._pending_trades.clear()

    async def _fallback_loop(self) -> None:
        """WS 静默时按秒巡检，用 REST 主动续期（对齐 Java 版 tickLoop）。"""
        while not self._closed.is_set():
            try:
                await asyncio.wait_for(self._closed.wait(), timeout=1.0)
                return
            except TimeoutError:
                pass
            await self._fallback_once()

    async def _fallback_once(self) -> None:
        """对静默超过 max(5s, 阈值/2) 的品种拉 REST ticker，每品种 5s 节流。"""
        fallback = self.ticker_fallback
        guard = self.freshness
        if fallback is None or guard is None:
            return
        now = utc_now_ms()
        proactive_ms = max(5_000, guard.max_stale_ms // 2)
        for symbol in list(self._ticker_refs):
            age = guard.stale_duration_ms(symbol, now)
            if 0 <= age < proactive_ms:
                continue
            if now - self._last_fallback_ms.get(symbol, 0) < 5_000:
                continue
            self._last_fallback_ms[symbol] = now
            try:
                ticker = await fallback(symbol)
            except Exception as exc:
                logger.debug("market_rest_fallback_failed", symbol=symbol, error=str(exc))
                continue
            self._store_ticker(ticker)
            guard.record_update(symbol, now)

    def _publish(self, event: dict[str, Any]) -> None:
        """向所有下游订阅队列广播事件；满队列丢弃最旧事件。"""
        for queue in list(self._subscribers):
            if queue.full():
                with suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with suppress(asyncio.QueueFull):
                queue.put_nowait(event)

    # ------------------------------------------------------------------
    # 退订辅助
    # ------------------------------------------------------------------
    def _decrement(
        self,
        refs: dict[Any, int],
        key: Any,
        unsub: Callable[[], Awaitable[None]],
    ) -> None:
        """引用计数减一，归零时执行退订并清理。"""
        count = refs.get(key)
        if count is None:
            return
        if count <= 1:
            refs.pop(key, None)
            if self._client is not None:
                # 退订失败不影响引用清理：交易所侧重复订阅无副作用。
                task = asyncio.create_task(self._swallow_unsub(unsub()))
                self._background_tasks.add(task)
                task.add_done_callback(self._background_tasks.discard)
        else:
            refs[key] = count - 1

    async def _client_unsub_ticker(self, symbol: str) -> None:
        if self._client is not None:
            await self._client.unsubscribe_ticker(symbol)

    async def _client_unsub_kline(self, symbol: str, period: str) -> None:
        if self._client is not None:
            await self._client.unsubscribe_kline(symbol, period)

    async def _client_unsub_depth(self, symbol: str) -> None:
        if self._client is not None:
            await self._client.unsubscribe_depth(symbol)

    async def _client_unsub_trades(self, symbol: str) -> None:
        if self._client is not None:
            await self._client.unsubscribe_trades(symbol)

    async def _safe_sink(self, bars: list[dict[str, Any]]) -> None:
        """把 K 线交给落库出口；异常记录告警日志但不中断推送链路。"""
        sink = self.kline_sink
        if sink is None:
            return
        try:
            await sink(bars)
        except Exception as exc:
            logger.warning(
                "market_stream.kline_sink_failed",
                bar_count=len(bars),
                error=str(exc) or type(exc).__name__,
            )

    @staticmethod
    async def _swallow_unsub(coroutine: Awaitable[None]) -> None:
        """执行退订协程并吞掉异常。"""
        with suppress(Exception):
            await coroutine


class MarketInterestRouter:
    """把订阅/退订消息路由到行情总线的引用计数操作。

    独立于 WebSocket 端点存在，便于脱离事件循环环境单测。
    """

    def __init__(self, hub: MarketStreamHub) -> None:
        """绑定行情总线。"""
        self.hub = hub
        # 本连接登记的兴趣，断开时按引用计数回滚。
        self.interests: list[tuple[str, ...]] = []

    async def apply(self, message: Mapping[str, Any]) -> str | None:
        """处理一条订阅/退订消息。

        Args:
            message: ``{"op": "sub"|"unsub", "channel": ..., ...}``。

        Returns:
            失败原因；成功返回 ``None``。
        """
        op = str(message.get("op", ""))
        channel = str(message.get("channel", ""))
        symbol = str(message.get("symbol", "")).strip().upper()
        raw_symbols = message.get("symbols")
        symbols = (
            [str(item).strip().upper() for item in raw_symbols if str(item).strip()]
            if isinstance(raw_symbols, list)
            else []
        )
        codes = symbols or ([symbol] if symbol else [])
        period = str(message.get("period", "")).strip()
        try:
            if op == "sub" and channel == "tickers" and codes:
                await self.hub.add_tickers(codes)
                for code in codes:
                    self.interests.append(("tickers", code))
            elif op == "sub" and channel == "kline" and symbol and period:
                await self.hub.add_kline(symbol, period)
                self.interests.append(("kline", symbol, period))
            elif op == "sub" and channel == "depth" and symbol:
                await self.hub.add_depth(symbol)
                self.interests.append(("depth", symbol))
            elif op == "sub" and channel == "trades" and symbol:
                await self.hub.add_trades(symbol)
                self.interests.append(("trades", symbol))
            elif op == "unsub" and channel == "tickers" and codes:
                await self.hub.remove_tickers(codes)
            elif op == "unsub" and channel == "kline" and symbol and period:
                await self.hub.remove_kline(symbol, period)
            elif op == "unsub" and channel == "depth" and symbol:
                await self.hub.remove_depth(symbol)
            elif op == "unsub" and channel == "trades" and symbol:
                await self.hub.remove_trades(symbol)
            else:
                return f"不支持的订阅: op={op} channel={channel}"
        except Exception as exc:
            return str(exc)
        return None

    async def rollback(self) -> None:
        """回滚本连接登记的全部兴趣。"""
        for interest in self.interests:
            kind = interest[0]
            if kind == "tickers":
                await self.hub.remove_tickers([interest[1]])
            elif kind == "kline":
                await self.hub.remove_kline(interest[1], interest[2])
            elif kind == "depth":
                await self.hub.remove_depth(interest[1])
            elif kind == "trades":
                await self.hub.remove_trades(interest[1])
        self.interests.clear()


__all__ = ["KLINE_BUFFER_LIMIT", "TRADE_BUFFER_LIMIT", "MarketInterestRouter", "MarketStreamHub"]
