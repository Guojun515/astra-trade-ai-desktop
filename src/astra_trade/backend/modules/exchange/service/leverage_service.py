"""账户 × 合约杠杆配置服务门面。"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from typing import Any

from astra_trade.backend.modules.exchange.repository import LeverageRepository


class LeverageConfigService:
    """账户 × 合约杠杆配置服务门面（跨模块只暴露服务，不直接暴露仓储类）。"""

    def __init__(self, repository: LeverageRepository) -> None:
        """绑定内部仓储。"""
        self._repository = repository

    @property
    def account_id(self) -> int:
        """当前账户主键。"""
        return self._repository.account_id

    async def list(self) -> builtins.list[dict[str, Any]]:
        """列出当前账户杠杆配置。"""
        return await self._repository.list()

    async def ensure(
        self,
        symbols: Sequence[str],
        *,
        margin_mode: str = "cross",
        position_side: str = "both",
    ) -> Any:
        """补齐缺失的合约杠杆行。"""
        return await self._repository.ensure(
            symbols,
            margin_mode=margin_mode,
            position_side=position_side,
        )

    async def save(self, items: Any) -> Any:
        """保存期望杠杆。"""
        return await self._repository.save(items)

    async def rate(self, symbol: str, *, fallback: int = 3) -> int:
        """读取某合约的期望杠杆。"""
        return await self._repository.rate(symbol, fallback=fallback)

    async def max_rate(self) -> int:
        """读取当前账户杠杆最大值。"""
        return await self._repository.max_rate()

    async def mark_sync(
        self,
        symbol: str,
        *,
        status: str,
        actual: int | None = None,
        message: str = "",
    ) -> None:
        """记录一次杠杆下发结果。"""
        await self._repository.mark_sync(
            symbol,
            status=status,
            actual=actual,
            message=message,
        )


def leverage_service_for(
    session_factory: Any,
    *,
    account_id: int = 0,
    exchange_id: int = 0,
) -> LeverageConfigService:
    """构造账户维度杠杆配置服务。"""
    return LeverageConfigService(
        LeverageRepository(
            session_factory,
            account_id=account_id,
            exchange_id=exchange_id,
        )
    )
