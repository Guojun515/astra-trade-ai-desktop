"""风控闸门协议。"""

from __future__ import annotations

from typing import Protocol

from astra_trade.common.domain.trading import AccountSnapshot, OrderRequest, PositionSnapshot


class RiskGate(Protocol):
    """新增交易风险前检查的钩子。"""

    async def check(
        self,
        request: OrderRequest,
        *,
        account: AccountSnapshot | None,
        positions: list[PositionSnapshot],
    ) -> OrderRequest | None:
        """提交前检查订单。

        Returns:
            调整后的请求；无需调整时返回 ``None``。
        """
        ...


__all__ = ["RiskGate"]
