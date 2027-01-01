"""DIRECT 策略执行引擎。"""

from __future__ import annotations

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
from astra_trade.backend.modules.trading.common import (
    ExcursionTracker,
    build_excursion_fields,
    summarize_fills,
    summarize_strategy_totals,
)
from astra_trade.backend.modules.trading.engine.direct.exit import DirectExitMixin
from astra_trade.backend.modules.trading.engine.direct.pending import DirectPendingEntryMixin
from astra_trade.backend.modules.trading.engine.direct.planner import build_direct_plan
from astra_trade.backend.modules.trading.engine.engine import TradingEngine
from astra_trade.backend.modules.trading.repository import StrategyRepository
from astra_trade.backend.modules.trading.service import RiskManager
from astra_trade.common.domain.risk import StopProtection
from astra_trade.common.domain.strategy import (
    StrategyDefinition,
    StrategyEventType,
    StrategyStatus,
    StrategyValidationError,
    TradePlan,
)
from astra_trade.common.domain.trading import (
    ExecutionPolicy,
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

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class DirectRunResult:
    """DIRECT 开仓结果。"""

    strategy: StrategyDefinition
    plan: TradePlan | None
    order: OrderSnapshot | None
    protection_id: str | None
    message: str = ""


class DirectStrategyEngine(DirectExitMixin, DirectPendingEntryMixin):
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
        stop_monitor: Any | None = None,
        execution_policy: ExecutionPolicy | None = None,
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
        self._stop_monitor = stop_monitor
        self._execution_policy = execution_policy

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

    async def _attach_native_stop_safe(
        self,
        protection: StopProtection,
        volume: Decimal,
        *,
        margin_mode: str | None = None,
    ) -> None:
        """开仓成交后尽力挂出交易所原生条件止损单（失败仅告警，由本地监控兜底与重试）。"""
        monitor = self._stop_monitor
        ensurer = getattr(monitor, "ensure_native_stop", None) if monitor is not None else None
        if not callable(ensurer) or volume <= 0:
            return
        try:
            await ensurer(protection, volume, margin_mode=margin_mode)
        except Exception as exc:
            logger.warning(
                "strategy.direct_native_stop_failed",
                strategy_id=strategy_id_safe(protection),
                protection_id=protection.protection_id,
                error=str(exc),
            )

    async def start(
        self,
        strategy: StrategyDefinition,
        *,
        execution_policy: ExecutionPolicy | None = None,
    ) -> DirectRunResult:
        """启动 DIRECT 策略并完成首次开仓。"""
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
        trigger_tf = (
            str(
                (decision or {}).get("trigger_timeframe")
                or plan.metadata.get("trigger_timeframe")
                or ""
            )
            .strip()
            .lower()
        )
        effective_policy = execution_policy or self._execution_policy
        if effective_policy is None and is_limit and trigger_tf in {"1m", "5m"}:
            effective_policy = ExecutionPolicy(
                mode="post_only",
                post_only_timeout_ms=15_000,
                on_timeout="cancel",
            )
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
        if effective_policy is not None:
            request = effective_policy.apply(request)
        is_pending_limit = request.order_type in {OrderType.LIMIT, OrderType.POST_ONLY}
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

        if is_pending_limit and order.status not in {OrderStatus.FILLED, OrderStatus.UNKNOWN}:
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
                await self._attach_native_stop_safe(
                    protection, order.filled_volume, margin_mode=order.margin_mode
                )
            updated = await self._repository.update_status(
                strategy.strategy_id, StrategyStatus.PENDING_ENTRY
            )
            placed_payload: dict[str, Any] = {
                "local_order_id": order.local_order_id,
                "entry_price": str(plan.price),
                "stop_loss_price": str(plan.stop_loss_price),
                "signal_id": config.signal_id,
                "order_type": request.order_type.value,
            }
            if "execution_policy" in request.metadata:
                placed_payload["execution_policy"] = dict(request.metadata["execution_policy"])
            await self._repository.append_execution(
                strategy.strategy_id,
                StrategyEventType.ORDER_PLACED,
                status="pending_entry",
                message=f"限价挂单 {plan.side} {money_text(plan.volume)} @ {money_text(plan.price)}",
                payload=placed_payload,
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
            if order.status is not OrderStatus.UNKNOWN:
                await self._attach_native_stop_safe(
                    protection,
                    order.filled_volume or plan.volume,
                    margin_mode=order.margin_mode,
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


def strategy_id_safe(protection: StopProtection) -> str:
    """安全提取保护记录关联策略 ID。"""
    return str(getattr(protection, "strategy_id", "") or "")


__all__ = ["DirectRunResult", "DirectStrategyEngine"]
