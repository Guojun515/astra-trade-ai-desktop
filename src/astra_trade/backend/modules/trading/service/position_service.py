"""持仓管理器。

持仓以交易所快照为准，本地只做缓存与恢复。
每次刷新会整体替换本地持仓，避免已平仓记录残留。
"""

from __future__ import annotations

from astra_trade.backend.modules.trading.adapters import TradingAdapter
from astra_trade.backend.modules.trading.repository import TradingRepository
from astra_trade.common.domain.trading import PositionSnapshot, TradeEventType


class PositionManager:
    """持仓更新、快照与恢复。"""

    def __init__(self, repository: TradingRepository, adapter: TradingAdapter) -> None:
        """绑定仓储与适配器。"""
        self._repository = repository
        self._adapter = adapter

    async def refresh(self, *, record_event: bool = True) -> list[PositionSnapshot]:
        """从交易所拉取持仓并替换本地快照。

        Args:
            record_event: 是否记录持仓更新事件；周期刷新关闭以避免事件噪声。
        """
        positions = await self._adapter.get_positions()
        await self._repository.replace_positions(positions)
        if record_event:
            await self._repository.append_event(
                TradeEventType.POSITION_UPDATED.value,
                {"count": len(positions)},
            )
        return positions

    async def apply(self, positions: list[PositionSnapshot]) -> list[PositionSnapshot]:
        """直接应用一批持仓快照（供 WebSocket 推送或测试使用）。"""
        await self._repository.replace_positions(positions)
        await self._repository.append_event(
            TradeEventType.POSITION_UPDATED.value,
            {"count": len(positions)},
        )
        return positions

    async def snapshot(self) -> list[PositionSnapshot]:
        """读取本地持仓快照。"""
        return await self._repository.list_positions()

    async def reconcile(self) -> list[PositionSnapshot]:
        """启动对账：以交易所持仓覆盖本地。"""
        positions = await self.refresh()
        await self._repository.append_event(
            TradeEventType.RECONCILED.value,
            {"positions": len(positions)},
        )
        return positions


__all__ = ["PositionManager"]
