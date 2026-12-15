"""DIRECT 策略执行引擎。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

import structlog

from astra_trade.libs.common.money import money_text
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
    ) -> None:
        """绑定仓储、交易引擎、风控、行情、AI 决策审计与账户杠杆配置。"""
        self._repository = repository
        self._trading = trading
        self._risk = risk
        self._market = market
        self._agent_repository = agent_repository
        self._leverage = leverage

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

        request = OrderRequest(
            symbol=strategy.symbol,
            side=OrderSide.BUY if plan.side == "buy" else OrderSide.SELL,
            volume=plan.volume,
            order_type=OrderType.MARKET,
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

        entry = order.avg_price if order.avg_price > 0 else price
        protection_id: str | None = None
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
                take_profit_price_value=plan.take_profit_price,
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
        return await self._repository.update_status(strategy.strategy_id, StrategyStatus.STOPPED)


__all__ = ["DirectRunResult", "DirectStrategyEngine"]
