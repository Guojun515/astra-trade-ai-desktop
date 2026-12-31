"""DIRECT 策略未成交限价挂单巡检与迁移混入。"""

from __future__ import annotations

import uuid
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from astra_trade.backend.modules.trading.common import build_excursion_fields
from astra_trade.backend.modules.trading.engine.direct.planner import build_direct_plan
from astra_trade.common.domain.risk import ProtectionStatus
from astra_trade.common.domain.strategy import (
    DirectConfig,
    StrategyDefinition,
    StrategyEventType,
    StrategyMode,
    StrategyStatus,
    StrategyValidationError,
)
from astra_trade.common.domain.trading import (
    OrderRequest,
    OrderSide,
    OrderSnapshot,
    OrderStatus,
    OrderType,
    PositionSide,
    TimeInForce,
)
from astra_trade.common.utils.money import money_text
from astra_trade.common.utils.time import utc_now_ms

if TYPE_CHECKING:
    from astra_trade.backend.infra.ports import MarketData
    from astra_trade.backend.modules.trading.engine.direct.engine import DirectRunResult
    from astra_trade.backend.modules.trading.engine.engine import TradingEngine
    from astra_trade.backend.modules.trading.repository import StrategyRepository
    from astra_trade.backend.modules.trading.service import RiskManager


