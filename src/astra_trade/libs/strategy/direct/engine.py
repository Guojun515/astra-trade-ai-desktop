"""DIRECT 策略执行引擎。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

import structlog

from astra_trade.libs.common.money import money_text
from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.domain.risk import ProtectionStatus
from astra_trade.libs.domain.strategy import (
    StrategyDefinition,
    StrategyEventType,
    StrategyStatus,
    StrategyValidationError,
    TradePlan,
)
from astra_trade.libs.domain.trading import (
    OrderRequest,
    OrderSide,
    OrderSnapshot,
    OrderStatus,
    OrderType,
    PositionSide,
    TimeInForce,
)
from astra_trade.libs.storage.repositories.agent import AgentRepository
from astra_trade.libs.storage.repositories.leverage import LeverageRepository
from astra_trade.libs.storage.repositories.strategy import StrategyRepository
from astra_trade.libs.strategy.direct.planner import build_direct_plan
from astra_trade.libs.strategy.protocols import MarketData
from astra_trade.libs.trading.engine.engine import TradingEngine
from astra_trade.libs.trading.risk.manager import RiskManager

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
        agent_repository: AgentRepository | None = None,
        leverage: LeverageRepository | None = None,
        signal_repository: Any | None = None,
    ) -> None:
        """绑定仓储、交易引擎、风控、行情、AI 决策审计与账户杠杆配置。"""
        self._repository = repository
        self._trading = trading
        self._risk = risk
        self._market = market
        self._agent_repository = agent_repository
        self._leverage = leverage
        self._signal_repository = signal_repository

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
                strategy_id=strategy.strategy_id, symbol=strategy.symbol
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
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.PLAN_GENERATED,
            status="planned",
            message=f"{plan.side} {money_text(plan.volume)} @ {money_text(plan.price)}",
            payload={
                "stop_loss_price": str(plan.stop_loss_price),
                "take_profit_price": (
                    str(plan.take_profit_price) if plan.take_profit_price is not None else None
                ),
                "atr": str(atr),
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
                stop_loss_price_value=plan.stop_loss_price if config.stop_loss_price is not None else None,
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
        """平掉策略持仓并关闭止损保护。"""
        direction = await self._position_side(strategy)
        positions = await self._trading.positions()
        position = next(
            (
                item
                for item in positions
                if item.symbol == strategy.symbol and item.position_side.value == direction
            ),
            None,
        )
        if position is None or position.volume <= 0:
            await self._repository.update_status(strategy.strategy_id, final_status)
            if strategy.direct is not None:
                await self._sync_signal_status(strategy.direct.signal_id, "closed")
            return None

        order = await self._trading.close_position(
            symbol=strategy.symbol,
            position_side=position.position_side,
            volume=position.available or position.volume,
            strategy_id=strategy.strategy_id,
            idempotency_key=f"direct_close_{strategy.strategy_id}_{uuid.uuid4().hex[:8]}",
            reason=reason,
        )
        protection = await self._risk.latest_protection(strategy.strategy_id)
        if protection is not None:
            await self._risk.mark_protection(
                protection.protection_id,
                ProtectionStatus.CLOSED,
                reason=reason,
            )
        await self._repository.update_status(strategy.strategy_id, final_status)
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.POSITION_CLOSED,
            status=order.status.value,
            message=reason,
            payload={"local_order_id": order.local_order_id},
        )
        if strategy.direct is not None:
            await self._sync_signal_status(strategy.direct.signal_id, "closed")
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

    async def stop(self, strategy: StrategyDefinition, *, reason: str = "") -> StrategyDefinition:
        """停止策略；不会取消已有仓位的强制止损。"""
        await self._repository.update_status(strategy.strategy_id, StrategyStatus.STOPPING)
        await self._repository.append_execution(
            strategy.strategy_id,
            StrategyEventType.STOPPED,
            status="stopping",
            message=reason,
        )
        updated = await self._repository.update_status(
            strategy.strategy_id, StrategyStatus.STOPPED
        )
        if strategy.direct is not None and strategy.direct.signal_id:
            target_signal_status = (
                "invalidated"
                if strategy.status is StrategyStatus.PENDING_ENTRY
                else "closed"
            )
            await self._sync_signal_status(
                strategy.direct.signal_id,
                target_signal_status,
                expected_statuses=("pending_entry", "filled", "approved"),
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
                await self._repository.append_execution(
                    strategy.strategy_id,
                    StrategyEventType.POSITION_OPENED,
                    status="running",
                    message=f"限价入场成交 @ {money_text(order.avg_price or cfg.entry_price or price)}",
                    payload={"local_order_id": order.local_order_id},
                )
                await self._sync_signal_status(cfg.signal_id, "filled")
                handled += 1
                continue

            # 2) 已被交易所撤销或拒绝且未成交 -> 置 EXPIRED。
            if order.status in {OrderStatus.CANCELED, OrderStatus.REJECTED} and order.filled_volume <= 0:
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
                and (price >= cfg.entry_drift_ceiling if is_long else price <= cfg.entry_drift_ceiling)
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
                await self._repository.update_status(strategy.strategy_id, StrategyStatus.EXPIRED)
                await self._repository.append_execution(
                    strategy.strategy_id,
                    StrategyEventType.STOPPED,
                    status="expired",
                    message=cancel_reason,
                    payload={"local_order_id": order_id, "price": str(price)},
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
        entry = order.avg_price if order.avg_price > 0 else (cfg.entry_price or await self._market.price(strategy.symbol))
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
    ) -> None:
        if not signal_id or self._signal_repository is None:
            return
        try:
            await self._signal_repository.transition_status(
                signal_id,
                new_status=new_status,
                expected_statuses=expected_statuses,
            )
        except Exception as exc:
            logger.warning("direct.signal_sync_failed", signal_id=signal_id, error=str(exc))


__all__ = ["DirectRunResult", "DirectStrategyEngine"]
