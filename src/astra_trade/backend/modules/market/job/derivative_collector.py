"""Trading Worker 顺手采集 HTX 衍生品情绪指标（资金费率 / OI / 精英多空比）。

本采集器作为独立异步后台任务运行在 Worker 内，任何单点网络或限流异常
均在内部吞吐记录，绝不影响交易执行与强制止损保护链路。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from typing import Any

import structlog

from astra_trade.backend.modules.market.repository import DerivativeRepository
from astra_trade.common.domain.sentiment import DerivativeMetricPoint, DerivativeMetricType
from astra_trade.common.utils.money import to_decimal
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)


class DerivativeCollector:
    """定时从交易所公开行情接口采集衍生品情绪指标并写入主库。"""

    def __init__(
        self,
        repository: DerivativeRepository,
        market_provider: Callable[[], Any],
        *,
        interval_seconds: float = 300.0,
    ) -> None:
        """初始化衍生品采集器。

        Args:
            repository: ``market_derivative_metric`` 仓储。
            market_provider: 返回当前主市场数据对象（如 ``HtxMarketData`` 或包装器）的回调。
            interval_seconds: 采集间隔秒数，默认 300 秒（5 分钟）。
        """
        self._repository = repository
        self._market_provider = market_provider
        self._interval_seconds = max(30.0, float(interval_seconds))

    @property
    def interval_seconds(self) -> float:
        """采集间隔秒数（供受管 job 调度使用）。"""
        return self._interval_seconds

    async def collect_once(
        self,
        symbols: Sequence[str],
        *,
        exchange_id: int = 0,
        now_ms: int | None = None,
    ) -> int:
        """执行一次全量衍生品指标采集并落库，单点失败不向外抛异常。"""
        market = self._market_provider()
        if market is None:
            return 0
        # 兼容 ExchangeMarket 包装器（内部持有 ._market）。
        raw_market = getattr(market, "_market", market)
        ts = now_ms if now_ms is not None else utc_now_ms()
        points: list[DerivativeMetricPoint] = []

        for raw_symbol in symbols:
            symbol = str(raw_symbol).strip().upper()
            if not symbol:
                continue
            points.extend(await self._collect_symbol(raw_market, symbol, exchange_id, ts))

        if not points:
            return 0
        try:
            return await self._repository.upsert_metrics(points)
        except Exception as exc:
            logger.warning("worker.derivative_persist_failed", error=str(exc))
            return 0

    async def _collect_symbol(
        self,
        market: Any,
        symbol: str,
        exchange_id: int,
        ts: int,
    ) -> list[DerivativeMetricPoint]:
        """采集单个交易对的 4 项衍生品指标，逐项捕获异常避免互拖。"""
        points: list[DerivativeMetricPoint] = []

        # 1. 资金费率
        funding_fn = getattr(market, "funding_rate", None)
        if callable(funding_fn):
            val = await self._safe_call(symbol, "funding_rate", funding_fn(symbol))
            if val is not None:
                points.append(
                    DerivativeMetricPoint(
                        exchange_id=exchange_id,
                        symbol=symbol,
                        metric=DerivativeMetricType.FUNDING_RATE.value,
                        period="5m",
                        value=to_decimal(val),
                        ts_ms=ts,
                    )
                )

        # 2. 持仓量 OI
        oi_fn = getattr(market, "open_interest", None)
        if callable(oi_fn):
            data = await self._safe_call(symbol, "open_interest", oi_fn(symbol))
            if isinstance(data, dict):
                raw_oi = data.get("value") or data.get("amount") or data.get("volume")
                if raw_oi not in (None, ""):
                    points.append(
                        DerivativeMetricPoint(
                            exchange_id=exchange_id,
                            symbol=symbol,
                            metric=DerivativeMetricType.OPEN_INTEREST.value,
                            period="5m",
                            value=to_decimal(raw_oi),
                            ts_ms=ts,
                        )
                    )

        # 3. 精英账户多空比
        acc_fn = getattr(market, "elite_account_ratio", None)
        if callable(acc_fn):
            data = await self._safe_call(symbol, "elite_account_ls", acc_fn(symbol, "60min"))
            if isinstance(data, dict) and data.get("buy_ratio") not in (None, ""):
                points.append(
                    DerivativeMetricPoint(
                        exchange_id=exchange_id,
                        symbol=symbol,
                        metric=DerivativeMetricType.ELITE_ACCOUNT_LS.value,
                        period="60min",
                        value=to_decimal(data["buy_ratio"]),
                        ts_ms=ts,
                    )
                )

        # 4. 精英持仓多空比
        pos_fn = getattr(market, "elite_position_ratio", None)
        if callable(pos_fn):
            data = await self._safe_call(symbol, "elite_position_ls", pos_fn(symbol, "60min"))
            if isinstance(data, dict) and data.get("buy_ratio") not in (None, ""):
                points.append(
                    DerivativeMetricPoint(
                        exchange_id=exchange_id,
                        symbol=symbol,
                        metric=DerivativeMetricType.ELITE_POSITION_LS.value,
                        period="60min",
                        value=to_decimal(data["buy_ratio"]),
                        ts_ms=ts,
                    )
                )

        return points

    async def _safe_call(self, symbol: str, metric: str, coro: Awaitable[Any]) -> Any:
        """安全执行单次衍生品指标请求，失败只打日志。"""
        try:
            return await coro
        except Exception as exc:
            logger.debug(
                "worker.derivative_fetch_failed",
                symbol=symbol,
                metric=metric,
                error=str(exc),
            )
            return None

    async def run_loop(
        self,
        stop_event: asyncio.Event,
        *,
        symbols_provider: Callable[[], Sequence[str]],
        exchange_id_provider: Callable[[], int],
    ) -> None:
        """周期运行衍生品采集循环。"""
        while not stop_event.is_set():
            try:
                symbols = list(symbols_provider())
                if symbols:
                    await self.collect_once(
                        symbols,
                        exchange_id=exchange_id_provider(),
                    )
            except Exception as exc:
                logger.warning("worker.derivative_loop_error", error=str(exc))
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=self._interval_seconds)


__all__ = ["DerivativeCollector"]
