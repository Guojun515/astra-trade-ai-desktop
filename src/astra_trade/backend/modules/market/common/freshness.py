"""行情新鲜度守卫。

移植 Java 版 ``MarketFreshnessGuard``（PRD 验收项 T16）：
行情断流或延迟超过阈值时立即标记陈旧，供风控阻断新开仓，
并暴露给 ``/api/market/feed-status`` 观测。
"""

from __future__ import annotations

from typing import Any

from astra_trade.common.utils.time import utc_now_ms


class MarketFreshnessGuard:
    """按交易对记录最新行情服务端时间，超阈值判陈旧。"""

    def __init__(self, *, max_stale_ms: int = 10_000) -> None:
        """创建守卫。

        Args:
            max_stale_ms: 允许的最大行情延迟毫秒数，必须大于 0。
        """
        if max_stale_ms <= 0:
            raise ValueError("max_stale_ms must be positive")
        self.max_stale_ms = max_stale_ms
        self._last_update_ms: dict[str, int] = {}

    def record_update(self, symbol: str, server_ts_ms: int) -> None:
        """记录一个品种最新有效行情的服务端时间戳。"""
        if server_ts_ms > 0:
            self._last_update_ms[symbol.upper()] = server_ts_ms

    def is_stale(self, symbol: str, now_ms: int | None = None) -> bool:
        """行情缺失或距上次有效更新超过阈值即为陈旧。"""
        last = self._last_update_ms.get(symbol.upper())
        if last is None:
            return True
        now = utc_now_ms() if now_ms is None else now_ms
        return now - last > self.max_stale_ms

    def stale_duration_ms(self, symbol: str, now_ms: int | None = None) -> int:
        """距上次有效行情的毫秒数；从未收到返回 -1。"""
        last = self._last_update_ms.get(symbol.upper())
        if last is None:
            return -1
        now = utc_now_ms() if now_ms is None else now_ms
        return max(0, now - last)

    def snapshot(self) -> dict[str, Any]:
        """全部品种的新鲜度快照（feed-status 用）。"""
        now = utc_now_ms()
        return {
            symbol: {
                "age_ms": now - last,
                "stale": now - last > self.max_stale_ms,
            }
            for symbol, last in self._last_update_ms.items()
        }


__all__ = ["MarketFreshnessGuard"]
