"""行情衍生品指标查询服务（对外仅暴露服务接口，不暴露仓储类）。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from astra_trade.backend.modules.market.repository import DerivativeRepository
from astra_trade.common.domain.sentiment import DerivativeMetricPoint


class DerivativeQueryService:
    """衍生品情绪指标查询与写入服务门面。"""

    def __init__(self, repository: DerivativeRepository) -> None:
        """绑定内部仓储。"""
        self._repository = repository

    async def summarize_symbol(
        self,
        symbol: str,
        *,
        exchange_id: int | None = 0,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """汇总某币种当前衍生品指标、24h 变化与 30 天分位。"""
        return await self._repository.summarize_symbol(
            symbol,
            exchange_id=exchange_id,
            now_ms=now_ms,
        )

    async def list_series(
        self,
        symbol: str,
        metric: str,
        *,
        exchange_id: int | None = 0,
        since_ms: int = 0,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """查询指定币种与指标的时间序列。"""
        return await self._repository.list_series(
            symbol,
            metric,
            exchange_id=exchange_id,
            since_ms=since_ms,
            limit=limit,
        )

    async def upsert_metrics(self, points: Sequence[DerivativeMetricPoint]) -> int:
        """写入衍生品指标采样点。"""
        return await self._repository.upsert_metrics(points)


def derivative_service_for(session_factory: Any | None = None) -> DerivativeQueryService:
    """构造绑定主库或指定会话工厂的衍生品查询服务。"""
    repository = (
        DerivativeRepository(session_factory)
        if session_factory is not None
        else DerivativeRepository.default()
    )
    return DerivativeQueryService(repository)


__all__ = ["DerivativeQueryService", "derivative_service_for"]
