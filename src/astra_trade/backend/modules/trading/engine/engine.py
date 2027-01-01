"""统一交易引擎。

所有开仓、平仓、撤单都必须经过这里。引擎负责：
1. 暂停保护：状态不明确时禁止新增风险；
2. 风控挂钩：Phase 5 的 Risk Manager 通过 ``RiskGate`` 协议接入；
3. 持仓/账户刷新：成交后同步最新状态；
4. 启动对账与交易事件记录。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from decimal import Decimal

import structlog

from astra_trade.backend.modules.trading.engine.risk_gate import RiskGate
from astra_trade.backend.modules.trading.repository import TradingRepository
from astra_trade.backend.modules.trading.service import (
    AccountManager,
    OrderManager,
    PositionManager,
)
from astra_trade.common.domain.errors import TradingPausedError
from astra_trade.common.domain.trading import (
    AccountSnapshot,
    ExchangeOrder,
    FillSnapshot,
    OrderRequest,
    OrderSide,
    OrderSnapshot,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionSnapshot,
    ReconcileReport,
    TradeEventType,
)

logger = structlog.get_logger(__name__)


class TradingEngine:
    """统一交易执行入口。"""

    def __init__(
        self,
        repository: TradingRepository,
        order_manager: OrderManager,
        position_manager: PositionManager,
        account_manager: AccountManager,
        *,
        risk_gate: RiskGate | None = None,
    ) -> None:
        """绑定各管理器与可选风控。"""
        self._repository = repository
        self._orders = order_manager
        self._positions = position_manager
        self._accounts = account_manager
        self._risk_gate = risk_gate
        self._paused = False
        self._pause_reason = ""
        self.on_order_updated: Callable[[OrderSnapshot], Awaitable[None]] | None = None

    @property
    def paused(self) -> bool:
        """交易是否已暂停。"""
        return self._paused

    @property
    def pause_reason(self) -> str:
        """暂停原因。"""
        return self._pause_reason

    @property
    def adapter(self) -> object:
        """底层交易适配器（供原生条件止损单等能力调用）。"""
        return self._orders._adapter

    async def positions(self) -> list[PositionSnapshot]:
        """读取本地持仓快照，供风控和策略使用。"""
        return await self._positions.snapshot()

    async def account(self) -> AccountSnapshot | None:
        """读取最近账户快照。"""
        return await self._accounts.latest()

    async def get_order(self, local_order_id: str) -> OrderSnapshot | None:
        """按本地订单 ID 读取最新订单快照。"""
        return await self._repository.get_order(local_order_id)

    async def persist_order_fills(self, order: OrderSnapshot) -> int:
        """从适配器拉取某笔订单的成交明细并幂等落库。"""
        return await self._orders.persist_fills(order)

    async def refresh_account(
        self,
        *,
        persist: bool = True,
        record_event: bool = True,
    ) -> AccountSnapshot:
        """从交易所刷新账户余额与浮动盈亏。

        Args:
            persist: 是否写入账户历史快照。
            record_event: 是否记录账户更新事件。
        """
        return await self._accounts.refresh(persist=persist, record_event=record_event)

    async def refresh_positions(self, *, record_event: bool = True) -> list[PositionSnapshot]:
        """从交易所刷新持仓与浮动盈亏。

        Args:
            record_event: 是否记录持仓更新事件。
        """
        return await self._positions.refresh(record_event=record_event)

    async def apply_account_snapshot(
        self,
        account: AccountSnapshot,
        *,
        persist: bool = False,
        record_event: bool = False,
    ) -> AccountSnapshot:
        """应用私有 WebSocket 推送的账户余额快照。"""
        return await self._accounts.apply(account, persist=persist, record_event=record_event)

    async def apply_positions(self, positions: list[PositionSnapshot]) -> list[PositionSnapshot]:
        """应用私有 WebSocket 推送的持仓快照。"""
        return await self._positions.apply(positions)

    async def apply_fill(self, local_order_id: str, fill: FillSnapshot) -> bool:
        """应用私有 WebSocket 推送的单笔成交回报（按 ``exchange_trade_id`` 幂等）。"""
        inserted = await self._orders.apply_fill(local_order_id, fill)
        if inserted:
            order = await self._repository.get_order(local_order_id)
            if (
                order is not None
                and order.status is OrderStatus.FILLED
                and order.strategy_id
                and self.on_order_updated
            ):
                try:
                    await self.on_order_updated(order)
                except Exception as exc:
                    logger.exception("trading.order_observer_failed", error=str(exc))
        return inserted

    async def set_leverage(
        self,
        *,
        symbol: str,
        leverage: int,
        margin_mode: str = "cross",
        position_side: str = "both",
    ) -> None:
        """在开仓前设置交易所杠杆。"""
        await self._orders.set_leverage(
            symbol=symbol,
            leverage=leverage,
            margin_mode=margin_mode,
            position_side=position_side,
        )

    async def ensure_leverage(
        self,
        *,
        symbol: str,
        leverage: int,
        margin_mode: str = "cross",
        position_side: str = "both",
    ) -> bool:
        """确保交易所杠杆等于目标值，已一致时不重复写入。"""
        return await self._orders.ensure_leverage(
            symbol=symbol,
            leverage=leverage,
            margin_mode=margin_mode,
            position_side=position_side,
        )

    async def open_position(self, request: OrderRequest) -> OrderSnapshot:
        """提交开仓请求。"""
        self._ensure_running()
        if request.reduce_only:
            raise ValueError("open_position 不接受 reduce_only=True")
        request = await self._risk_check(request)
        order = await self._orders.submit(request)
        await self._after_order(order)
        return order

    async def close_position(
        self,
        *,
        symbol: str,
        position_side: PositionSide,
        volume: Decimal | int | str,
        price: Decimal | int | str | None = None,
        order_type: OrderType | None = None,
        margin_mode: str = "cross",
        strategy_id: str | None = None,
        idempotency_key: str | None = None,
        reason: str = "",
    ) -> OrderSnapshot:
        """平仓：自动选择与持仓相反的买卖方向，并强制 ``reduce_only``。"""
        self._ensure_running()
        if position_side is PositionSide.BOTH:
            raise ValueError("平仓必须指定 long 或 short")
        side = OrderSide.SELL if position_side is PositionSide.LONG else OrderSide.BUY
        resolved_type = order_type if order_type is not None else OrderType.MARKET
        request = OrderRequest(
            symbol=symbol,
            side=side,
            volume=Decimal(str(volume)),
            order_type=resolved_type,
            position_side=position_side,
            price=Decimal(str(price)) if price is not None else None,
            reduce_only=True,
            margin_mode=margin_mode,
            strategy_id=strategy_id,
            idempotency_key=idempotency_key,
            metadata={"close_reason": reason} if reason else {},
        )
        request = await self._risk_check(request)
        order = await self._orders.submit(request)
        await self._after_order(order)
        return order

    async def cancel(self, local_order_id: str) -> OrderSnapshot:
        """撤销订单。"""
        order = await self._orders.cancel(local_order_id)
        if order.is_uncertain:
            await self.pause(f"撤单状态不明确: {local_order_id}")
        return order

    async def apply_exchange_order(
        self, local_order_id: str, exchange_order: ExchangeOrder
    ) -> OrderSnapshot:
        """把交易所（或模拟适配器）的订单快照合并进本地订单。

        Args:
            local_order_id: 本地订单 ID。
            exchange_order: 交易所侧订单快照。

        Returns:
            更新后的本地订单快照。

        Note:
            模拟适配器在周期撮合后通过本方法回写成交，等价于真实交易所的
            成交回报；成交后会自动刷新持仓与账户快照。
        """
        order = await self._orders.apply_exchange_order(local_order_id, exchange_order)
        await self._after_order(order)
        return order

    async def reconcile(self) -> ReconcileReport:
        """启动对账：账户、持仓、未完成订单。"""
        account_updated = False
        try:
            await self._accounts.refresh()
            account_updated = True
        except Exception as exc:
            logger.warning("trading.reconcile_account_failed", error=str(exc))

        try:
            positions = await self._positions.reconcile()
        except Exception as exc:
            logger.warning("trading.reconcile_positions_failed", error=str(exc))
            positions = []

        unknown: list[str] = []
        try:
            orders = await self._orders.reconcile_open_orders()
            unknown = [order.local_order_id for order in orders if order.is_uncertain]
        except Exception as exc:
            logger.warning("trading.reconcile_orders_failed", error=str(exc))
            orders = []
            unknown = [
                order.local_order_id
                for order in await self._orders_all_open()
                if order.is_uncertain
            ]

        if unknown:
            await self.pause(f"存在状态不明确的订单: {', '.join(unknown)}")

        await self._repository.append_event(
            TradeEventType.RECONCILED.value,
            {
                "orders": len(orders),
                "positions": len(positions),
                "unknown_orders": unknown,
            },
        )
        return ReconcileReport(
            orders=len(orders),
            positions=len(positions),
            account_updated=account_updated,
            unknown_orders=tuple(unknown),
        )

    async def pause(self, reason: str) -> None:
        """暂停交易（幂等）。"""
        if self._paused:
            return
        self._paused = True
        self._pause_reason = reason
        logger.warning("trading.paused", reason=reason)
        await self._repository.append_event(TradeEventType.TRADING_PAUSED.value, {"reason": reason})

    async def resume(self) -> None:
        """恢复交易。调用方必须已确认所有未知状态已处理。"""
        if not self._paused:
            return
        self._paused = False
        self._pause_reason = ""
        logger.info("trading.resumed")
        await self._repository.append_event(TradeEventType.TRADING_RESUMED.value, {})

    async def _risk_check(self, request: OrderRequest) -> OrderRequest:
        """在提交订单前执行风控检查。

        Args:
            request: 待提交的订单请求。

        Returns:
            实际提交的订单请求；风控降额时返回调整后的请求。

        Raises:
            RiskRejectedError: 风控拒绝订单。
        """
        if self._risk_gate is None:
            return request
        positions = await self._positions.snapshot()
        if request.reduce_only:
            # 止损/平仓等减仓操作不应因账户刷新失败而阻塞。
            adjusted = await self._risk_gate.check(request, account=None, positions=positions)
            return adjusted or request
        account = await self._accounts.latest()
        if account is None:
            try:
                account = await self._accounts.refresh()
            except Exception as exc:
                logger.warning("trading.account_refresh_failed", error=str(exc))
                account = None
        adjusted = await self._risk_gate.check(request, account=account, positions=positions)
        return adjusted or request

    async def _after_order(self, order: OrderSnapshot) -> None:
        """处理下单后的状态刷新与暂停逻辑。

        Args:
            order: 下单后的订单快照。
        """
        if order.is_uncertain:
            await self.pause(f"订单状态不明确: {order.local_order_id}")
            return
        if order.status in {OrderStatus.FILLED, OrderStatus.PARTIALLY_FILLED}:
            # 成交后立即落库 trade_fill，保证紧接着写入的 position_closed 能读取真实手续费与盈亏。
            await self._orders.persist_fills(order)
        if order.status in {
            OrderStatus.FILLED,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.PARTIALLY_CANCELED,
            OrderStatus.CANCELED,
        }:
            try:
                await self._positions.refresh()
            except Exception as exc:
                logger.warning("trading.position_refresh_failed", error=str(exc))
            # 平仓会同时改变持仓与已实现盈亏，必须刷新账户快照，
            # 否则仪表盘会继续显示平仓前的权益和盈亏。
            try:
                await self._accounts.refresh()
            except Exception as exc:
                logger.warning("trading.account_refresh_after_order_failed", error=str(exc))
        if order.status is OrderStatus.FILLED and order.strategy_id and self.on_order_updated:
            try:
                await self.on_order_updated(order)
            except Exception as exc:
                logger.exception("trading.order_observer_failed", error=str(exc))

    async def _orders_all_open(self) -> list[OrderSnapshot]:
        """读取全部未完成订单。

        Returns:
            未完成订单快照列表。
        """
        return await self._repository.list_open_orders()

    def _ensure_running(self) -> None:
        """确认交易引擎未暂停。

        Raises:
            TradingPausedError: 交易已暂停。
        """
        if self._paused:
            raise TradingPausedError(f"交易已暂停: {self._pause_reason}")


__all__ = ["RiskGate", "TradingEngine"]
