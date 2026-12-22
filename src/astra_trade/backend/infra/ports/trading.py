"""交易适配器协议。

上层订单管理器与交易引擎只依赖此协议，不直接依赖 HTX 或具体 REST 客户端。
适配器负责把统一交易请求翻译成交易所调用，并把响应转换回领域模型。
"""

from __future__ import annotations

from typing import Protocol

from astra_trade.common.domain.trading import (
    AccountSnapshot,
    CancelOutcome,
    ExchangeOrder,
    OrderRequest,
    PositionSnapshot,
)


class TradingAdapter(Protocol):
    """交易执行适配器协议（仅 Trading Worker 使用）。"""

    async def place_order(self, request: OrderRequest, *, client_order_id: str) -> ExchangeOrder:
        """提交订单并返回交易所侧订单快照。

        Args:
            request: 统一订单请求。
            client_order_id: 客户端订单 ID。

        Returns:
            交易所侧订单快照。
        """
        ...

    async def cancel_order(
        self,
        *,
        symbol: str,
        order_id: str | None = None,
        client_order_id: str | None = None,
    ) -> CancelOutcome:
        """撤销订单。

        Args:
            symbol: 交易对名称。
            order_id: 交易所订单 ID。
            client_order_id: 客户端订单 ID。

        Returns:
            撤单结果。
        """
        ...

    async def get_order(
        self,
        *,
        symbol: str,
        order_id: str | None = None,
        client_order_id: str | None = None,
    ) -> ExchangeOrder:
        """查询单个订单。

        Args:
            symbol: 交易对名称。
            order_id: 交易所订单 ID。
            client_order_id: 客户端订单 ID。

        Returns:
            订单快照。
        """
        ...

    async def get_open_orders(self, *, symbol: str | None = None) -> list[ExchangeOrder]:
        """查询未完成订单。

        Args:
            symbol: 可选交易对过滤条件。

        Returns:
            未完成订单列表。
        """
        ...

    async def get_positions(self) -> list[PositionSnapshot]:
        """查询当前持仓。"""
        ...

    async def get_balance(self) -> AccountSnapshot:
        """查询账户余额。"""
        ...


__all__ = ["TradingAdapter"]
