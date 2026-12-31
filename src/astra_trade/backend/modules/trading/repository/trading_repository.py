"""交易域仓储。

所有数据库访问集中在这里，业务层不直接依赖 SQLAlchemy 会话。
仓储方法自行开启会话并提交，保证单次调用的事务边界清晰。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.trading.models.entity import (
    TradeAccountSnapshot,
    TradeEvent,
    TradeFill,
    TradeOrder,
    TradePosition,
)
from astra_trade.common.domain.trading import (
    AccountSnapshot,
    FillSnapshot,
    OrderRequest,
    OrderSide,
    OrderSnapshot,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionSnapshot,
    TimeInForce,
)
from astra_trade.common.utils.money import clean_decimal
from astra_trade.common.utils.time import utc_now_ms

# 表示“未提供该字段”，用于区分 None 与不更新。
_UNSET: Final = object()


def _order_status(value: str) -> OrderStatus:
    """把持久化状态文本转换为订单状态枚举。

    Args:
        value: 数据库中的状态字符串。

    Returns:
        订单状态；无法识别时返回 ``UNKNOWN``。
    """
    try:
        return OrderStatus(value)
    except ValueError:
        return OrderStatus.UNKNOWN


def _order_side(value: str) -> OrderSide:
    """把持久化方向文本转换为买卖方向枚举。

    Args:
        value: 数据库中的方向字符串。

    Returns:
        买卖方向；无法识别时回退为 ``BUY``。
    """
    try:
        return OrderSide(value)
    except ValueError:
        return OrderSide.BUY


def _position_side(value: str) -> PositionSide:
    """把持久化持仓方向文本转换为枚举。

    Args:
        value: 数据库中的持仓方向字符串。

    Returns:
        持仓方向；无法识别时回退为 ``BOTH``。
    """
    try:
        return PositionSide(value)
    except ValueError:
        return PositionSide.BOTH


def _order_type(value: str) -> OrderType:
    """把持久化订单类型文本转换为枚举。

    Args:
        value: 数据库中的订单类型字符串。

    Returns:
        订单类型；无法识别时回退为 ``LIMIT``。
    """
    try:
        return OrderType(value)
    except ValueError:
        return OrderType.LIMIT


def _time_in_force(value: str) -> TimeInForce:
    """把持久化有效期文本转换为枚举。

    Args:
        value: 数据库中的有效期字符串。

    Returns:
        有效期策略；无法识别时回退为 ``GTC``。
    """
    try:
        return TimeInForce(value)
    except ValueError:
        return TimeInForce.GTC


def _to_order_snapshot(row: TradeOrder) -> OrderSnapshot:
    """把订单 ORM 行转换为领域快照。

    Args:
        row: 订单表记录。

    Returns:
        订单快照。
    """
    return OrderSnapshot(
        local_order_id=row.local_order_id,
        exchange_order_id=row.exchange_order_id or "",
        idempotency_key=row.idempotency_key,
        client_order_id=row.client_order_id,
        request_id=row.request_id,
        symbol=row.symbol,
        side=_order_side(row.side),
        position_side=_position_side(row.position_side),
        order_type=_order_type(row.order_type),
        status=_order_status(row.status),
        price=row.price,
        volume=row.volume,
        filled_volume=row.filled_volume,
        avg_price=row.avg_price,
        reduce_only=row.reduce_only,
        margin_mode=row.margin_mode,
        time_in_force=_time_in_force(row.time_in_force),
        strategy_id=row.strategy_id,
        error_message=row.error_message,
        created_at_ms=row.created_at_ms,
        updated_at_ms=row.updated_at_ms,
        submitted_at_ms=row.submitted_at_ms,
        exchange_id=row.exchange_id,
        account_id=row.account_id,
    )


def _to_fill_snapshot(row: TradeFill) -> FillSnapshot:
    """把成交 ORM 行转换为领域快照。

    Args:
        row: 成交表记录。

    Returns:
        成交快照。
    """
    return FillSnapshot(
        exchange_trade_id=row.exchange_trade_id,
        exchange_order_id=row.exchange_order_id,
        symbol=row.symbol,
        side=_order_side(row.side),
        position_side=_position_side(row.position_side),
        price=row.price,
        volume=row.volume,
        fee=row.fee,
        fee_currency=row.fee_currency,
        realized_pnl=row.realized_pnl,
        created_at_ms=row.created_at_ms,
        exchange_id=row.exchange_id,
        account_id=row.account_id,
        strategy_id=row.strategy_id,
    )


def _to_position_snapshot(row: TradePosition) -> PositionSnapshot:
    """把持仓 ORM 行转换为领域快照。

    Args:
        row: 持仓表记录。

    Returns:
        持仓快照。
    """
    return PositionSnapshot(
        symbol=row.symbol,
        position_side=_position_side(row.position_side),
        margin_mode=row.margin_mode,
        volume=row.volume,
        available=row.available,
        entry_price=row.entry_price,
        mark_price=row.mark_price,
        unrealized_pnl=row.unrealized_pnl,
        leverage=row.leverage,
        liquidation_price=row.liquidation_price,
        direction=row.direction,
        notional=row.notional,
        initial_margin=row.initial_margin,
        profit_rate=row.profit_rate,
        margin_rate=row.margin_rate,
        exchange_id=row.exchange_id,
        account_id=row.account_id,
        updated_at_ms=row.updated_at_ms,
    )


def _to_account_snapshot(row: TradeAccountSnapshot) -> AccountSnapshot:
    """把账户快照 ORM 行转换为领域快照。

    Args:
        row: 账户快照表记录。

    Returns:
        账户快照。
    """
    return AccountSnapshot(
        currency=row.currency,
        equity=row.equity,
        available=row.available,
        margin=row.margin,
        unrealized_pnl=row.unrealized_pnl,
        updated_at_ms=row.updated_at_ms,
        exchange_id=row.exchange_id,
        account_id=row.account_id,
    )


class TradingRepository(BaseRepository[TradeOrder]):
    """交易订单、成交、持仓、账户与事件的仓储。"""

    model = TradeOrder

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        exchange_id: int = 0,
        account_id: int = 0,
    ) -> None:
        """绑定会话工厂、交易所与账户主键。"""
        super().__init__(session_factory)
        self._session_factory = session_factory
        self.exchange_id = exchange_id
        self.account_id = account_id

    # ------------------------------------------------------------------
    # 订单
    # ------------------------------------------------------------------
    async def get_order(self, local_order_id: str) -> OrderSnapshot | None:
        """按本地订单 ID 查询。"""
        async with self._session_factory() as session:
            row = await session.get(TradeOrder, local_order_id)
            return _to_order_snapshot(row) if row is not None else None

    async def find_by_idempotency_key(self, key: str) -> OrderSnapshot | None:
        """按幂等键查询。"""
        async with self._session_factory() as session:
            row = await session.scalar(select(TradeOrder).where(TradeOrder.idempotency_key == key))
            return _to_order_snapshot(row) if row is not None else None

    async def find_by_exchange_order_id(self, exchange_order_id: str) -> OrderSnapshot | None:
        """按交易所订单 ID 查询。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(TradeOrder).where(
                    TradeOrder.exchange_id == self.exchange_id,
                    TradeOrder.account_id == self.account_id,
                    TradeOrder.exchange_order_id == exchange_order_id,
                )
            )
            return _to_order_snapshot(row) if row is not None else None

    async def insert_order(
        self,
        request: OrderRequest,
        *,
        local_order_id: str,
        request_id: str,
        idempotency_key: str,
        client_order_id: str,
        status: OrderStatus = OrderStatus.PENDING_NEW,
        now_ms: int | None = None,
    ) -> OrderSnapshot:
        """插入订单；幂等键冲突时返回已存在订单。"""
        timestamp = now_ms if now_ms is not None else utc_now_ms()
        async with self._session_factory() as session:
            row = TradeOrder(
                local_order_id=local_order_id,
                exchange_id=self.exchange_id,
                account_id=self.account_id,
                exchange_order_id=None,
                client_order_id=client_order_id,
                idempotency_key=idempotency_key,
                request_id=request_id,
                symbol=request.symbol,
                side=request.side.value,
                position_side=request.position_side.value,
                order_type=request.order_type.value,
                status=status.value,
                margin_mode=request.margin_mode,
                time_in_force=request.time_in_force.value,
                strategy_id=request.strategy_id,
                price=request.price,
                volume=request.volume,
                filled_volume=Decimal("0"),
                avg_price=Decimal("0"),
                reduce_only=request.reduce_only,
                error_message=None,
                created_at_ms=timestamp,
                updated_at_ms=timestamp,
                submitted_at_ms=None,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                existing = await session.scalar(
                    select(TradeOrder).where(TradeOrder.idempotency_key == idempotency_key)
                )
                if existing is None:
                    raise
                return _to_order_snapshot(existing)
            return _to_order_snapshot(row)

    async def update_order(
        self,
        local_order_id: str,
        *,
        status: OrderStatus | None = None,
        exchange_order_id: str | None = None,
        filled_volume: Decimal | None = None,
        avg_price: Decimal | None = None,
        error_message: str | object | None = _UNSET,
        submitted_at_ms: int | None = None,
        now_ms: int | None = None,
    ) -> OrderSnapshot:
        """更新订单字段并返回最新快照。"""
        async with self._session_factory() as session:
            row = await session.get(TradeOrder, local_order_id)
            if row is None:
                raise KeyError(f"订单不存在: {local_order_id}")
            if status is not None:
                row.status = status.value
            if exchange_order_id is not None:
                row.exchange_order_id = exchange_order_id
            if filled_volume is not None:
                row.filled_volume = filled_volume
            if avg_price is not None:
                row.avg_price = avg_price
            if error_message is not _UNSET:
                row.error_message = (
                    error_message
                    if isinstance(error_message, str) or error_message is None
                    else str(error_message)
                )
            if submitted_at_ms is not None:
                row.submitted_at_ms = submitted_at_ms
            row.updated_at_ms = now_ms if now_ms is not None else utc_now_ms()
            await session.commit()
            return _to_order_snapshot(row)

    async def list_open_orders(self) -> list[OrderSnapshot]:
        """列出本地仍可能存活的订单。"""
        open_statuses = [status.value for status in OrderStatus if status.is_open]
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(TradeOrder)
                .where(
                    TradeOrder.exchange_id == self.exchange_id,
                    TradeOrder.account_id == self.account_id,
                    TradeOrder.status.in_(open_statuses),
                )
                .order_by(TradeOrder.created_at_ms)
            )
            return [_to_order_snapshot(row) for row in rows]

    async def list_orders(self, *, limit: int = 100) -> list[OrderSnapshot]:
        """按时间倒序列出订单。"""
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(TradeOrder)
                .where(
                    TradeOrder.exchange_id == self.exchange_id,
                    TradeOrder.account_id == self.account_id,
                )
                .order_by(TradeOrder.created_at_ms.desc())
                .limit(limit)
            )
            return [_to_order_snapshot(row) for row in rows]

    async def list_orders_pending_fills(
        self, *, since_ms: int, limit: int = 20
    ) -> list[OrderSnapshot]:
        """列出已成交但尚未落库成交明细的订单。

        盈亏分析依赖 ``trade_fill``；订单状态同步只更新成交量，因此需要
        按订单回拉成交明细并幂等落库。

        Args:
            since_ms: 只补录该时间之后创建的订单（交易所详情通常只保留几天）。
            limit: 单次最多补录的订单数。

        Returns:
            待补录成交的订单快照，最新的在前。
        """
        async with self._session_factory() as session:
            has_fill = (
                select(TradeFill.id)
                .where(TradeFill.local_order_id == TradeOrder.local_order_id)
                .exists()
            )
            rows = await session.scalars(
                select(TradeOrder)
                .where(
                    TradeOrder.exchange_id == self.exchange_id,
                    TradeOrder.account_id == self.account_id,
                    TradeOrder.filled_volume > 0,
                    TradeOrder.status.in_(["filled", "partially_filled"]),
                    TradeOrder.created_at_ms >= since_ms,
                    ~has_fill,
                )
                .order_by(TradeOrder.created_at_ms.desc())
                .limit(limit)
            )
            return [_to_order_snapshot(row) for row in rows]

    # ------------------------------------------------------------------
    # 成交
    # ------------------------------------------------------------------
    async def add_fill(
        self,
        *,
        local_order_id: str,
        order: OrderSnapshot,
        fill: FillSnapshot,
    ) -> bool:
        """写入成交；重复的交易所成交 ID 返回 False。"""
        async with self._session_factory() as session:
            row = TradeFill(
                exchange_id=self.exchange_id,
                account_id=self.account_id,
                exchange_trade_id=fill.exchange_trade_id,
                exchange_order_id=fill.exchange_order_id or order.exchange_order_id,
                local_order_id=local_order_id,
                strategy_id=fill.strategy_id or order.strategy_id,
                symbol=fill.symbol or order.symbol,
                side=fill.side.value,
                position_side=fill.position_side.value,
                price=fill.price,
                volume=fill.volume,
                fee=fill.fee,
                fee_currency=fill.fee_currency,
                realized_pnl=fill.realized_pnl,
                created_at_ms=fill.created_at_ms,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                return False
            return True

    async def list_fills(self, local_order_id: str) -> list[FillSnapshot]:
        """列出某订单的成交。"""
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(TradeFill)
                .where(
                    TradeFill.exchange_id == self.exchange_id,
                    TradeFill.account_id == self.account_id,
                    TradeFill.local_order_id == local_order_id,
                )
                .order_by(TradeFill.created_at_ms)
            )
            return [_to_fill_snapshot(row) for row in rows]

    async def list_fills_by_strategies(
        self, strategy_ids: Sequence[str]
    ) -> dict[str, list[FillSnapshot]]:
        """批量按 ``strategy_id`` 查询成交明细，供策略归因与盈亏覆盖率汇总。"""
        ids = [sid for sid in strategy_ids if sid]
        if not ids:
            return {}
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(TradeFill)
                .where(
                    TradeFill.exchange_id == self.exchange_id,
                    TradeFill.account_id == self.account_id,
                    TradeFill.strategy_id.in_(ids),
                )
                .order_by(TradeFill.created_at_ms)
            )
            grouped: dict[str, list[FillSnapshot]] = {}
            for row in rows:
                snap = _to_fill_snapshot(row)
                if snap.strategy_id:
                    grouped.setdefault(snap.strategy_id, []).append(snap)
            return grouped

    async def fee_totals_by_order(self, local_order_ids: Sequence[str]) -> dict[str, Decimal]:
        """按订单汇总成交手续费，供订单列表直接展示。"""
        ids = [order_id for order_id in local_order_ids if order_id]
        if not ids:
            return {}
        async with self._session_factory() as session:
            rows = await session.execute(
                select(TradeFill.local_order_id, func.sum(TradeFill.fee))
                .where(
                    TradeFill.exchange_id == self.exchange_id,
                    TradeFill.account_id == self.account_id,
                    TradeFill.local_order_id.in_(ids),
                )
                .group_by(TradeFill.local_order_id)
            )
            # SUM 会带出 Numeric 存储尾差（如 0.050000000000000003），统一清理。
            return {order_id: clean_decimal(total or 0) for order_id, total in rows}

    async def realized_pnl_totals(self, since_ms: int = 0) -> tuple[Decimal, Decimal, int]:
        """汇总成交的已实现盈亏、手续费与成交笔数。

        累计盈亏必须与资金划转无关：权益快照的差值会把充入/划出的本金
        也算成盈亏，而成交口径天然免疫资金划转。

        Args:
            since_ms: 起始时间（UTC 毫秒，含），默认 0 表示全历史。

        Returns:
            ``(已实现盈亏, 手续费, 成交笔数)``；没有成交时金额均为 0、笔数为 0。
            笔数用于区分「从未成交」与「盈亏恰好为 0」。
        """
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(
                        func.sum(TradeFill.realized_pnl),
                        func.sum(TradeFill.fee),
                        func.count(TradeFill.id),
                    ).where(
                        TradeFill.exchange_id == self.exchange_id,
                        TradeFill.account_id == self.account_id,
                        TradeFill.created_at_ms >= since_ms,
                    )
                )
            ).one()
        realized, fees, count = row
        # SUM 会带出 Numeric 存储尾差（如 0.050000000000000003），统一清理。
        return clean_decimal(realized or 0), clean_decimal(fees or 0), int(count or 0)

    async def list_fills_since(self, since_ms: int) -> list[FillSnapshot]:
        """列出指定时间之后的成交，供盈亏分析汇总。

        Args:
            since_ms: 起始时间（UTC 毫秒，含）。

        Returns:
            按成交时间升序排列的成交快照。
        """
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(TradeFill)
                .where(
                    TradeFill.exchange_id == self.exchange_id,
                    TradeFill.account_id == self.account_id,
                    TradeFill.created_at_ms >= since_ms,
                )
                .order_by(TradeFill.created_at_ms)
            )
            return [_to_fill_snapshot(row) for row in rows]

    # ------------------------------------------------------------------
    # 持仓
    # ------------------------------------------------------------------
    async def upsert_position(self, position: PositionSnapshot) -> PositionSnapshot:
        """按交易所 + 交易对 + 方向 + 保证金模式写入或更新持仓。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(TradePosition).where(
                    TradePosition.exchange_id == self.exchange_id,
                    TradePosition.account_id == self.account_id,
                    TradePosition.symbol == position.symbol,
                    TradePosition.position_side == position.position_side.value,
                    TradePosition.margin_mode == position.margin_mode,
                )
            )
            if row is None:
                row = TradePosition(
                    exchange_id=self.exchange_id,
                    account_id=self.account_id,
                    symbol=position.symbol,
                    position_side=position.position_side.value,
                    margin_mode=position.margin_mode,
                    direction=position.direction,
                    volume=position.volume,
                    available=position.available,
                    entry_price=position.entry_price,
                    mark_price=position.mark_price,
                    unrealized_pnl=position.unrealized_pnl,
                    leverage=position.leverage,
                    liquidation_price=position.liquidation_price,
                    notional=position.notional,
                    initial_margin=position.initial_margin,
                    profit_rate=position.profit_rate,
                    margin_rate=position.margin_rate,
                    updated_at_ms=position.updated_at_ms,
                )
                session.add(row)
            else:
                row.direction = position.direction
                row.volume = position.volume
                row.available = position.available
                row.entry_price = position.entry_price
                row.mark_price = position.mark_price
                row.unrealized_pnl = position.unrealized_pnl
                row.leverage = position.leverage
                row.liquidation_price = position.liquidation_price
                row.notional = position.notional
                row.initial_margin = position.initial_margin
                row.profit_rate = position.profit_rate
                row.margin_rate = position.margin_rate
                row.updated_at_ms = position.updated_at_ms
            await session.commit()
            return _to_position_snapshot(row)

    async def list_positions(self) -> list[PositionSnapshot]:
        """列出当前持仓。"""
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(TradePosition)
                .where(
                    TradePosition.exchange_id == self.exchange_id,
                    TradePosition.account_id == self.account_id,
                )
                .order_by(TradePosition.symbol, TradePosition.position_side)
            )
            return [_to_position_snapshot(row) for row in rows]

    async def replace_positions(
        self, positions: Sequence[PositionSnapshot]
    ) -> list[PositionSnapshot]:
        """用交易所快照替换本地持仓，清除已平仓记录。"""
        async with self._session_factory() as session:
            await session.execute(
                delete(TradePosition).where(
                    TradePosition.exchange_id == self.exchange_id,
                    TradePosition.account_id == self.account_id,
                )
            )
            for position in positions:
                session.add(
                    TradePosition(
                        exchange_id=self.exchange_id,
                        account_id=self.account_id,
                        symbol=position.symbol,
                        position_side=position.position_side.value,
                        margin_mode=position.margin_mode,
                        direction=position.direction,
                        volume=position.volume,
                        available=position.available,
                        entry_price=position.entry_price,
                        mark_price=position.mark_price,
                        unrealized_pnl=position.unrealized_pnl,
                        leverage=position.leverage,
                        liquidation_price=position.liquidation_price,
                        notional=position.notional,
                        initial_margin=position.initial_margin,
                        profit_rate=position.profit_rate,
                        margin_rate=position.margin_rate,
                        updated_at_ms=position.updated_at_ms,
                    )
                )
            await session.commit()
        return list(positions)

    # ------------------------------------------------------------------
    # 账户
    # ------------------------------------------------------------------
    async def add_account_snapshot(self, account: AccountSnapshot) -> None:
        """追加账户余额快照。"""
        async with self._session_factory() as session:
            session.add(
                TradeAccountSnapshot(
                    exchange_id=self.exchange_id,
                    account_id=self.account_id,
                    currency=account.currency,
                    equity=account.equity,
                    available=account.available,
                    margin=account.margin,
                    unrealized_pnl=account.unrealized_pnl,
                    updated_at_ms=account.updated_at_ms,
                )
            )
            await session.commit()

    async def latest_account(self) -> AccountSnapshot | None:
        """读取最近一次账户快照。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(TradeAccountSnapshot)
                .where(
                    TradeAccountSnapshot.exchange_id == self.exchange_id,
                    TradeAccountSnapshot.account_id == self.account_id,
                )
                .order_by(TradeAccountSnapshot.updated_at_ms.desc(), TradeAccountSnapshot.id.desc())
                .limit(1)
            )
            return _to_account_snapshot(row) if row is not None else None

    async def first_account_equity(self) -> Decimal | None:
        """读取首笔账户权益，作为累计盈亏的起点。

        Note:
            权益为 0 的快照不参与计算：旧版解析在逐仓账户上会把权益读成 0，
            如果把它当起点，累计盈亏会变成本金全额。
        """
        async with self._session_factory() as session:
            return await session.scalar(
                select(TradeAccountSnapshot.equity)
                .where(
                    TradeAccountSnapshot.exchange_id == self.exchange_id,
                    TradeAccountSnapshot.account_id == self.account_id,
                    TradeAccountSnapshot.equity > 0,
                )
                .order_by(TradeAccountSnapshot.updated_at_ms, TradeAccountSnapshot.id)
                .limit(1)
            )

    async def account_equity_at_or_before(self, timestamp_ms: int) -> Decimal | None:
        """读取指定时间之前最近一笔权益，作为区间盈亏起点。

        Args:
            timestamp_ms: 起始时间（UTC 毫秒）。

        Returns:
            权益金额；没有有效快照时返回 None。权益为 0 的异常快照会被忽略。
        """
        async with self._session_factory() as session:
            return await session.scalar(
                select(TradeAccountSnapshot.equity)
                .where(
                    TradeAccountSnapshot.exchange_id == self.exchange_id,
                    TradeAccountSnapshot.account_id == self.account_id,
                    TradeAccountSnapshot.updated_at_ms <= timestamp_ms,
                    TradeAccountSnapshot.equity > 0,
                )
                .order_by(TradeAccountSnapshot.updated_at_ms.desc(), TradeAccountSnapshot.id.desc())
                .limit(1)
            )

    # ------------------------------------------------------------------
    # 事件
    # ------------------------------------------------------------------
    async def append_event(
        self,
        event_type: str,
        payload: Mapping[str, Any] | None = None,
        *,
        local_order_id: str | None = None,
        now_ms: int | None = None,
    ) -> str:
        """追加交易事件并返回事件 ID。"""
        event_id = f"evt_{uuid.uuid4().hex}"
        async with self._session_factory() as session:
            session.add(
                TradeEvent(
                    event_id=event_id,
                    exchange_id=self.exchange_id,
                    account_id=self.account_id,
                    local_order_id=local_order_id,
                    event_type=event_type,
                    payload_json=json.dumps(payload or {}, ensure_ascii=False, default=str),
                    created_at_ms=now_ms if now_ms is not None else utc_now_ms(),
                )
            )
            await session.commit()
        return event_id

    async def list_events(
        self,
        *,
        local_order_id: str | None = None,
        limit: int = 100,
        exclude_routine: bool = False,
    ) -> list[dict[str, Any]]:
        """按时间倒序列出交易事件，可排除高频周期快照。

        事件携带关联订单的交易对（顶层 ``symbol``），便于日志页直接筛选展示；
        订单行缺失时回退使用负载内的 ``symbol``。
        """
        routine_types = {"account_updated", "position_updated", "reconciled"}
        async with self._session_factory() as session:
            statement = (
                select(TradeEvent, TradeOrder.symbol)
                .outerjoin(TradeOrder, TradeEvent.local_order_id == TradeOrder.local_order_id)
                .where(
                    TradeEvent.exchange_id == self.exchange_id,
                    TradeEvent.account_id == self.account_id,
                )
                .order_by(TradeEvent.created_at_ms.desc(), TradeEvent.id.desc())
            )
            if local_order_id is not None:
                statement = statement.where(TradeEvent.local_order_id == local_order_id)
            if exclude_routine:
                statement = statement.where(TradeEvent.event_type.not_in(routine_types))
            rows = await session.execute(statement.limit(limit))
            events: list[dict[str, Any]] = []
            for event, order_symbol in rows:
                payload: dict[str, Any] = json.loads(event.payload_json)
                events.append(
                    {
                        "event_id": event.event_id,
                        "local_order_id": event.local_order_id,
                        "category": "trade",
                        "event_type": event.event_type,
                        "payload": payload,
                        "symbol": order_symbol or payload.get("symbol"),
                        "created_at_ms": event.created_at_ms,
                    }
                )
            return events


__all__ = ["TradingRepository"]
