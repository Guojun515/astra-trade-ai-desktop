"""本地优先 K 线服务。

参考 Java 版 ``MarketQueryAppService``：历史 K 线优先读本地
SQLite 持久层，仅当时间范围存在缺口时回源 HTX 补齐并回填；
实时推送（WS kline / 逐笔合成的形成中 K 线）按节流间隔落库。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from decimal import InvalidOperation
from typing import Any

import structlog

from astra_trade.backend.modules.market.common.periods import period_ms
from astra_trade.backend.modules.market.repository import MarketKlineRepository
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

# 形成中 K 线的落库最小间隔（毫秒）：避免逐笔驱动的高频写放大。
_PERSIST_THROTTLE_MS = 2_000
# 本地数据允许的最大缺口（根数）：超过则整段回源。
_MAX_LOCAL_GAP_BARS = 5


class KlineStore:
    """本地优先的 K 线读取与持久化。"""

    def __init__(
        self,
        repository: MarketKlineRepository,
        backfill: Callable[[str, str, int, int], Awaitable[list[dict[str, Any]]]],
        *,
        exchange: str = "htx",
    ) -> None:
        """创建服务。

        Args:
            repository: K 线仓储。
            backfill: 缺口回源函数 ``(symbol, timeframe, start_ms, end_ms) ->
                K 线字典列表``；由 Worker 注入 HTX REST 拉取。
            exchange: 交易所标识。
        """
        self._repository = repository
        self._backfill = backfill
        self._exchange = exchange
        self._last_persist_ms: dict[tuple[str, str], int] = {}
        self._persist_lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    async def get_klines(
        self,
        symbol: str,
        timeframe: str,
        limit: int,
        *,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """返回最近 ``limit`` 根 K 线；本地缺口回源补齐。

        Args:
            symbol: 合约代码。
            timeframe: HTX 官方周期（如 ``60min``）。
            limit: 根数。
            now_ms: 当前时间（测试注入）；缺省取系统时间。

        Returns:
            ``{"items": [...], "source": "local"|"backfill"|"empty"}``。
        """
        width = period_ms(timeframe)
        if width is None or limit <= 0:
            return {"items": [], "source": "empty"}
        now = now_ms if now_ms is not None else utc_now_ms()
        # 最近 limit 根的起点（当前形成中的一根也算一根）。
        end_ms = now - now % width
        start_ms = end_ms - (limit - 1) * width

        local = await self._repository.load_range(
            symbol,
            timeframe,
            start_ms=start_ms,
            end_ms=end_ms,
            limit=limit,
            exchange=self._exchange,
        )
        if await self._needs_backfill(local, start_ms, end_ms, width, now):
            fetched = await self._backfill(symbol, timeframe, start_ms, end_ms)
            if fetched:
                await self._repository.upsert_many([{**bar, "source": "rest"} for bar in fetched])
                local = await self._repository.load_range(
                    symbol,
                    timeframe,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    limit=limit,
                    exchange=self._exchange,
                )
                return {"items": local, "source": "backfill"}
            return {"items": local, "source": "empty" if not local else "local"}
        return {"items": local, "source": "local"}

    async def _needs_backfill(
        self,
        local: list[dict[str, Any]],
        start_ms: int,
        end_ms: int,
        width: int,
        now: int,
    ) -> bool:
        """判断本地数据是否覆盖请求区间且没有可疑缺口。"""
        if not local:
            return True
        covered_start = int(local[0]["open_time_ms"])
        expected_bars = (end_ms - start_ms) // width + 1
        if len(local) < expected_bars - _MAX_LOCAL_GAP_BARS:
            return True
        # 本地最新一根明显落后于当前周期（断流过久）也需要补。
        latest = int(local[-1]["open_time_ms"])
        if end_ms - latest > width * (_MAX_LOCAL_GAP_BARS + 1):
            return True
        return covered_start > start_ms + width * _MAX_LOCAL_GAP_BARS

    # ------------------------------------------------------------------
    # 实时落库
    # ------------------------------------------------------------------
    def reset_throttle(self) -> None:
        """清空落库节流表。

        节流表按 (symbol, timeframe) 记住上次落库时间，切换过很多品种后
        会留下已不再使用的键；清理内存时一并释放，下一轮推送会重新计时。
        """
        self._last_persist_ms.clear()

    async def persist_bars(self, bars: list[dict[str, Any]]) -> None:
        """把最新 K 线状态落库；按 (symbol, timeframe) 节流。"""
        if not bars:
            return
        now = utc_now_ms()
        selected: list[dict[str, Any]] = []
        for bar in bars:
            key = (str(bar.get("symbol")), str(bar.get("timeframe")))
            last = self._last_persist_ms.get(key, 0)
            closed = bool(bar.get("closed", False))
            if closed or now - last >= _PERSIST_THROTTLE_MS:
                self._last_persist_ms[key] = now
                selected.append(bar)
        if not selected:
            return
        async with self._persist_lock:
            try:
                await self._repository.upsert_many(
                    [
                        {
                            "exchange": self._exchange,
                            "symbol": bar.get("symbol"),
                            "timeframe": bar.get("timeframe"),
                            "open_time_ms": bar.get("open_time_ms", 0),
                            "open": bar.get("open", "0"),
                            "high": bar.get("high", "0"),
                            "low": bar.get("low", "0"),
                            "close": bar.get("close", "0"),
                            "volume": bar.get("volume", "0"),
                            "closed": bool(bar.get("closed", False)),
                            "source": "ws",
                        }
                        for bar in selected
                    ]
                )
            except (InvalidOperation, TypeError, ValueError, OSError) as exc:
                logger.warning("kline_store_persist_failed", error=str(exc))


__all__ = ["KlineStore"]
