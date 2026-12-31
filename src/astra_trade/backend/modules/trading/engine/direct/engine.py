"""DIRECT 策略执行引擎。"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

import structlog

from astra_trade.backend.infra.ports import (
    AgentDecisionLookup,
    MarketData,
    SignalStatusUpdater,
)
from astra_trade.backend.modules.exchange.service import LeverageConfigService
from astra_trade.backend.modules.trading.common.attribution import (
    ExcursionTracker,
    build_excursion_fields,
    classify_exit_cause,
    summarize_fills,
    summarize_strategy_totals,
)
from astra_trade.backend.modules.trading.engine.direct.planner import build_direct_plan
from astra_trade.backend.modules.trading.engine.engine import TradingEngine
from astra_trade.backend.modules.trading.repository import StrategyRepository
from astra_trade.backend.modules.trading.service import RiskManager
from astra_trade.common.domain.risk import ProtectionStatus, StopProtection
from astra_trade.common.domain.strategy import (
    DirectConfig,
    StrategyDefinition,
    StrategyEventType,
    StrategyMode,
    StrategyStatus,
    StrategyValidationError,
    TradePlan,
)
from astra_trade.common.domain.trading import (
    FillSnapshot,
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

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class DirectRunResult:
    """DIRECT 开仓结果。"""

    strategy: StrategyDefinition
    plan: TradePlan | None
    order: OrderSnapshot | None
    protection_id: str | None
    message: str = ""


class DirectStrategyEngine:
    """DIRECT 开仓、持仓保护、平仓与生命周期管理。"""

    def __init__(
        self,
        repository: StrategyRepository,
        trading: TradingEngine,
        risk: RiskManager,
        market: MarketData,
        agent_repository: AgentDecisionLookup | None = None,
        leverage: LeverageConfigService | None = None,
        signal_status: SignalStatusUpdater | None = None,
        fill_lookup: Callable[[str], Awaitable[list[FillSnapshot]]] | None = None,
        strategy_fill_lookup: (
            Callable[[Sequence[str]], Awaitable[dict[str, list[FillSnapshot]]]] | None
        ) = None,
        excursion_tracker: ExcursionTracker | None = None,
    ) -> None:
        """绑定仓储、交易引擎、风控、行情、AI 决策审计、账户杠杆与成交汇总查询。"""
        self._repository = repository
        self._trading = trading
        self._risk = risk
        self._market = market
        self._agent_repository = agent_repository
        self._leverage = leverage
        self._signal_status = signal_status
        self._fill_lookup = fill_lookup
        self._strategy_fill_lookup = strategy_fill_lookup
        self._excursion_tracker = excursion_tracker or ExcursionTracker()

    async def _latest_protection_safe(self, strategy_id: str) -> StopProtection | None:
        """读取最新止损保护；无该能力或读取失败时返回 ``None``。"""
        loader = getattr(self._risk, "latest_protection", None)
        if loader is None:
            return None
        try:
            protection = await loader(strategy_id)
        except Exception:
            return None
        return protection if isinstance(protection, StopProtection) else None

    def _exit_excursion_fields(
        self,
        protection: StopProtection | None,
        *,
        exit_price: Decimal | None = None,
        discard: bool = False,
    ) -> dict[str, Any]:
        """生成离场事件的 MFE/MAE 字段，必要时用退出价兜底计算。"""
        record = (
            self._excursion_tracker.get(protection.protection_id)
            if protection is not None
            else None
        )
        fields = build_excursion_fields(record, protection=protection, exit_price=exit_price)
        if discard and protection is not None:
            self._excursion_tracker.discard(protection.protection_id)
        return fields

    async def _summarize_order_fills(self, local_order_id: str) -> dict[str, Any]:
        """从 ``trade_fill`` 汇总本次离场单的手续费与已实现盈亏（不含开仓手续费）。"""
        if self._fill_lookup is None or not local_order_id:
            return summarize_fills(())
        try:
            fills = await self._fill_lookup(local_order_id)
        except Exception:
            logger.debug("direct.fill_lookup_failed", local_order_id=local_order_id)
            return summarize_fills(())
        return summarize_fills(fills)

    async def _summarize_strategy_fills(self, strategy_id: str) -> dict[str, Any]:
        """从 ``trade_fill`` 汇总策略全生命周期（开仓 + 平仓）总手续费与净盈亏。"""
        if self._strategy_fill_lookup is None or not strategy_id:
            return summarize_strategy_totals(())
        try:
            grouped = await self._strategy_fill_lookup([strategy_id])
        except Exception:
            logger.debug("direct.fill_lookup_failed", strategy_id=strategy_id, scope="strategy")
            return summarize_strategy_totals(())
        return summarize_strategy_totals(grouped.get(strategy_id, ()))

    async def start(self, strategy: StrategyDefinition) -> DirectRunResult:
        """启动 DIRECT 策略并完成首次开仓。

        未配置有效止损、全局停止或同交易对已有运行策略时拒绝启动。
        """
        if strategy.direct is None:
            raise StrategyValidationError("DIRECT 策略缺少 direct 配置")
        if strategy.status is StrategyStatus.RUNNING:
            return DirectRunResult(strategy, None, None, None, "策略已在运行")
        decision: dict[str, Any] | None = None
        direction = strategy.direct.direction
        if direction == "ai":
            if self._agent_repository is None:
                raise StrategyValidationError("AI 决策审计未配置，无法解析策略方向")
            decision = await self._agent_repository.latest_decision(
                strategy_id=strategy.strategy_id,
                symbol=strategy.symbol,
                fallback_by_symbol=True,
            )
            if (
                decision is None
                or decision.get("action") != "open_direct"
                or decision.get("direction") not in {"long", "short"}
            ):
                raise StrategyValidationError("没有可执行的 AI 开仓决策，请先运行 AI 分析")
            direction = str(decision["direction"])
        config = replace(strategy.direct, direction=direction)
        if self._leverage is not None:
            # 杠杆以账户-合约配置为准，策略里的值只作为无配置时的兜底。
            config = replace(
                config,
                leverage=await self._leverage.rate(
                    strategy.symbol, fallback=strategy.direct.leverage
                ),
            )
        if await self._repository.has_running_on_symbol(
            strategy.symbol, exclude_strategy_id=strategy.strategy_id
        ):
            raise StrategyValidationError(f"{strategy.symbol} 已有运行中的策略")

        await self._risk.guard_strategy_start(
            strategy_id=strategy.strategy_id,
            symbol=strategy.symbol,
            position_side=direction,
            strategy_notional=config.amount * Decimal(config.leverage),
        )
        risk_config = await self._risk.config_for(strategy.symbol)
        atr = await self._market.atr(
            strategy.symbol, risk_config.atr_timeframe, risk_config.atr_period
        )
        price = await self._market.price(strategy.symbol)
        plan = build_direct_plan(
            strategy_id=strategy.strategy_id,
            symbol=strategy.symbol,
            config=config,
            entry_price=price,
            atr=atr,
            atr_multiplier=risk_config.atr_multiplier,
            atr_timeframe=risk_config.atr_timeframe,
            atr_period=risk_config.atr_period,
            take_profit_atr_multiplier=risk_config.take_profit_atr_multiplier,
        )

        if decision is not None:
            plan.metadata.update(
                {
                    "ai_decision_id": decision.get("decision_id"),
                    "ai_confidence": decision.get("confidence"),
                    "ai_reason": decision.get("reason"),
                }
            )

        await self._trading.ensure_leverage(
            symbol=strategy.symbol,
            leverage=plan.leverage,
            position_side="both",
        )
        await self._repository.update_status(strategy.strategy_id, StrategyStatus.STARTING)
        stop_distance = abs(plan.price - plan.stop_loss_price)
        atr_band = atr * risk_config.atr_multiplier
        stop_atr_ratio = (
            str((stop_distance / atr_band).quantize(Decimal("0.0001"))) if atr_band > 0 else None
        )
        stop_atr_multiple = (
            str((stop_distance / atr).quantize(Decimal("0.0001"))) if atr > 0 else None
        )
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.PLAN_GENERATED,
            status="planned",
            message=f"{plan.side} {money_text(plan.volume)} @ {money_text(plan.price)}",
            payload={
                "stop_source": plan.reason,
                "entry_price": str(plan.price),
                "stop_price": str(plan.stop_loss_price),
                "stop_loss_price": str(plan.stop_loss_price),
                "stop_distance": str(stop_distance),
                "stop_atr_multiple": stop_atr_multiple,
                "take_profit_price": (
                    str(plan.take_profit_price) if plan.take_profit_price is not None else None
                ),
                "atr": str(atr),
                "atr_value": str(atr),
                "atr_timeframe": risk_config.atr_timeframe,
                "atr_period": risk_config.atr_period,
                "atr_multiplier": str(risk_config.atr_multiplier),
                "stop_atr_ratio": stop_atr_ratio,
                "position_side": plan.position_side,
                "amount": str(config.amount),
                "notional": str(plan.notional),
                "leverage": plan.leverage,
                "ai_decision_id": decision.get("decision_id") if decision else None,
                "ai_confidence": decision.get("confidence") if decision else None,
                "ai_reason": decision.get("reason") if decision else None,
            },
        )

        is_limit = config.entry_type == "limit" and config.entry_price is not None
        request = OrderRequest(
            symbol=strategy.symbol,
            side=OrderSide.BUY if plan.side == "buy" else OrderSide.SELL,
            volume=plan.volume,
            order_type=OrderType.LIMIT if is_limit else OrderType.MARKET,
            price=plan.price if is_limit else None,
            time_in_force=TimeInForce.GTC,
            position_side=(
                PositionSide.LONG if plan.position_side == "long" else PositionSide.SHORT
            ),
            reduce_only=False,
            strategy_id=strategy.strategy_id,
            idempotency_key=f"direct_open_{strategy.strategy_id}",
            leverage=plan.leverage,
            notional=plan.notional,
            stop_loss_price=plan.stop_loss_price,
            take_profit_price=plan.take_profit_price,
            metadata=dict(plan.metadata),
        )
        try:
            order = await self._trading.open_position(request)
        except Exception as exc:
            logger.exception(
                "strategy.direct_open_failed",
                strategy_id=strategy.strategy_id,
                error=str(exc),
            )
            await self._repository.update_status(
                strategy.strategy_id,
                StrategyStatus.ERROR,
                error=f"开仓失败: {exc}",
            )
            await self._repository.append_execution(
                strategy.strategy_id,
                StrategyEventType.ERROR,
                status="open_failed",
                message=str(exc),
            )
            raise

        if order.status is OrderStatus.REJECTED:
            updated = await self._repository.update_status(
                strategy.strategy_id,
                StrategyStatus.ERROR,
                error=order.error_message or "开仓被交易所拒绝",
            )
            await self._repository.append_execution(
                strategy.strategy_id,
                StrategyEventType.ERROR,
                status=order.status.value,
                message=order.error_message or "开仓被拒绝",
            )
            return DirectRunResult(updated, plan, order, None, "开仓被拒绝")

        if is_limit and order.status not in {OrderStatus.FILLED, OrderStatus.UNKNOWN}:
            updated_cfg = replace(config, pending_order_id=order.local_order_id)
            await self._repository.update_config(strategy.strategy_id, direct=updated_cfg)
            protection_id = None
            if order.filled_volume > 0:
                entry = order.avg_price if order.avg_price > 0 else plan.price
                protection = await self._risk.create_protection(
                    strategy_id=strategy.strategy_id,
                    symbol=strategy.symbol,
                    position_side=plan.position_side,
                    entry_price=entry,
                    atr=atr,
                    atr_timeframe=risk_config.atr_timeframe,
                    atr_period=risk_config.atr_period,
                    atr_multiplier=risk_config.atr_multiplier,
                    stop_loss_price_value=plan.stop_loss_price,
                    take_profit_price_value=plan.take_profit_price,
                    target2_price_value=config.target2_price,
                    min_volume=config.min_volume,
                    note="direct partial fill protection",
                )
                protection_id = protection.protection_id
                await self._risk.confirm_protection(
                    protection.protection_id, note="限价部分成交即时保护"
                )
            updated = await self._repository.update_status(
                strategy.strategy_id, StrategyStatus.PENDING_ENTRY
            )
            await self._repository.append_execution(
                strategy.strategy_id,
                StrategyEventType.ORDER_PLACED,
                status="pending_entry",
                message=f"限价挂单 {plan.side} {money_text(plan.volume)} @ {money_text(plan.price)}",
                payload={
                    "local_order_id": order.local_order_id,
                    "entry_price": str(plan.price),
                    "stop_loss_price": str(plan.stop_loss_price),
                    "signal_id": config.signal_id,
                },
            )
            return DirectRunResult(updated, plan, order, protection_id, "限价挂单等待入场")

        entry = order.avg_price if order.avg_price > 0 else price
        protection_id = None
        try:
            protection = await self._risk.create_protection(
                strategy_id=strategy.strategy_id,
                symbol=strategy.symbol,
                position_side=plan.position_side,
                entry_price=entry,
                atr=atr,
                atr_timeframe=risk_config.atr_timeframe,
                atr_period=risk_config.atr_period,
                atr_multiplier=risk_config.atr_multiplier,
                stop_loss_price_value=plan.stop_loss_price
                if config.stop_loss_price is not None
                else None,
                take_profit_price_value=plan.take_profit_price,
                target2_price_value=config.target2_price,
                min_volume=config.min_volume,
                note="direct initial protection",
            )
            protection_id = protection.protection_id
            await self._risk.confirm_protection(
                protection.protection_id, note="本地 Worker 监控兜底"
            )
        except Exception as exc:
            logger.exception(
                "strategy.direct_protection_failed",
                strategy_id=strategy.strategy_id,
                error=str(exc),
            )
            updated = await self._repository.update_status(
                strategy.strategy_id,
                StrategyStatus.ERROR,
                error=f"止损保护建立失败: {exc}",
            )
            await self._repository.append_execution(
                strategy.strategy_id,
                StrategyEventType.ERROR,
                status="protection_failed",
                message=str(exc),
            )
            return DirectRunResult(updated, plan, order, None, "止损保护建立失败")

        if order.status is OrderStatus.UNKNOWN:
            updated = await self._repository.update_status(
                strategy.strategy_id,
                StrategyStatus.ERROR,
                error="开仓状态不明确，禁止继续增加风险",
            )
            await self._repository.append_execution(
                strategy.strategy_id,
                StrategyEventType.ERROR,
                status="unknown",
                message=order.error_message or "开仓状态未知",
            )
            return DirectRunResult(updated, plan, order, protection_id, "开仓状态未知")

        open_fills = await self._summarize_order_fills(order.local_order_id)
        updated = await self._repository.update_status(strategy.strategy_id, StrategyStatus.RUNNING)
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.POSITION_OPENED,
            status="running",
            message=f"{plan.side} {money_text(order.filled_volume or plan.volume)}",
            payload={
                "local_order_id": order.local_order_id,
                "stop_loss_price": str(plan.stop_loss_price),
                "position_side": plan.position_side,
                "avg_fill_price": str(order.avg_price) if order.avg_price else None,
                "filled_volume": str(order.filled_volume or plan.volume),
                "fee": open_fills["fee"],
                "fee_currency": open_fills["fee_currency"],
            },
        )
        return DirectRunResult(updated, plan, order, protection_id, "已开仓")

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
        """停止策略；若存在未成交限价入场挂单则先撤单，绝不留下无主孤儿挂单。

        不会取消已有仓位的强制止损；撤单瞬间若发生成交，则立即挂载止损保护并转 ``RUNNING``。
        """
        was_pending = strategy.status is StrategyStatus.PENDING_ENTRY
        if (
            was_pending
            and strategy.direct is not None
            and strategy.direct.pending_order_id
        ):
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

    async def migrate_pending_entry(
        self,
        strategy: StrategyDefinition,
        new_config: DirectConfig,
        *,
        reason: str = "signal_migrated",
    ) -> DirectRunResult:
        """撤销未成交的限价入场挂单，并按新信号参数改价重挂（保持同一策略）。

        仅当旧挂单仍处于 ``PENDING_ENTRY`` 且完全未成交时允许迁移；撤单时若发生
        成交则立即挂保护并转 ``RUNNING``，不再重挂，避免丢失已有仓位保护。
        """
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
        """入场看守（DirectEntryWatcher）：巡检全部 PENDING_ENTRY 限价单的成交、部分成交、超时与失效撤单。"""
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

            # 4) 检查超时 / 结构失效 / 未成交拉飞漂移撤单条件。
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

    async def _sync_signal_status(
        self,
        signal_id: str | None,
        new_status: str,
        *,
        expected_statuses: tuple[str, ...] | None = None,
        reject_code: str | None = None,
    ) -> None:
        if not signal_id or self._signal_status is None:
            return
        kwargs: dict[str, Any] = {
            "new_status": new_status,
            "expected_statuses": expected_statuses,
        }
        if reject_code is not None:
            kwargs["reject_code"] = reject_code
        try:
            await self._signal_status.transition_status(signal_id, **kwargs)
        except Exception as exc:
            logger.warning("direct.signal_sync_failed", signal_id=signal_id, error=str(exc))

    async def _close_linked_signals(self, strategy_id: str, new_status: str = "closed") -> None:
        """按策略关联收口信号（覆盖 ``direct.signal_id`` 缺失但信号已绑定策略的场景）。"""
        if not strategy_id or self._signal_status is None:
            return
        closer = getattr(self._signal_status, "close_signals_for_strategy", None)
        if closer is None:
            return
        try:
            await closer(strategy_id, new_status=new_status)
        except Exception as exc:
            logger.warning("direct.signal_close_failed", strategy_id=strategy_id, error=str(exc))


__all__ = ["DirectRunResult", "DirectStrategyEngine"]