class DirectPendingEntryMixin:
    """为 ``DirectStrategyEngine`` 提供限价挂单迁移重挂与看守巡检能力。"""

    if TYPE_CHECKING:
        _repository: StrategyRepository
        _trading: TradingEngine
        _risk: RiskManager
        _market: MarketData
        _stop_monitor: Any | None

        async def _attach_native_stop_safe(
            self,
            protection: Any,
            volume: Decimal,
            *,
            margin_mode: str | None = None,
        ) -> None: ...
        async def _summarize_order_fills(self, local_order_id: str) -> dict[str, Any]: ...
        async def _sync_signal_status(
            self,
            signal_id: str | None,
            new_status: str,
            *,
            expected_statuses: tuple[str, ...] | None = None,
            reject_code: str | None = None,
        ) -> None: ...
        async def close(
            self,
            strategy: StrategyDefinition,
            *,
            reason: str = "manual",
            final_status: StrategyStatus = StrategyStatus.STOPPED,
        ) -> OrderSnapshot | None:
            """平仓并关闭保护（由 ``DirectExitMixin`` 提供）。"""
            ...

    async def migrate_pending_entry(
        self,
        strategy: StrategyDefinition,
        new_config: DirectConfig,
        *,
        reason: str = "signal_migrated",
    ) -> DirectRunResult:
        """撤销未成交的限价入场挂单，并按新信号参数改价重挂（保持同一策略）。"""
        from astra_trade.backend.modules.trading.engine.direct.engine import DirectRunResult

        if strategy.mode is not StrategyMode.DIRECT or strategy.direct is None:
            raise StrategyValidationError("仅 DIRECT 策略支持限价挂单迁移重挂")
        if strategy.status is not StrategyStatus.PENDING_ENTRY:
            raise StrategyValidationError("仅未成交的限价挂单策略支持迁移重挂")
        old_cfg = strategy.direct
        old_order_id = old_cfg.pending_order_id
        if not old_order_id:
            raise StrategyValidationError("旧挂单编号缺失，无法迁移重挂")
        old_order = await self._trading.get_order(old_order_id)
        if old_order is None:
            raise StrategyValidationError("旧挂单不存在或已失效，无法迁移重挂")
        if old_order.status is OrderStatus.FILLED or old_order.filled_volume > 0:
            raise StrategyValidationError("旧挂单已成交或部分成交，不能迁移重挂")
        if old_order.status is OrderStatus.UNKNOWN or old_order.is_uncertain:
            raise StrategyValidationError("旧挂单状态不明确，禁止迁移重挂")

        new_config = replace(new_config, entry_type="limit", pending_order_id=None)
        if new_config.entry_price is None or new_config.entry_price <= 0:
            raise StrategyValidationError("新信号缺少有效入场价，无法迁移重挂")
        old_signal_id = old_cfg.signal_id

        # 先完成新计划生成与启动前风控校验；失败时不触碰旧挂单，保持原策略可继续等待。
        risk_config = await self._risk.config_for(strategy.symbol)
        atr = await self._market.atr(
            strategy.symbol, risk_config.atr_timeframe, risk_config.atr_period
        )
        price = await self._market.price(strategy.symbol)
        plan = build_direct_plan(
            strategy_id=strategy.strategy_id,
            symbol=strategy.symbol,
            config=new_config,
            entry_price=price,
            atr=atr,
            atr_multiplier=risk_config.atr_multiplier,
            atr_timeframe=risk_config.atr_timeframe,
            atr_period=risk_config.atr_period,
            take_profit_atr_multiplier=risk_config.take_profit_atr_multiplier,
        )
        await self._risk.guard_strategy_start(
            strategy_id=strategy.strategy_id,
            symbol=strategy.symbol,
            position_side=plan.position_side,
            strategy_notional=plan.notional,
        )

        if old_order.status.is_open or old_order.status in {
            OrderStatus.CANCEL_PENDING,
            OrderStatus.PARTIALLY_CANCELED,
        }:
            canceled = await self._trading.cancel(old_order_id)
            if canceled.filled_volume > 0:
                await self._ensure_entry_protection(strategy, old_cfg, canceled)
                if canceled.filled_volume >= old_cfg.min_volume:
                    await self._repository.update_status(
                        strategy.strategy_id, StrategyStatus.RUNNING
                    )
                    await self._repository.append_execution(
                        strategy.strategy_id,
                        StrategyEventType.POSITION_OPENED,
                        status="running",
                        message=(
                            "迁移撤单时成交 @ "
                            f"{money_text(canceled.avg_price or old_cfg.entry_price or 0)}"
                        ),
                        payload={"local_order_id": canceled.local_order_id},
                    )
                    await self._sync_signal_status(old_cfg.signal_id, "filled")
                    raise StrategyValidationError("撤销旧挂单时发生成交，已转为持仓管理，不能重挂")
                raise StrategyValidationError("撤销旧挂单时部分成交，不能迁移重挂")
            if canceled.is_uncertain:
                raise StrategyValidationError("撤销旧挂单状态不明确，已暂停交易，禁止重挂")
        elif old_order.status not in {OrderStatus.CANCELED, OrderStatus.REJECTED}:
            raise StrategyValidationError(f"旧挂单状态 {old_order.status.value} 不支持迁移重挂")

        # 旧挂单已撤：切到 STARTING 避免看守重复处理，再重挂新限价单。
        await self._repository.update_status(strategy.strategy_id, StrategyStatus.STARTING)
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.MIGRATED,
            status="migrating",
            message=(
                f"撤销旧挂单 @ {money_text(old_cfg.entry_price or 0)}"
                f"（{reason}），按新信号重挂 @ {money_text(new_config.entry_price)}"
            ),
            payload={
                "reason": reason,
                "old_order_id": old_order_id,
                "old_entry_price": str(old_cfg.entry_price),
                "old_signal_id": old_signal_id,
                "new_signal_id": new_config.signal_id,
                "new_entry_price": str(new_config.entry_price),
            },
        )
        key_suffix = new_config.signal_id or uuid.uuid4().hex[:8]
        request = OrderRequest(
            symbol=strategy.symbol,
            side=OrderSide.BUY if plan.side == "buy" else OrderSide.SELL,
            volume=plan.volume,
            order_type=OrderType.LIMIT,
            price=plan.price,
            time_in_force=TimeInForce.GTC,
            position_side=(
                PositionSide.LONG if plan.position_side == "long" else PositionSide.SHORT
            ),
            reduce_only=False,
            strategy_id=strategy.strategy_id,
            idempotency_key=f"direct_migrate_{strategy.strategy_id}_{key_suffix}",
            leverage=plan.leverage,
            notional=plan.notional,
            stop_loss_price=plan.stop_loss_price,
            take_profit_price=plan.take_profit_price,
            metadata=dict(plan.metadata),
        )
        try:
            await self._trading.ensure_leverage(
                symbol=strategy.symbol,
                leverage=plan.leverage,
                position_side="both",
            )
            order = await self._trading.open_position(request)
        except Exception as exc:
            await self._mark_migration_failed(
                strategy, old_signal_id, new_config.signal_id, f"迁移重挂失败: {exc}"
            )
            raise

        if order.status is OrderStatus.REJECTED:
            message = order.error_message or "迁移重挂被交易所拒绝"
            updated = await self._mark_migration_failed(
                strategy,
                old_signal_id,
                new_config.signal_id,
                message,
                error_status=order.status.value,
            )
            return DirectRunResult(updated, plan, order, None, "迁移重挂被拒绝")
        if order.status is OrderStatus.UNKNOWN:
            updated = await self._mark_migration_failed(
                strategy,
                old_signal_id,
                new_config.signal_id,
                order.error_message or "迁移重挂订单状态未知，禁止继续增加风险",
                error_status="unknown",
            )
            return DirectRunResult(updated, plan, order, None, "迁移重挂状态未知")

        pending_cfg = replace(new_config, pending_order_id=order.local_order_id)
        await self._repository.update_config(strategy.strategy_id, direct=pending_cfg)
        updated = await self._repository.update_status(
            strategy.strategy_id, StrategyStatus.PENDING_ENTRY
        )
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.ORDER_PLACED,
            status="pending_entry",
            message=(
                f"策略迁移重挂 {plan.side} {money_text(plan.volume)} @ {money_text(plan.price)}"
                f"（原 @ {money_text(old_cfg.entry_price or 0)}）"
            ),
            payload={
                "local_order_id": order.local_order_id,
                "old_order_id": old_order_id,
                "old_entry_price": str(old_cfg.entry_price),
                "entry_price": str(plan.price),
                "stop_loss_price": str(plan.stop_loss_price),
                "signal_id": new_config.signal_id,
                "old_signal_id": old_signal_id,
            },
        )
        if old_signal_id and old_signal_id != new_config.signal_id:
            await self._sync_signal_status(
                old_signal_id,
                "superseded",
                expected_statuses=("pending_entry",),
                reject_code="STRATEGY_MIGRATED",
            )
        return DirectRunResult(updated, plan, order, None, "限价挂单已按新信号重挂等待入场")

    async def _mark_migration_failed(
        self,
        strategy: StrategyDefinition,
        old_signal_id: str | None,
        new_signal_id: str | None,
        message: str,
        *,
        error_status: str = "migration_failed",
    ) -> StrategyDefinition:
        """迁移重挂失败后的收尾：标记策略异常并收口旧信号。"""
        updated = await self._repository.update_status(
            strategy.strategy_id, StrategyStatus.ERROR, error=message
        )
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.ERROR,
            status=error_status,
            message=message,
        )
        if old_signal_id and old_signal_id != new_signal_id:
            await self._sync_signal_status(
                old_signal_id,
                "invalidated",
                expected_statuses=("pending_entry",),
                reject_code="STRATEGY_MIGRATED",
            )
        return updated

    async def check_pending_entries(self, *, now_ms: int | None = None) -> int:
        """入场看守（DirectEntryWatcher）：巡检全部 PENDING_ENTRY 限价单。"""
        ts = now_ms if now_ms is not None else utc_now_ms()
        pending_list = await self._repository.list_pending_entry()
        handled = 0
        for strategy in pending_list:
            if strategy.direct is None or not strategy.direct.pending_order_id:
                continue
            cfg = strategy.direct
            order_id = cfg.pending_order_id
            assert order_id is not None
            order = await self._trading.get_order(order_id)
            if order is None:
                continue
            price = await self._market.price(strategy.symbol)
            is_long = cfg.direction == "long"

            # 1) 已全部成交 -> 建立结构止损保护并转 RUNNING。
            if order.status is OrderStatus.FILLED:
                await self._ensure_entry_protection(strategy, cfg, order)
                await self._repository.update_status(strategy.strategy_id, StrategyStatus.RUNNING)
                fill_price = order.avg_price or cfg.entry_price or price
                fill_metrics = await self._summarize_order_fills(order.local_order_id)
                await self._repository.append_execution(
                    strategy.strategy_id,
                    StrategyEventType.POSITION_OPENED,
                    status="running",
                    message=f"限价入场成交 @ {money_text(fill_price)}",
                    payload={
                        "local_order_id": order.local_order_id,
                        "avg_fill_price": str(fill_price),
                        "filled_volume": str(order.filled_volume or 0),
                        "fee": fill_metrics["fee"],
                        "fee_currency": fill_metrics["fee_currency"],
                    },
                )
                await self._sync_signal_status(cfg.signal_id, "filled")
                handled += 1
                continue

            # 2) 已被交易所撤销或拒绝且未成交 -> 置 EXPIRED。
            if (
                order.status in {OrderStatus.CANCELED, OrderStatus.REJECTED}
                and order.filled_volume <= 0
            ):
                await self._repository.update_status(strategy.strategy_id, StrategyStatus.EXPIRED)
                await self._sync_signal_status(cfg.signal_id, "expired")
                handled += 1
                continue

            # 3) 部分成交时立即确保保护存在，绝不裸奔。
            if order.filled_volume > 0:
                await self._ensure_entry_protection(strategy, cfg, order)

            # 4) 检查 post_only 超时（撤单或回退 IOC 市价单） / 常规超时 / 结构失效 / 漂移撤单。
            if order.order_type is OrderType.POST_ONLY and order.filled_volume <= 0:
                po_policy = await self._load_execution_policy(
                    strategy.strategy_id, order.local_order_id
                )
                po_timeout_ms = int(po_policy.get("post_only_timeout_ms") or 15_000)
                on_timeout = str(po_policy.get("on_timeout") or "cancel")
                ref_ts = order.submitted_at_ms or order.created_at_ms
                if ref_ts > 0 and ts - ref_ts >= po_timeout_ms:
                    canceled = await self._trading.cancel(order_id)
                    if canceled.filled_volume >= cfg.min_volume:
                        await self._ensure_entry_protection(strategy, cfg, canceled)
                        await self._repository.update_status(
                            strategy.strategy_id, StrategyStatus.RUNNING
                        )
                        await self._sync_signal_status(cfg.signal_id, "filled")
                        handled += 1
                        continue
                    if on_timeout == "fallback_ioc":
                        remaining = max(order.volume - canceled.filled_volume, Decimal("0"))
                        if remaining >= cfg.min_volume:
                            fb_req = OrderRequest(
                                symbol=strategy.symbol,
                                side=order.side,
                                volume=remaining,
                                order_type=OrderType.MARKET,
                                position_side=order.position_side,
                                price=None,
                                reduce_only=False,
                                margin_mode=order.margin_mode,
                                time_in_force=TimeInForce.IOC,
                                strategy_id=strategy.strategy_id,
                                idempotency_key=f"direct_ioc_{strategy.strategy_id}_{uuid.uuid4().hex[:8]}",
                                stop_loss_price=cfg.stop_loss_price,
                                take_profit_price=cfg.target1_price,
                            )
                            fb_order = await self._trading.open_position(fb_req)
                            if fb_order.status is OrderStatus.FILLED or fb_order.filled_volume > 0:
                                await self._ensure_entry_protection(strategy, cfg, fb_order)
                                await self._repository.update_status(
                                    strategy.strategy_id, StrategyStatus.RUNNING
                                )
                                await self._sync_signal_status(cfg.signal_id, "filled")
                                handled += 1
                                continue
                    await self._repository.update_status(
                        strategy.strategy_id, StrategyStatus.EXPIRED
                    )
                    await self._repository.append_execution(
                        strategy.strategy_id,
                        StrategyEventType.STOPPED,
                        status="expired",
                        message="post_only_timeout",
                        payload={
                            "local_order_id": order_id,
                            "exit_cause": "post_only_timeout",
                            "exit_kind": "post_only_timeout",
                            "on_timeout": on_timeout,
                            "post_only_timeout_ms": po_timeout_ms,
                            "waited_ms": max(0, ts - ref_ts),
                        },
                    )
                    await self._sync_signal_status(cfg.signal_id, "expired")
                    handled += 1
                    continue

            expired = cfg.expire_at_ms is not None and ts >= cfg.expire_at_ms
            stop_hit = cfg.stop_loss_price is not None and (
                price <= cfg.stop_loss_price if is_long else price >= cfg.stop_loss_price
            )
            drifted = (
                order.filled_volume <= 0
                and cfg.entry_drift_ceiling is not None
                and (
                    price >= cfg.entry_drift_ceiling
                    if is_long
                    else price <= cfg.entry_drift_ceiling
                )
            )
            if not (expired or stop_hit or drifted):
                continue

            cancel_reason = (
                "entry_invalidated_stop"
                if stop_hit
                else "entry_invalidated_drift"
                if drifted
                else "entry_expired"
            )
            final_order = await self._trading.cancel(order_id)
            if final_order.filled_volume >= cfg.min_volume:
                await self._ensure_entry_protection(strategy, cfg, final_order)
                if stop_hit:
                    await self.close(strategy, reason=cancel_reason)
                    await self._sync_signal_status(cfg.signal_id, "closed")
                else:
                    await self._repository.update_status(
                        strategy.strategy_id, StrategyStatus.RUNNING
                    )
                    await self._sync_signal_status(cfg.signal_id, "filled")
            else:
                planned_price = cfg.entry_price
                drift_pct = (
                    str(((price - planned_price) / planned_price).quantize(Decimal("0.000001")))
                    if planned_price and planned_price > 0
                    else None
                )
                waited_ms = max(0, ts - order.created_at_ms) if order.created_at_ms else None
                await self._repository.update_status(strategy.strategy_id, StrategyStatus.EXPIRED)
                await self._repository.append_execution(
                    strategy.strategy_id,
                    StrategyEventType.STOPPED,
                    status="expired",
                    message=cancel_reason,
                    payload={
                        "local_order_id": order_id,
                        "exit_cause": cancel_reason,
                        "exit_kind": cancel_reason,
                        **build_excursion_fields(None),
                        "price": str(price),
                        "planned_price": str(planned_price) if planned_price else None,
                        "market_price_at_expiry": str(price),
                        "drift_pct": drift_pct,
                        "waited_ms": waited_ms,
                    },
                )
                await self._sync_signal_status(
                    cfg.signal_id, "expired" if expired else "invalidated"
                )
            handled += 1
        return handled

    async def _load_execution_policy(self, strategy_id: str, local_order_id: str) -> dict[str, Any]:
        """从策略 ``order_placed`` 执行记录读取下单时的 ``execution_policy``。"""
        try:
            executions = await self._repository.list_executions(strategy_id)
        except Exception:
            return {}
        for item in executions:
            if item.get("event_type") != StrategyEventType.ORDER_PLACED.value:
                continue
            payload = item.get("payload")
            if not isinstance(payload, dict):
                continue
            if payload.get("local_order_id") != local_order_id:
                continue
            policy = payload.get("execution_policy")
            if isinstance(policy, dict):
                return dict(policy)
        return {}

    async def _ensure_entry_protection(
        self,
        strategy: StrategyDefinition,
        cfg: Any,
        order: OrderSnapshot,
    ) -> None:
        existing = await self._risk.latest_protection(strategy.strategy_id)
        if existing is not None and existing.status in {
            ProtectionStatus.ACTIVE,
            ProtectionStatus.PENDING,
        }:
            return
        risk_config = await self._risk.config_for(strategy.symbol)
        atr = await self._market.atr(
            strategy.symbol, risk_config.atr_timeframe, risk_config.atr_period
        )
        entry = (
            order.avg_price
            if order.avg_price > 0
            else (cfg.entry_price or await self._market.price(strategy.symbol))
        )
        protection = await self._risk.create_protection(
            strategy_id=strategy.strategy_id,
            symbol=strategy.symbol,
            position_side=cfg.direction,
            entry_price=entry,
            atr=atr,
            atr_timeframe=risk_config.atr_timeframe,
            atr_period=risk_config.atr_period,
            atr_multiplier=risk_config.atr_multiplier,
            stop_loss_price_value=cfg.stop_loss_price,
            take_profit_price_value=cfg.target1_price,
            target2_price_value=cfg.target2_price,
            min_volume=cfg.min_volume,
            note="direct limit fill protection",
        )
        await self._risk.confirm_protection(protection.protection_id, note="限价成交自动挂载保护")
        await self._attach_native_stop_safe(
            protection,
            order.filled_volume or order.volume,
            margin_mode=order.margin_mode,
        )


__all__ = ["DirectPendingEntryMixin"]
