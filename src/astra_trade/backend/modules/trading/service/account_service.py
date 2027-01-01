"""账户管理器。

保存账户余额快照；交易引擎在开仓前可据此做保证金检查。
"""

from __future__ import annotations

from astra_trade.backend.modules.trading.adapters import TradingAdapter
from astra_trade.backend.modules.trading.repository import TradingRepository
from astra_trade.common.domain.trading import AccountSnapshot, TradeEventType


class AccountManager:
    """账户余额读取与快照持久化。"""

    def __init__(self, repository: TradingRepository, adapter: TradingAdapter) -> None:
        """绑定仓储与适配器。"""
        self._repository = repository
        self._adapter = adapter
        # 最新快照常驻内存：周期刷新后 UI 立即能读到，不必等落库。
        self._latest: AccountSnapshot | None = None

    async def refresh(
        self,
        *,
        persist: bool = True,
        record_event: bool = True,
    ) -> AccountSnapshot:
        """从交易所拉取余额并追加本地快照。

        Args:
            persist: 是否写入账户历史快照。
            record_event: 是否记录账户更新事件；周期刷新关闭以避免事件噪声。
        """
        account = await self._adapter.get_balance()
        self._latest = account
        if persist:
            await self._repository.add_account_snapshot(account)
        if record_event:
            await self._repository.append_event(
                TradeEventType.ACCOUNT_UPDATED.value,
                {
                    "currency": account.currency,
                    "equity": str(account.equity),
                    "available": str(account.available),
                },
            )
        return account

    async def apply(
        self,
        account: AccountSnapshot,
        *,
        persist: bool = False,
        record_event: bool = False,
    ) -> AccountSnapshot:
        """直接应用账户余额快照（供私有 WebSocket 推送使用）。"""
        self._latest = account
        if persist:
            await self._repository.add_account_snapshot(account)
        if record_event:
            await self._repository.append_event(
                TradeEventType.ACCOUNT_UPDATED.value,
                {
                    "currency": account.currency,
                    "equity": str(account.equity),
                    "available": str(account.available),
                },
            )
        return account

    async def latest(self) -> AccountSnapshot | None:
        """读取最近一次账户快照；优先返回内存中的最新值。"""
        if self._latest is not None:
            return self._latest
        self._latest = await self._repository.latest_account()
        return self._latest


__all__ = ["AccountManager"]
