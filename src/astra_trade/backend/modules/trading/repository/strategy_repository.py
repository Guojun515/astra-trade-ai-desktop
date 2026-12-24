"""策略仓储。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.trading.models.entity import (
    StrategyDirectConfig,
    StrategyExecution,
    StrategyGridConfig,
    StrategyInfo,
)
from astra_trade.common.domain.risk import TakeProfitMode
from astra_trade.common.domain.strategy import (
    DirectConfig,
    GridConfig,
    GridMode,
    StrategyDefinition,
    StrategyEventType,
    StrategyMode,
    StrategySource,
    StrategyStatus,
)
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.time import utc_now_ms


class StrategyRepository(BaseRepository[StrategyInfo]):
    """策略配置、状态与执行记录仓储。"""

    model = StrategyInfo

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        account_id: int | None = None,
    ) -> None:
        """绑定会话工厂；account_id 为空时查询全部账户。"""
        super().__init__(session_factory)
        self._session_factory = session_factory
        self.account_id = account_id

    async def create(self, strategy: StrategyDefinition) -> StrategyDefinition:
        """创建策略及其模式配置。"""
        now_ms = strategy.created_at_ms or utc_now_ms()
        async with self._session_factory() as session:
            row = StrategyInfo(
                strategy_id=strategy.strategy_id,
                name=strategy.name,
                exchange_id=strategy.exchange_id,
                account_id=strategy.account_id,
                source=strategy.source.value,
                source_execution_id=strategy.source_execution_id,
                source_decision_id=strategy.source_decision_id,
                idempotency_key=strategy.idempotency_key,
                symbol=strategy.symbol,
                mode=strategy.mode.value,
                status=strategy.status.value,
                budget=strategy.budget,
                stop_loss_enabled=strategy.stop_loss_enabled,
                error=strategy.error,
                created_at_ms=now_ms,
                updated_at_ms=now_ms,
            )
            session.add(row)
            # 子表外键指向 strategy_info，但模型之间没有 ORM relationship，
            # SQLAlchemy 不保证按外键依赖排序 INSERT；先 flush 父行再写子表，
            # 否则开启 PRAGMA foreign_keys=ON 时会触发 FOREIGN KEY constraint failed。
            try:
                await session.flush()
                if strategy.direct is not None:
                    session.add(_direct_row(strategy.strategy_id, strategy.direct))
                if strategy.grid is not None:
                    session.add(_grid_row(strategy.strategy_id, strategy.grid))
                await session.commit()
            except IntegrityError:
                await session.rollback()
                if strategy.idempotency_key:
                    existing = await self.get_by_idempotency_key(strategy.idempotency_key)
                    if existing is not None:
                        return existing
                raise
        await self.append_execution(
            strategy.strategy_id,
            StrategyEventType.CREATED,
            message=f"{strategy.mode.value} {strategy.symbol}",
        )
        return await self.get(strategy.strategy_id) or strategy

    async def get_by_idempotency_key(self, key: str) -> StrategyDefinition | None:
        """按创建幂等键读取策略。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(StrategyInfo).where(StrategyInfo.idempotency_key == key)
            )
            if row is None:
                return None
        return await self.get(row.strategy_id)

    async def get(self, strategy_id: str) -> StrategyDefinition | None:
        """读取策略完整定义。"""
        async with self._session_factory() as session:
            row = await session.get(StrategyInfo, strategy_id)
            if row is None:
                return None
            direct: DirectConfig | None = None
            grid: GridConfig | None = None
            source = StrategySource(row.source)
            if row.mode == StrategyMode.DIRECT.value:
                direct_row = await session.get(StrategyDirectConfig, strategy_id)
                if direct_row is not None:
                    direct = DirectConfig(
                        direction=direct_row.direction,
                        amount=direct_row.amount,
                        leverage=direct_row.leverage,
                        contract_size=direct_row.contract_size,
                        take_profit_mode=_strategy_take_profit_mode(
                            direct_row.take_profit_mode, source
                        ),
                        take_profit_distance=direct_row.take_profit_distance,
                        price_tick=direct_row.price_tick,
                        min_volume=direct_row.min_volume,
                        entry_type=direct_row.entry_type or "market",
                        entry_price=direct_row.entry_price,
                        stop_loss_price=direct_row.stop_loss_price,
                        target1_price=direct_row.target1_price,
                        target2_price=direct_row.target2_price,
                        expire_at_ms=direct_row.expire_at_ms,
                        entry_drift_ceiling=direct_row.entry_drift_ceiling,
                        signal_id=direct_row.signal_id,
                        pending_order_id=direct_row.pending_order_id,
                    )
            else:
                grid_row = await session.get(StrategyGridConfig, strategy_id)
                if grid_row is not None:
                    grid = GridConfig(
                        grid_mode=GridMode(grid_row.grid_mode),
                        lower_price=grid_row.lower_price,
                        upper_price=grid_row.upper_price,
                        grid_count=grid_row.grid_count,
                        quantity_per_grid=grid_row.quantity_per_grid,
                        contract_size=grid_row.contract_size,
                        price_tick=grid_row.price_tick,
                        take_profit_mode=_strategy_take_profit_mode(
                            grid_row.take_profit_mode, source
                        ),
                        take_profit_distance=grid_row.take_profit_distance,
                        stop_atr_multiplier=grid_row.stop_atr_multiplier,
                        max_position_amount=grid_row.max_position_amount,
                    )
            return _to_definition(row, direct=direct, grid=grid)

    async def list_strategies(self, *, limit: int = 100) -> list[StrategyDefinition]:
        """按创建时间倒序列出策略。

        Note:
            状态同步会把一批策略的 ``updated_at_ms`` 写成同一个值，仅按它排序
            时并列行只能落回插入顺序，列表看起来是正序；而卡片摘要展示的是
            创建时间，因此以创建时间倒序为主键，并用 ``strategy_id`` 兜底，
            保证同一毫秒创建时顺序也稳定。
        """
        async with self._session_factory() as session:
            statement = select(StrategyInfo).order_by(
                StrategyInfo.created_at_ms.desc(),
                StrategyInfo.strategy_id.desc(),
            )
            if self.account_id is not None:
                statement = statement.where(StrategyInfo.account_id == self.account_id)
            rows = await session.scalars(statement.limit(limit))
            result: list[StrategyDefinition] = []
            for row in rows:
                item = await self.get(row.strategy_id)
                if item is not None:
                    result.append(item)
            return result

    async def list_running(self) -> list[StrategyDefinition]:
        """列出 running 状态的策略。"""
        async with self._session_factory() as session:
            statement = select(StrategyInfo).where(
                StrategyInfo.status == StrategyStatus.RUNNING.value
            )
            if self.account_id is not None:
                statement = statement.where(StrategyInfo.account_id == self.account_id)
            rows = await session.scalars(statement)
            result: list[StrategyDefinition] = []
            for row in rows:
                item = await self.get(row.strategy_id)
                if item is not None:
                    result.append(item)
            return result

    async def list_pending_entry(self) -> list[StrategyDefinition]:
        """列出 pending_entry（限价等待入场）状态的策略。"""
        async with self._session_factory() as session:
            statement = select(StrategyInfo).where(
                StrategyInfo.status == StrategyStatus.PENDING_ENTRY.value
            )
            if self.account_id is not None:
                statement = statement.where(StrategyInfo.account_id == self.account_id)
            rows = await session.scalars(statement)
            result: list[StrategyDefinition] = []
            for row in rows:
                item = await self.get(row.strategy_id)
                if item is not None:
                    result.append(item)
            return result

    async def sync_budget(self, budgets: Decimal | Mapping[str, Decimal]) -> int:
        """按交易对把策略预算同步为风控单策略最大名义仓位。

        Args:
            budgets: 传入单个金额时对全账户策略生效；传入 ``{symbol: 金额}``
                时按策略交易对分别取对应上限，未列出的交易对保持原值。

        Returns:
            实际发生变化的策略数量。
        """
        async with self._session_factory() as session:
            statement = select(StrategyInfo)
            if self.account_id is not None:
                statement = statement.where(StrategyInfo.account_id == self.account_id)
            rows = list(await session.scalars(statement))
            updated = 0
            for row in rows:
                # 传入单个金额时对所有策略生效；传入映射时未列出的交易对保持原值。
                target = budgets.get(row.symbol) if isinstance(budgets, Mapping) else budgets
                if target is None or row.budget == target:
                    continue
                row.budget = target
                updated += 1
            if updated:
                await session.commit()
            return updated

    async def update_status(
        self,
        strategy_id: str,
        status: StrategyStatus,
        *,
        error: str = "",
    ) -> StrategyDefinition:
        """更新策略状态。"""
        async with self._session_factory() as session:
            row = await session.get(StrategyInfo, strategy_id)
            if row is None:
                raise KeyError(f"策略不存在: {strategy_id}")
            row.status = status.value
            row.error = error
            row.updated_at_ms = utc_now_ms()
            await session.commit()
        updated = await self.get(strategy_id)
        if updated is None:
            raise KeyError(f"策略不存在: {strategy_id}")
        return updated

    async def update_config(
        self,
        strategy_id: str,
        *,
        name: str | None = None,
        budget: Decimal | None = None,
        direct: DirectConfig | None = None,
        grid: GridConfig | None = None,
    ) -> StrategyDefinition:
        """更新策略名称、预算或模式参数。"""
        async with self._session_factory() as session:
            row = await session.get(StrategyInfo, strategy_id)
            if row is None:
                raise KeyError(f"策略不存在: {strategy_id}")
            if name is not None:
                row.name = name
            if budget is not None:
                row.budget = budget
            row.updated_at_ms = utc_now_ms()
            if direct is not None:
                direct_row = await session.get(StrategyDirectConfig, strategy_id)
                if direct_row is None:
                    raise KeyError(f"DIRECT 配置不存在: {strategy_id}")
                _apply_direct(direct_row, direct)
            if grid is not None:
                grid_row = await session.get(StrategyGridConfig, strategy_id)
                if grid_row is None:
                    raise KeyError(f"GRID 配置不存在: {strategy_id}")
                _apply_grid(grid_row, grid)
            await session.commit()
        updated = await self.get(strategy_id)
        if updated is None:
            raise KeyError(f"策略不存在: {strategy_id}")
        return updated

    async def append_execution(
        self,
        strategy_id: str,
        event_type: StrategyEventType,
        *,
        status: str = "",
        message: str = "",
        payload: Mapping[str, Any] | None = None,
        created_at_ms: int | None = None,
    ) -> str:
        """追加策略执行记录。"""
        execution_id = new_id("exec")
        async with self._session_factory() as session:
            session.add(
                StrategyExecution(
                    execution_id=execution_id,
                    strategy_id=strategy_id,
                    event_type=event_type.value,
                    status=status,
                    message=message,
                    payload_json=json.dumps(payload or {}, ensure_ascii=False, default=str),
                    created_at_ms=created_at_ms if created_at_ms is not None else utc_now_ms(),
                )
            )
            await session.commit()
        return execution_id

    async def list_executions(self, strategy_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        """按时间倒序列出策略执行记录。"""
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(StrategyExecution)
                .where(StrategyExecution.strategy_id == strategy_id)
                .order_by(StrategyExecution.created_at_ms.desc(), StrategyExecution.id.desc())
                .limit(limit)
            )
            return [
                {
                    "execution_id": row.execution_id,
                    "strategy_id": row.strategy_id,
                    "event_type": row.event_type,
                    "status": row.status,
                    "message": row.message,
                    "payload": json.loads(row.payload_json),
                    "created_at_ms": row.created_at_ms,
                }
                for row in rows
            ]

    async def latest_fill_times(self, strategy_ids: Sequence[str]) -> dict[str, int]:
        """批量查询策略最近一次成交时间（毫秒时间戳）。"""
        ids = [str(sid) for sid in strategy_ids if str(sid)]
        if not ids:
            return {}
        fill_events = (
            StrategyEventType.FILLED.value,
            StrategyEventType.POSITION_OPENED.value,
        )
        async with self._session_factory() as session:
            rows = await session.execute(
                select(
                    StrategyExecution.strategy_id,
                    func.max(StrategyExecution.created_at_ms),
                )
                .where(
                    StrategyExecution.strategy_id.in_(ids),
                    StrategyExecution.event_type.in_(fill_events),
                )
                .group_by(StrategyExecution.strategy_id)
            )
            return {str(sid): int(ts) for sid, ts in rows if ts is not None}

    async def list_recent_executions(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """按账户读取最近策略执行记录，并附带策略名称与交易对。"""
        async with self._session_factory() as session:
            statement = (
                select(StrategyExecution, StrategyInfo.name, StrategyInfo.symbol)
                .join(StrategyInfo, StrategyInfo.strategy_id == StrategyExecution.strategy_id)
                .order_by(StrategyExecution.created_at_ms.desc(), StrategyExecution.id.desc())
                .limit(limit)
            )
            if self.account_id is not None:
                statement = statement.where(StrategyInfo.account_id == self.account_id)
            rows = await session.execute(statement)
            return [
                {
                    "event_id": row.execution_id,
                    "category": "strategy",
                    "strategy_id": row.strategy_id,
                    "strategy_name": name,
                    "symbol": symbol,
                    "event_type": row.event_type,
                    "status": row.status,
                    "message": row.message,
                    "payload": json.loads(row.payload_json),
                    "created_at_ms": row.created_at_ms,
                }
                for row, name, symbol in rows
            ]

    async def has_running_on_symbol(
        self, symbol: str, *, exclude_strategy_id: str | None = None
    ) -> bool:
        """判断同一交易对是否已有运行中的策略。"""
        async with self._session_factory() as session:
            statement = select(StrategyInfo).where(
                StrategyInfo.symbol == symbol,
                StrategyInfo.status.in_(
                    [
                        StrategyStatus.RUNNING.value,
                        StrategyStatus.STARTING.value,
                        StrategyStatus.PENDING_ENTRY.value,
                    ]
                ),
            )
            if exclude_strategy_id is not None:
                statement = statement.where(StrategyInfo.strategy_id != exclude_strategy_id)
            if self.account_id is not None:
                statement = statement.where(StrategyInfo.account_id == self.account_id)
            row = await session.scalar(statement.limit(1))
            return row is not None

    async def list_orphan_stopped_strategies(self) -> list[dict[str, Any]]:
        """查找 ``status = stopped`` 但最新事件不是 ``stopped``/``position_closed`` 的孤儿策略。"""
        async with self._session_factory() as session:
            stmt = select(StrategyInfo).where(StrategyInfo.status == StrategyStatus.STOPPED.value)
            if self.account_id is not None:
                stmt = stmt.where(StrategyInfo.account_id == self.account_id)
            stopped_rows = list(await session.scalars(stmt.order_by(StrategyInfo.updated_at_ms)))
            orphans: list[dict[str, Any]] = []
            for strat in stopped_rows:
                last_ev = await session.scalar(
                    select(StrategyExecution)
                    .where(StrategyExecution.strategy_id == strat.strategy_id)
                    .order_by(StrategyExecution.created_at_ms.desc(), StrategyExecution.id.desc())
                    .limit(1)
                )
                last_type = last_ev.event_type if last_ev is not None else None
                if last_type in {
                    StrategyEventType.STOPPED.value,
                    StrategyEventType.POSITION_CLOSED.value,
                }:
                    continue
                orphans.append(
                    {
                        "strategy_id": strat.strategy_id,
                        "symbol": strat.symbol,
                        "exchange_id": strat.exchange_id,
                        "account_id": strat.account_id,
                        "status": strat.status,
                        "updated_at_ms": strat.updated_at_ms,
                        "last_event_type": last_type,
                        "last_event_at_ms": last_ev.created_at_ms if last_ev is not None else None,
                    }
                )
            return orphans


def _strategy_take_profit_mode(value: str, source: StrategySource) -> TakeProfitMode:
    """兼容旧版 Agent 策略的 NONE 配置，读取时按 AGENT 模式处理。"""
    mode = TakeProfitMode(value)
    if source is StrategySource.AGENT and mode is TakeProfitMode.NONE:
        return TakeProfitMode.AGENT
    return mode


def _direct_row(strategy_id: str, config: DirectConfig) -> StrategyDirectConfig:
    """构造 DIRECT 配置行。"""
    return StrategyDirectConfig(
        strategy_id=strategy_id,
        direction=config.direction,
        amount=config.amount,
        leverage=config.leverage,
        contract_size=config.contract_size,
        take_profit_mode=config.take_profit_mode.value,
        take_profit_distance=config.take_profit_distance,
        price_tick=config.price_tick,
        min_volume=config.min_volume,
        entry_type=config.entry_type,
        entry_price=config.entry_price,
        stop_loss_price=config.stop_loss_price,
        target1_price=config.target1_price,
        target2_price=config.target2_price,
        expire_at_ms=config.expire_at_ms,
        entry_drift_ceiling=config.entry_drift_ceiling,
        signal_id=config.signal_id,
        pending_order_id=config.pending_order_id,
    )


def _grid_row(strategy_id: str, config: GridConfig) -> StrategyGridConfig:
    """构造 GRID 配置行。"""
    return StrategyGridConfig(
        strategy_id=strategy_id,
        grid_mode=config.grid_mode.value,
        lower_price=config.lower_price,
        upper_price=config.upper_price,
        grid_count=config.grid_count,
        quantity_per_grid=config.quantity_per_grid,
        contract_size=config.contract_size,
        price_tick=config.price_tick,
        take_profit_mode=config.take_profit_mode.value,
        take_profit_distance=config.take_profit_distance,
        stop_atr_multiplier=config.stop_atr_multiplier,
        max_position_amount=config.max_position_amount,
    )


def _apply_direct(row: StrategyDirectConfig, config: DirectConfig) -> None:
    """把新配置写入 DIRECT 行。"""
    row.direction = config.direction
    row.amount = config.amount
    row.leverage = config.leverage
    row.contract_size = config.contract_size
    row.take_profit_mode = config.take_profit_mode.value
    row.take_profit_distance = config.take_profit_distance
    row.price_tick = config.price_tick
    row.min_volume = config.min_volume
    row.entry_type = config.entry_type
    row.entry_price = config.entry_price
    row.stop_loss_price = config.stop_loss_price
    row.target1_price = config.target1_price
    row.target2_price = config.target2_price
    row.expire_at_ms = config.expire_at_ms
    row.entry_drift_ceiling = config.entry_drift_ceiling
    row.signal_id = config.signal_id
    row.pending_order_id = config.pending_order_id


def _apply_grid(row: StrategyGridConfig, config: GridConfig) -> None:
    """把新配置写入 GRID 行。"""
    row.grid_mode = config.grid_mode.value
    row.lower_price = config.lower_price
    row.upper_price = config.upper_price
    row.grid_count = config.grid_count
    row.quantity_per_grid = config.quantity_per_grid
    row.contract_size = config.contract_size
    row.price_tick = config.price_tick
    row.take_profit_mode = config.take_profit_mode.value
    row.take_profit_distance = config.take_profit_distance
    row.stop_atr_multiplier = config.stop_atr_multiplier
    row.max_position_amount = config.max_position_amount


def _to_definition(
    row: StrategyInfo,
    *,
    direct: DirectConfig | None,
    grid: GridConfig | None,
) -> StrategyDefinition:
    """把 ORM 行转换为领域模型。"""
    return StrategyDefinition(
        strategy_id=row.strategy_id,
        name=row.name,
        exchange_id=row.exchange_id,
        account_id=row.account_id,
        source=StrategySource(row.source),
        source_execution_id=row.source_execution_id,
        source_decision_id=row.source_decision_id,
        idempotency_key=row.idempotency_key,
        symbol=row.symbol,
        mode=StrategyMode(row.mode),
        status=StrategyStatus(row.status),
        budget=row.budget,
        stop_loss_enabled=row.stop_loss_enabled,
        direct=direct,
        grid=grid,
        created_at_ms=row.created_at_ms,
        updated_at_ms=row.updated_at_ms,
        error=row.error,
    )


__all__ = ["StrategyRepository"]
