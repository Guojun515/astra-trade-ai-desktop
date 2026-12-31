"""DIRECT 策略平仓与生命周期控制混入。"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from astra_trade.backend.modules.trading.common import classify_exit_cause
from astra_trade.common.domain.risk import ProtectionStatus, StopProtection
from astra_trade.common.domain.strategy import (
    StrategyDefinition,
    StrategyEventType,
    StrategyStatus,
    StrategyValidationError,
)
from astra_trade.common.domain.trading import OrderSnapshot, OrderStatus
from astra_trade.common.utils.money import money_text
from astra_trade.common.utils.time import utc_now_ms

if TYPE_CHECKING:
    from astra_trade.backend.infra.ports import MarketData
    from astra_trade.backend.modules.trading.engine.engine import TradingEngine
    from astra_trade.backend.modules.trading.repository import StrategyRepository
    from astra_trade.backend.modules.trading.service import RiskManager


class DirectExitMixin:
    """为 ``DirectStrategyEngine`` 提供平仓、暂停、恢复与停止能力。"""

    if TYPE_CHECKING:
        _repository: StrategyRepository
        _trading: TradingEngine
        _risk: RiskManager
        _market: MarketData
        _stop_monitor: Any | None

        async def _latest_protection_safe(self, strategy_id: str) -> StopProtection | None: ...
        def _exit_excursion_fields(
            self,
            protection: StopProtection | None,
            *,
            exit_price: Decimal | None = None,
            discard: bool = False,
        ) -> dict[str, Any]: ...
        async def _summarize_order_fills(self, local_order_id: str) -> dict[str, Any]: ...
        async def _summarize_strategy_fills(self, strategy_id: str) -> dict[str, Any]: ...
        async def _ensure_entry_protection(
            self,
            strategy: StrategyDefinition,
            cfg: Any,
            order: OrderSnapshot,
        ) -> None: ...
        async def _sync_signal_status(
            self,
            signal_id: str | None,
            new_status: str,
            *,
            expected_statuses: tuple[str, ...] | None = None,
            reject_code: str | None = None,
        ) -> None: ...
        async def _close_linked_signals(
            self, strategy_id: str, new_status: str = "closed"
        ) -> None: ...

    async def close(
        self,
        strategy: StrategyDefinition,
        *,
        reason: str = "manual",
        final_status: StrategyStatus = StrategyStatus.STOPPED,
    ) -> OrderSnapshot | None:
        """平掉策略持仓、关闭止损保护并写入完整离场归因字段。"""
        direction = await self._position_side(strategy)
        protection = await self._latest_protection_safe(strategy.strategy_id)
        positions = await self._trading.positions()
        position = next(
            (
                item
                for item in positions
                if item.symbol == strategy.symbol and item.position_side.value == direction
            ),
            None,
        )
        exit_cause = classify_exit_cause(reason, protection=protection)
        if position is None or position.volume <= 0:
            if protection is not None:
                await self._cancel_native_stop_safe(protection)
                await self._risk.mark_protection(
                    protection.protection_id,
                    ProtectionStatus.CLOSED,
                    reason=reason,
                )
            excursion_fields = self._exit_excursion_fields(protection, discard=True)
            await self._repository.update_status(strategy.strategy_id, final_status)
            await self._repository.append_execution(
                strategy.strategy_id,
                StrategyEventType.POSITION_CLOSED,
                status="closed",
                message=reason,
                payload={
                    "local_order_id": None,
                    "exit_kind": exit_cause,
                    "exit_cause": exit_cause,
                    "detail": reason,
                    "note": "position_missing",
                    **excursion_fields,
                    "exit_price": None,
                    "exit_qty": None,
                    "fee": None,
                    "fee_currency": None,
                    "realized_pnl": None,
                    "realized_pnl_net": None,
                    "total_fee": None,
                    "net_pnl": None,
                    "closed_at_ms": utc_now_ms(),
                },
            )
            if strategy.direct is not None:
                await self._sync_signal_status(strategy.direct.signal_id, "closed")
            await self._close_linked_signals(strategy.strategy_id, "closed")
            return None

        if protection is not None:
            await self._cancel_native_stop_safe(protection)
        order = await self._trading.close_position(
            symbol=strategy.symbol,
            position_side=position.position_side,
            volume=position.available or position.volume,
            strategy_id=strategy.strategy_id,
            idempotency_key=f"direct_close_{strategy.strategy_id}_{uuid.uuid4().hex[:8]}",
            reason=reason,
        )
        if protection is not None:
            await self._risk.mark_protection(
                protection.protection_id,
                ProtectionStatus.CLOSED,
                reason=reason,
            )
        fill_metrics = await self._summarize_order_fills(order.local_order_id)
        strategy_totals = await self._summarize_strategy_fills(strategy.strategy_id)
        exit_price = Decimal(str(order.avg_price)) if order.avg_price else None
        if exit_price is None:
            try:
                exit_price = await self._market.price(strategy.symbol)
            except Exception:
                exit_price = None
        excursion_fields = self._exit_excursion_fields(
            protection,
            exit_price=exit_price,
            discard=True,
        )
        await self._repository.update_status(strategy.strategy_id, final_status)
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.POSITION_CLOSED,
            status=order.status.value,
            message=reason,
            payload={
                "local_order_id": order.local_order_id,
                "exit_kind": exit_cause,
                "exit_cause": exit_cause,
                "detail": reason,
                **excursion_fields,
                "exit_price": str(order.avg_price) if order.avg_price else None,
                "exit_qty": str(order.filled_volume) if order.filled_volume else None,
                # 离场单口径：仅包含本次平仓订单成交的手续费与盈亏。
                "fee": fill_metrics["fee"],
                "fee_currency": fill_metrics["fee_currency"],
                "realized_pnl": fill_metrics["realized_pnl"],
                "realized_pnl_net": fill_metrics["realized_pnl_net"],
                # 策略全生命周期口径：包含开仓与平仓全部手续费。
                "total_fee": strategy_totals["total_fee"],
                "net_pnl": strategy_totals["net_pnl"],
                "closed_at_ms": order.updated_at_ms,
            },
        )
        if strategy.direct is not None:
            await self._sync_signal_status(strategy.direct.signal_id, "closed")
        await self._close_linked_signals(strategy.strategy_id, "closed")
        return order

    async def _cancel_native_stop_safe(self, protection: StopProtection) -> None:
        """尽力撤销交易所端原生保护单（不阻塞平仓流程）。"""
        monitor = getattr(self, "_stop_monitor", None)
        canceler = getattr(monitor, "cancel_native_stop", None) if monitor is not None else None
        if not callable(canceler):
            return
        try:
            await canceler(protection.protection_id, protection.symbol)
        except Exception:
            return

    async def early_stop(
        self, strategy: StrategyDefinition, *, reason: str
    ) -> OrderSnapshot | None:
        """AI 提前止损/止盈：记录事件后按统一链路平仓。"""
        await self._risk.record_early_stop(
            strategy_id=strategy.strategy_id,
            symbol=strategy.symbol,
            position_side=await self._position_side(strategy),
            reason=reason,
        )
        return await self.close(strategy, reason=f"early_stop:{reason}")

    async def _position_side(self, strategy: StrategyDefinition) -> str:
        """读取策略实际持仓方向；AI 策略从止损保护或开仓记录解析。"""
        if strategy.direct is None:
            return ""
        if strategy.direct.direction != "ai":
            return strategy.direct.direction
        protection = await self._risk.latest_protection(strategy.strategy_id)
        if protection is not None:
            return protection.position_side
        executions = await self._repository.list_executions(strategy.strategy_id)
        for item in executions:
            if item.get("event_type") not in {"plan_generated", "position_opened"}:
                continue
            payload = item.get("payload")
            if isinstance(payload, dict) and payload.get("position_side") in {"long", "short"}:
                return str(payload["position_side"])
        return ""

    async def pause(self, strategy: StrategyDefinition, *, reason: str = "") -> StrategyDefinition:
        """暂停策略：不再产生新开仓，已有止损保护继续生效。"""
        updated = await self._repository.update_status(strategy.strategy_id, StrategyStatus.PAUSED)
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.PAUSED,
            status="paused",
            message=reason,
        )
        return updated

    async def resume(self, strategy: StrategyDefinition) -> StrategyDefinition:
        """恢复策略。已有仓位与止损保护不重建。"""
        updated = await self._repository.update_status(strategy.strategy_id, StrategyStatus.RUNNING)
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.RESUMED,
            status="running",
        )
        return updated

    async def stop(
        self,
        strategy: StrategyDefinition,
        *,
        reason: str = "",
        exit_kind: str = "",
        source_decision_id: str = "",
    ) -> StrategyDefinition:
        """停止策略；若存在未成交限价入场挂单则先撤单，绝不留下无主孤儿挂单。"""
        was_pending = strategy.status is StrategyStatus.PENDING_ENTRY
        if was_pending and strategy.direct is not None and strategy.direct.pending_order_id:
            cfg = strategy.direct
            pending_order_id = cfg.pending_order_id
            assert pending_order_id is not None
            order = await self._trading.get_order(pending_order_id)
            if order is not None and (
                order.status is OrderStatus.FILLED or order.filled_volume > 0
            ):
                await self._ensure_entry_protection(strategy, cfg, order)
                updated = await self._repository.update_status(
                    strategy.strategy_id, StrategyStatus.RUNNING
                )
                await self._sync_signal_status(cfg.signal_id, "filled")
                return updated
            if order is not None and (
                order.status.is_open
                or order.status in {OrderStatus.CANCEL_PENDING, OrderStatus.PARTIALLY_CANCELED}
            ):
                canceled = await self._trading.cancel(pending_order_id)
                if canceled.filled_volume > 0:
                    await self._ensure_entry_protection(strategy, cfg, canceled)
                    if canceled.filled_volume >= cfg.min_volume:
                        updated = await self._repository.update_status(
                            strategy.strategy_id, StrategyStatus.RUNNING
                        )
                        await self._repository.append_execution(
                            strategy.strategy_id,
                            StrategyEventType.POSITION_OPENED,
                            status="running",
                            message=(
                                "停止撤单瞬间成交 @ "
                                f"{money_text(canceled.avg_price or cfg.entry_price or 0)}"
                            ),
                            payload={"local_order_id": canceled.local_order_id},
                        )
                        await self._sync_signal_status(cfg.signal_id, "filled")
                        return updated
                    raise StrategyValidationError("停止策略撤单时发生部分成交，已挂载止损保护")
                if canceled.is_uncertain:
                    raise StrategyValidationError("撤销未成交挂单状态不明确，禁止直接停止策略")

        protection = await self._latest_protection_safe(strategy.strategy_id)
        current_price: Decimal | None = None
        if protection is not None:
            try:
                current_price = await self._market.price(strategy.symbol)
            except Exception:
                current_price = None
        await self._repository.update_status(strategy.strategy_id, StrategyStatus.STOPPING)
        effective_reason = reason.strip() or "manual_stop"
        effective_kind = exit_kind or ("agent_stop" if source_decision_id else "manual_stop")
        exit_cause = classify_exit_cause(
            effective_kind or effective_reason,
            protection=protection,
        )
        excursion_fields = self._exit_excursion_fields(protection, exit_price=current_price)
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.STOPPED,
            status="stopping",
            message=effective_reason,
            payload={
                "exit_kind": effective_kind,
                "exit_cause": exit_cause,
                "reason": effective_reason,
                "detail": effective_reason,
                "source_decision_id": source_decision_id or None,
                **excursion_fields,
            },
        )
        updated = await self._repository.update_status(strategy.strategy_id, StrategyStatus.STOPPED)
        target_signal_status = "invalidated" if was_pending else "closed"
        if strategy.direct is not None and strategy.direct.signal_id:
            await self._sync_signal_status(
                strategy.direct.signal_id,
                target_signal_status,
                expected_statuses=("pending_entry", "filled", "approved"),
            )
        await self._close_linked_signals(strategy.strategy_id, target_signal_status)
        return updated


__all__ = ["DirectExitMixin"]
