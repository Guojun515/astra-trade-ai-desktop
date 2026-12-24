"""GRID 网格交易引擎。

负责：网格挂单、成交补单、整体止损、调整与退出。
所有订单通过 :class:`GridTradingPort` 进入统一交易引擎。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

import structlog

from astra_trade.backend.infra.ports import MarketData, SignalStatusUpdater
from astra_trade.backend.modules.exchange.service import LeverageConfigService
from astra_trade.backend.modules.trading.common.attribution import (
    ExcursionTracker,
    build_excursion_fields,
    classify_exit_cause,
    summarize_fills,
    summarize_strategy_totals,
)
from astra_trade.backend.modules.trading.engine.grid.calculator import (
    GridLevel,
    GridPlan,
    calculate_grid,
)
from astra_trade.backend.modules.trading.engine.grid.order_ref import GridOrderRef
from astra_trade.backend.modules.trading.engine.grid.trading_port import GridTradingPort
from astra_trade.backend.modules.trading.repository import StrategyRepository
from astra_trade.backend.modules.trading.service import RiskManager
from astra_trade.common.domain.risk import ProtectionStatus
from astra_trade.common.domain.strategy import (
    GridConfig,
    GridMode,
    StrategyDefinition,
    StrategyEventType,
    StrategyMode,
    StrategyStatus,
    StrategyValidationError,
)
from astra_trade.common.domain.trading import OrderSnapshot
from astra_trade.common.utils.money import money_text
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)


class GridStrategyEngine:
    """三种网格模式的运行、补单、调整与整体止损。"""

    def __init__(
        self,
        repository: StrategyRepository,
        trading: GridTradingPort,
        risk: RiskManager,
        market: MarketData,
        order_repository: Any | None = None,
        leverage: LeverageConfigService | None = None,
        signal_status: SignalStatusUpdater | None = None,
        excursion_tracker: ExcursionTracker | None = None,
    ) -> None:
        """绑定仓储、交易端口、风控、行情、订单仓储、账户杠杆与信号状态回写端口。"""
        self._repository = repository
        self._trading = trading
        self._risk = risk
        self._market = market
        self._order_repository = order_repository
        self._leverage = leverage
        self._signal_status = signal_status
        self._excursion_tracker = excursion_tracker or ExcursionTracker()
        self._plans: dict[str, GridPlan] = {}
        self._orders: dict[str, dict[str, GridOrderRef]] = {}
        self._generation: dict[str, int] = {}
        self._last_fill_at: dict[str, int] = {}
        self._processed_fills: set[str] = set()

    @property
    def plans(self) -> dict[str, GridPlan]:
        """当前策略网格计划。"""
        return dict(self._plans)

    def orders(self, strategy_id: str) -> list[GridOrderRef]:
        """当前策略挂单引用。"""
        return list(self._orders.get(strategy_id, {}).values())

    def monitoring(self, strategy_id: str) -> dict[str, int | None]:
        """返回网格代次与最近成交时间，供监控接口观测。"""
        return {
            "generation": self._generation.get(strategy_id),
            "last_fill_at": self._last_fill_at.get(strategy_id),
        }

    async def _leverage_rate(self, strategy: StrategyDefinition) -> int:
        """网格杠杆：优先取账户-合约杠杆配置，缺省回退保守值。"""
        fallback = _grid_leverage_for(strategy)
        if self._leverage is None:
            return fallback
        return await self._leverage.rate(strategy.symbol, fallback=fallback)

    async def start(self, strategy: StrategyDefinition) -> GridPlan:
        """启动网格：计算计划、挂初始订单并建立整体止损。"""
        if strategy.grid is None:
            raise StrategyValidationError("GRID 策略缺少 grid 配置")
        if strategy.status is StrategyStatus.RUNNING:
            plan = self._plans.get(strategy.strategy_id)
            if plan is not None:
                return plan
            restored = await self.restore(strategy)
            if restored:
                return self._plans[strategy.strategy_id]
            raise StrategyValidationError("运行中网格缺少可恢复计划，请先处理策略异常")
        if await self._repository.has_running_on_symbol(
            strategy.symbol, exclude_strategy_id=strategy.strategy_id
        ):
            raise StrategyValidationError(f"{strategy.symbol} 已有运行中的策略")

        await self._risk.guard_strategy_start(
            strategy_id=strategy.strategy_id,
            symbol=strategy.symbol,
            position_side=_stop_side(strategy.grid.grid_mode),
            strategy_notional=strategy.grid.max_position_amount,
        )
        risk_config = await self._risk.config_for(strategy.symbol)
        atr = await self._market.atr(
            strategy.symbol, risk_config.atr_timeframe, risk_config.atr_period
        )
        price = await self._market.price(strategy.symbol)
        plan = calculate_grid(strategy.grid, reference_price=price, atr=atr)

        await self._repository.update_status(strategy.strategy_id, StrategyStatus.STARTING)
        self._plans[strategy.strategy_id] = plan
        self._orders[strategy.strategy_id] = {}
        self._generation[strategy.strategy_id] = 1

        setter = getattr(self._trading, "set_leverage", None)
        if setter is not None:
            await setter(strategy.symbol, await self._leverage_rate(strategy))

        try:
            await self._place_all(strategy, plan)
            protection = await self._risk.create_protection(
                strategy_id=strategy.strategy_id,
                symbol=strategy.symbol,
                position_side=plan.stop_side,
                entry_price=price,
                atr=atr,
                atr_timeframe=risk_config.atr_timeframe,
                atr_period=risk_config.atr_period,
                atr_multiplier=strategy.grid.stop_atr_multiplier,
                note="grid overall stop",
            )
            await self._risk.confirm_protection(
                protection.protection_id, note="网格整体止损（本地监控）"
            )
        except Exception as exc:
            logger.exception(
                "strategy.grid_start_failed", strategy_id=strategy.strategy_id, error=str(exc)
            )
            await self._cancel_all(strategy.strategy_id)
            await self._repository.update_status(
                strategy.strategy_id, StrategyStatus.ERROR, error=str(exc)
            )
            await self._repository.append_execution(
                strategy.strategy_id,
                StrategyEventType.ERROR,
                status="start_failed",
                message=str(exc),
            )
            raise

        updated = await self._repository.update_status(strategy.strategy_id, StrategyStatus.RUNNING)
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.STARTED,
            status=updated.status.value,
            message=f"{plan.grid_mode.value} {len(plan.levels)} 格",
            payload=_plan_payload(plan),
        )
        return plan

    async def on_filled(
        self,
        strategy: StrategyDefinition,
        *,
        local_order_id: str,
        fill_price: Decimal,
    ) -> list[OrderSnapshot]:
        """处理网格成交：开仓成交挂止盈，止盈成交后同格补开仓单。

        每格同一时间只允许存在一笔挂单（等待开仓的 ``entry`` 或等待止盈的
        ``exit``）；严禁在 ``entry`` 成交瞬间原地补挂 ``entry``，避免价格
        跌破/突破该格后反复吃单导致持仓和挂单无限堆积。

        Args:
            strategy: 策略定义。
            local_order_id: 成交的网格订单 ID。
            fill_price: 成交价。

        Returns:
            新提交的止盈或补单订单。
        """
        if local_order_id in self._processed_fills:
            return []
        plan = self._plans.get(strategy.strategy_id)
        orders = self._orders.get(strategy.strategy_id, {})
        ref = orders.get(local_order_id)
        if plan is None or ref is None:
            return []
        self._processed_fills.add(local_order_id)
        self._last_fill_at[strategy.strategy_id] = utc_now_ms()
        level = next((item for item in plan.levels if item.index == ref.level_index), None)
        if level is None:
            return []
        result: list[OrderSnapshot] = []
        try:
            if ref.purpose == "entry":
                exit_level = _exit_level(
                    level.price,
                    level.take_profit_price,
                    ref.level_index,
                    level.volume,
                    level.position_side,
                    level.side,
                )
                exit_key = (
                    f"{self._key(strategy.strategy_id, 'exit', ref.level_index)}_{local_order_id}"
                )
                exit_order = await self._trading.place(
                    strategy,
                    plan,
                    exit_level,
                    purpose="exit",
                    idempotency_key=exit_key,
                )
                result.append(exit_order)
                if not exit_order.status.is_terminal:
                    orders[exit_order.local_order_id] = GridOrderRef(
                        local_order_id=exit_order.local_order_id,
                        level_index=ref.level_index,
                        purpose="exit",
                        side="sell" if ref.side == "buy" else "buy",
                        price=level.take_profit_price,
                        volume=level.volume,
                    )
                orders.pop(local_order_id, None)
                await self._repository.append_execution(
                    strategy.strategy_id,
                    StrategyEventType.FILLED,
                    status="entry_filled",
                    message=f"level={ref.level_index} fill={fill_price}",
                )
            else:
                orders.pop(local_order_id, None)
                await self._repository.append_execution(
                    strategy.strategy_id,
                    StrategyEventType.FILLED,
                    status="exit_filled",
                    message=f"level={ref.level_index} fill={fill_price}",
                )
                risk_config = await self._risk.config_for(strategy.symbol)
                has_level_order = any(
                    item.level_index == ref.level_index for item in orders.values()
                )
                if (
                    strategy.status is StrategyStatus.RUNNING
                    and not risk_config.global_stop
                    and risk_config.stop_loss_enabled
                    and not has_level_order
                ):
                    entry_key = (
                        f"{self._key(strategy.strategy_id, 'entry', ref.level_index)}"
                        f"_{local_order_id}"
                    )
                    entry_order = await self._trading.place(
                        strategy,
                        plan,
                        level,
                        purpose="entry",
                        idempotency_key=entry_key,
                    )
                    result.append(entry_order)
                    if not entry_order.status.is_terminal:
                        orders[entry_order.local_order_id] = GridOrderRef(
                            local_order_id=entry_order.local_order_id,
                            level_index=ref.level_index,
                            purpose="entry",
                            side=level.side,
                            price=level.price,
                            volume=level.volume,
                        )
                    await self._repository.append_execution(
                        strategy.strategy_id,
                        StrategyEventType.REPLENISHED,
                        status="submitted",
                        message=f"level={ref.level_index} fill={fill_price}",
                    )
        except Exception:
            self._processed_fills.discard(local_order_id)
            raise
        return result

    async def check_overall_stop(self, strategy: StrategyDefinition, *, price: Decimal) -> bool:
        """检查整体止损，触发时撤销挂单并平掉整体持仓。

        Returns:
            是否触发整体止损。
        """
        plan = self._plans.get(strategy.strategy_id)
        if plan is None:
            return False
        stop_side = plan.stop_side
        breached = (
            price <= plan.overall_stop_price
            if stop_side == "long"
            else price >= plan.overall_stop_price
        )
        if not breached:
            return False
        await self.stop_and_exit(strategy, reason=f"grid_overall_stop@{price}")
        return True

    async def stop_and_exit(
        self, strategy: StrategyDefinition, *, reason: str
    ) -> list[OrderSnapshot]:
        """触发退出：先撤单，再平仓，最后标记停止。

        先撤单可以避免整体止损后残留危险挂单。
        """
        await self._repository.update_status(strategy.strategy_id, StrategyStatus.STOPPING)
        await self._cancel_all(strategy.strategy_id)
        orders = await self._trading.close_all(strategy, reason=reason)
        protection = await self._risk.latest_protection(strategy.strategy_id)
        if protection is not None:
            await self._risk.mark_protection(
                protection.protection_id,
                ProtectionStatus.TRIGGERED if "stop" in reason else ProtectionStatus.CLOSED,
                reason=reason,
            )
        exit_cause = classify_exit_cause(reason, protection=protection)
        exit_prices = [
            Decimal(str(order.avg_price))
            for order in orders
            if getattr(order, "avg_price", None)
        ]
        exit_price = exit_prices[-1] if exit_prices else None
        if exit_price is None:
            try:
                exit_price = await self._market.price(strategy.symbol)
            except Exception:
                exit_price = None
        filled_volumes = [
            Decimal(str(order.filled_volume))
            for order in orders
            if getattr(order, "filled_volume", None)
        ]
        wait_now = utc_now_ms()
        excursion_fields = build_excursion_fields(
            self._excursion_tracker.get(protection.protection_id)
            if protection is not None
            else None,
            protection=protection,
            exit_price=exit_price,
        )
        if protection is not None:
            self._excursion_tracker.discard(protection.protection_id)
        order_ids = [order.local_order_id for order in orders]
        fill_metrics = await self._summarize_orders_fills(order_ids)
        strategy_totals = await self._summarize_strategy_fills(strategy.strategy_id)
        self._plans.pop(strategy.strategy_id, None)
        self._orders.pop(strategy.strategy_id, None)
        await self._repository.update_status(strategy.strategy_id, StrategyStatus.STOPPED)
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.STOP_LOSS_TRIGGERED,
            status="exited",
            message=reason,
            payload={
                "orders": order_ids,
                "exit_cause": exit_cause,
                "exit_kind": exit_cause,
                "detail": reason,
                **excursion_fields,
            },
        )
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.POSITION_CLOSED,
            status="exited",
            message=reason,
            payload={
                "local_order_id": order_ids[-1] if order_ids else None,
                "orders": order_ids,
                "exit_cause": exit_cause,
                "exit_kind": exit_cause,
                "detail": reason,
                "trigger_reason": reason,
                **excursion_fields,
                "exit_price": str(exit_price) if exit_price is not None else None,
                "exit_qty": str(sum(filled_volumes, Decimal("0"))) if filled_volumes else None,
                # 离场单口径：仅包含本次平仓订单成交的手续费与盈亏。
                "fee": fill_metrics["fee"],
                "fee_currency": fill_metrics["fee_currency"],
                "realized_pnl": fill_metrics["realized_pnl"],
                "realized_pnl_net": fill_metrics["realized_pnl_net"],
                # 策略全生命周期口径：包含开仓与平仓全部手续费。
                "total_fee": strategy_totals["total_fee"],
                "net_pnl": strategy_totals["net_pnl"],
                "closed_at_ms": wait_now,
            },
        )
        await self._close_linked_signals(strategy.strategy_id, "closed")
        return orders

    async def _summarize_orders_fills(self, order_ids: list[str]) -> dict[str, Any]:
        """从 ``trade_fill`` 汇总本次平仓订单列表的手续费与已实现盈亏（不含开仓手续费）。"""
        loader = getattr(self._order_repository, "list_fills", None)
        if loader is None or not order_ids:
            return summarize_fills(())
        fills = []
        for local_order_id in order_ids:
            if not local_order_id:
                continue
            try:
                fills.extend(await loader(local_order_id))
            except Exception:
                logger.debug("grid.fill_lookup_failed", local_order_id=local_order_id)
                return summarize_fills(())
        return summarize_fills(fills)

    async def _summarize_strategy_fills(self, strategy_id: str) -> dict[str, Any]:
        """从 ``trade_fill`` 汇总策略全生命周期（开仓 + 平仓）总手续费与净盈亏。"""
        loader = getattr(self._order_repository, "list_fills_by_strategies", None)
        if loader is None or not strategy_id:
            return summarize_strategy_totals(())
        try:
            grouped = await loader([strategy_id])
        except Exception:
            logger.debug("grid.fill_lookup_failed", strategy_id=strategy_id, scope="strategy")
            return summarize_strategy_totals(())
        return summarize_strategy_totals(grouped.get(strategy_id, ()))

    async def _close_linked_signals(self, strategy_id: str, new_status: str = "closed") -> None:
        """策略退出后收口关联的在途信号，避免信号长期停留在持仓中。"""
        if not strategy_id or self._signal_status is None:
            return
        closer = getattr(self._signal_status, "close_signals_for_strategy", None)
        if closer is None:
            return
        try:
            await closer(strategy_id, new_status=new_status)
        except Exception as exc:
            logger.warning("grid.signal_close_failed", strategy_id=strategy_id, error=str(exc))

    async def adjust(
        self, strategy: StrategyDefinition, *, new_config: GridConfig | None = None
    ) -> GridPlan:
        """调整网格参数：撤单后按新配置重新挂单。

        Args:
            strategy: 策略定义。
            new_config: 新的 :class:`GridConfig`；省略时使用原配置。
        """
        if strategy.grid is None:
            raise StrategyValidationError("GRID 策略缺少 grid 配置")
        risk_config = await self._risk.config_for(strategy.symbol)
        if risk_config.global_stop or not risk_config.stop_loss_enabled:
            raise StrategyValidationError("全局停止或强制止损关闭期间不能调整网格")
        config = new_config or strategy.grid
        await self._cancel_all(strategy.strategy_id)
        atr = await self._market.atr(
            strategy.symbol, risk_config.atr_timeframe, risk_config.atr_period
        )
        price = await self._market.price(strategy.symbol)
        plan = calculate_grid(config, reference_price=price, atr=atr)
        self._plans[strategy.strategy_id] = plan
        self._generation[strategy.strategy_id] = self._generation.get(strategy.strategy_id, 1) + 1
        await self._place_all(strategy, plan)
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.ADJUSTED,
            status="running",
            message=f"{plan.grid_mode.value} {len(plan.levels)} 格",
            payload={
                **_plan_payload(plan),
                "generation": self._generation.get(strategy.strategy_id, 1),
            },
        )
        return plan

    async def early_exit(self, strategy: StrategyDefinition, *, reason: str) -> list[OrderSnapshot]:
        """AI 提前退出网格。"""
        plan = self._plans.get(strategy.strategy_id)
        position_side = (
            plan.stop_side
            if plan is not None
            else (_stop_side(strategy.grid.grid_mode) if strategy.grid else "long")
        )
        await self._risk.record_early_stop(
            strategy_id=strategy.strategy_id,
            symbol=strategy.symbol,
            position_side=position_side,
            reason=reason,
        )
        return await self.stop_and_exit(strategy, reason=f"early_exit:{reason}")

    async def restore(self, strategy: StrategyDefinition) -> bool:
        """从最近计划事件与本地未完成订单恢复运行状态。

        无法恢复运行中策略时显式标记异常并撤销可识别的残留挂单。
        """
        if strategy.mode is not StrategyMode.GRID or strategy.grid is None:
            return False
        if strategy.status is not StrategyStatus.RUNNING:
            self._plans.pop(strategy.strategy_id, None)
            self._orders.pop(strategy.strategy_id, None)
            return False
        if strategy.strategy_id in self._plans:
            return True
        events = await self._repository.list_executions(strategy.strategy_id, limit=1000)
        plan: GridPlan | None = None
        generation = 1
        for event in events:
            if event.get("event_type") not in {"started", "adjusted"}:
                continue
            payload = event.get("payload") or {}
            raw_plan = payload.get("grid_plan")
            if raw_plan:
                try:
                    plan = _plan_from_payload(raw_plan, strategy.grid)
                    generation = max(generation, int(payload.get("generation") or 1))
                    break
                except (KeyError, TypeError, ValueError):
                    continue
        open_orders = []
        loader = getattr(self._order_repository, "list_open_orders", None)
        if callable(loader):
            open_orders = await loader()
        orders: dict[str, GridOrderRef] = {}
        for order in open_orders:
            if order.strategy_id != strategy.strategy_id:
                continue
            match = _ORDER_KEY_RE.match(order.idempotency_key or "")
            if match is None:
                continue
            level_index = int(match.group("level"))
            orders[order.local_order_id] = GridOrderRef(
                local_order_id=order.local_order_id,
                level_index=level_index,
                purpose=match.group("purpose"),
                side=order.side.value,
                price=order.price or Decimal("0"),
                volume=order.volume,
            )
            generation = max(generation, int(match.group("generation")))
        self._orders[strategy.strategy_id] = orders
        self._generation[strategy.strategy_id] = generation
        valid_levels = {level.index for level in plan.levels} if plan is not None else set()
        if plan is None or any(ref.level_index not in valid_levels for ref in orders.values()):
            message = "运行中网格无法恢复完整计划，已标记异常"
            for order in orders.values():
                try:
                    await self._trading.cancel(order.local_order_id)
                except Exception as exc:
                    logger.warning(
                        "strategy.grid_restore_cancel_failed",
                        strategy_id=strategy.strategy_id,
                        local_order_id=order.local_order_id,
                        error=str(exc),
                    )
            self._orders[strategy.strategy_id] = {}
            await self._repository.update_status(
                strategy.strategy_id, StrategyStatus.ERROR, error=message
            )
            await self._repository.append_execution(
                strategy.strategy_id,
                StrategyEventType.ERROR,
                status="restore_failed",
                message=message,
            )
            return False
        self._plans[strategy.strategy_id] = plan
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.RESUMED,
            status="restored",
            message=f"恢复 {len(orders)} 个网格挂单引用",
            payload={"generation": generation, "open_orders": len(orders)},
        )
        return True

    async def _place_all(self, strategy: StrategyDefinition, plan: GridPlan) -> None:
        """挂出计划中的全部初始订单。"""
        orders = self._orders.setdefault(strategy.strategy_id, {})
        for level in plan.levels:
            key = self._key(strategy.strategy_id, "entry", level.index)
            order = await self._trading.place(
                strategy,
                plan,
                level,
                purpose="entry",
                idempotency_key=key,
            )
            if not order.status.is_terminal:
                orders[order.local_order_id] = GridOrderRef(
                    local_order_id=order.local_order_id,
                    level_index=level.index,
                    purpose="entry",
                    side=level.side,
                    price=level.price,
                    volume=level.volume,
                )
            await self._repository.append_execution(
                strategy.strategy_id,
                StrategyEventType.ORDER_PLACED,
                status=order.status.value,
                message=f"{level.side} {money_text(level.volume)} @ {money_text(level.price)}",
                payload={"local_order_id": order.local_order_id, "level": level.index},
            )

    async def _cancel_all(self, strategy_id: str) -> None:
        """撤销该策略全部网格挂单。"""
        for order in list(self._orders.get(strategy_id, {}).values()):
            try:
                await self._trading.cancel(order.local_order_id)
            except Exception as exc:
                logger.warning(
                    "strategy.grid_cancel_failed",
                    strategy_id=strategy_id,
                    local_order_id=order.local_order_id,
                    error=str(exc),
                )
        self._orders[strategy_id] = {}

    def _key(self, strategy_id: str, purpose: str, level: int) -> str:
        """生成网格订单幂等键。"""
        generation = self._generation.get(strategy_id, 1)
        return f"grid_{strategy_id}_{purpose}_{level}_{generation}"


_ORDER_KEY_RE = re.compile(
    r"^grid_(?P<strategy>.+)_(?P<purpose>entry|exit)_(?P<level>\d+)_(?P<generation>\d+)(?:_.*)?$"
)


def _plan_payload(plan: GridPlan) -> dict[str, object]:
    """把完整网格计划序列化到执行事件。"""
    return {
        "generation": 1,
        "overall_stop_price": str(plan.overall_stop_price),
        "max_exposure": str(plan.max_exposure),
        "spacing": str(plan.spacing),
        "grid_plan": {
            "grid_mode": plan.grid_mode.value,
            "lower_price": str(plan.lower_price),
            "upper_price": str(plan.upper_price),
            "grid_count": plan.grid_count,
            "spacing": str(plan.spacing),
            "reference_price": str(plan.reference_price),
            "max_exposure": str(plan.max_exposure),
            "overall_stop_price": str(plan.overall_stop_price),
            "levels": [
                {
                    "index": level.index,
                    "price": str(level.price),
                    "side": level.side,
                    "position_side": level.position_side,
                    "volume": str(level.volume),
                    "take_profit_price": str(level.take_profit_price),
                }
                for level in plan.levels
            ],
        },
    }


def _plan_from_payload(payload: Mapping[str, object], config: GridConfig) -> GridPlan:
    """从执行事件恢复网格计划。"""
    raw_levels = payload["levels"]
    if not isinstance(raw_levels, (list, tuple)):
        raise ValueError("网格计划缺少价位列表")
    levels = tuple(
        GridLevel(
            index=int(str(item["index"])),
            price=Decimal(str(item["price"])),
            side=str(item["side"]),
            position_side=str(item["position_side"]),
            volume=Decimal(str(item["volume"])),
            take_profit_price=Decimal(str(item["take_profit_price"])),
        )
        for item in raw_levels
        if isinstance(item, dict)
    )
    if not levels:
        raise ValueError("网格计划没有有效价位")
    return GridPlan(
        grid_mode=GridMode(str(payload["grid_mode"])),
        lower_price=Decimal(str(payload["lower_price"])),
        upper_price=Decimal(str(payload["upper_price"])),
        grid_count=int(str(payload["grid_count"])),
        spacing=Decimal(str(payload["spacing"])),
        reference_price=Decimal(str(payload["reference_price"])),
        levels=levels,
        max_exposure=Decimal(str(payload["max_exposure"])),
        overall_stop_price=Decimal(str(payload["overall_stop_price"])),
    )


def _stop_side(mode: GridMode) -> str:
    """网格整体止损对应的持仓方向。"""
    if mode is GridMode.LONG:
        return "long"
    if mode is GridMode.SHORT:
        return "short"
    return "long"


def _grid_leverage_for(strategy: StrategyDefinition) -> int:
    """网格默认杠杆；系统风控会再次校验。"""
    return 3


def _exit_level(
    fill_price: Decimal,
    take_profit_price: Decimal,
    index: int,
    volume: Decimal,
    position_side: str,
    entry_side: str,
) -> GridLevel:
    """构造止盈平仓所需的网格价位对象。"""
    return GridLevel(
        index=index,
        price=take_profit_price,
        side="sell" if entry_side == "buy" else "buy",
        position_side=position_side,
        volume=volume,
        take_profit_price=fill_price,
    )


__all__ = ["GridStrategyEngine"]
