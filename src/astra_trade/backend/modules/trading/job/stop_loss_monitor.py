"""本地止损与止盈监控。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from decimal import ROUND_DOWN, Decimal
from typing import TYPE_CHECKING, Any

import structlog

from astra_trade.backend.infra.ports import SignalStatusUpdater
from astra_trade.backend.modules.trading.adapters import PriceProvider
from astra_trade.backend.modules.trading.common import (
    ExcursionTracker,
    build_excursion_fields,
    classify_exit_cause,
    summarize_fills,
    summarize_strategy_totals,
)
from astra_trade.common.domain.risk import ProtectionStatus, StopProtection
from astra_trade.common.domain.strategy import StrategyEventType, StrategyStatus
from astra_trade.common.domain.trading import FillSnapshot, PositionSide
from astra_trade.common.utils.money import clean_decimal
from astra_trade.common.utils.time import utc_now_ms

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.repository import StrategyRepository
    from astra_trade.backend.modules.trading.service import RiskManager

logger = structlog.get_logger(__name__)


def _classify_exit_cause(
    protection: StopProtection,
    reason: str,
    *,
    trailing_tightened: bool = False,
) -> str:
    """将止损/止盈监控触发原因归一化为标准 ``exit_cause`` 枚举。"""
    return classify_exit_cause(
        reason,
        protection=protection,
        trailing_tightened=trailing_tightened,
    )


class StopLossMonitor:
    """可重启的本地止损保护兜底监控器。"""

    def __init__(
        self,
        engine: Any,
        risk: RiskManager,
        prices: PriceProvider,
        *,
        strategy_repository: StrategyRepository | None = None,
        fill_lookup: Callable[[str], Awaitable[list[FillSnapshot]]] | None = None,
        strategy_fill_lookup: (
            Callable[[Sequence[str]], Awaitable[dict[str, list[FillSnapshot]]]] | None
        ) = None,
        signal_status: SignalStatusUpdater | None = None,
        excursion_tracker: ExcursionTracker | None = None,
        ws_price_provider: Callable[[str], tuple[Decimal, int] | None] | None = None,
        ws_max_stale_ms: int = 5_000,
    ) -> None:
        self._engine = engine
        self._risk = risk
        self._prices = prices
        self._strategy_repository = strategy_repository
        self._fill_lookup = fill_lookup
        self._strategy_fill_lookup = strategy_fill_lookup
        self._signal_status = signal_status
        self._protections: dict[str, StopProtection] = {}
        self._trailing_tightened: set[str] = set()
        # 止损平仓失败时的指数退避重试表：protection_id -> (已失败次数, 下次重试毫秒时间戳)。
        self._retry_state: dict[str, tuple[int, int]] = {}
        self._excursion_tracker = excursion_tracker or ExcursionTracker()
        self._excursions = self._excursion_tracker.records
        self._ws_price_provider = ws_price_provider
        self._ws_max_stale_ms = ws_max_stale_ms
        # 记录已挂出的交易所原生保护单及对应止损价（严格遵守只紧不松）。
        self._native_stops: dict[str, tuple[str, Decimal]] = {}

    def set_ws_price_provider(
        self,
        provider: Callable[[str], tuple[Decimal, int] | None] | None,
        *,
        max_stale_ms: int = 5_000,
    ) -> None:
        """注入内存 WS 最新价读取回调（超期自动回退 REST）。"""
        self._ws_price_provider = provider
        self._ws_max_stale_ms = max(1_000, int(max_stale_ms))

    async def _latest_price(self, symbol: str) -> Decimal:
        """优先读取未超期的内存 WS 最新价；缺失或超期时回退 REST。"""
        provider = self._ws_price_provider
        if provider is not None:
            sample = provider(symbol)
            if sample is not None:
                ws_price, ts_ms = sample
                if ws_price > 0 and utc_now_ms() - ts_ms <= self._ws_max_stale_ms:
                    return ws_price
        return await self._prices.price(symbol)

    @staticmethod
    def is_tighter_stop(position_side: str, current_stop: Decimal, new_stop: Decimal) -> bool:
        """判定新止损价是否严格比旧止损价更紧（只紧不松）。"""
        if position_side == "long":
            return new_stop > current_stop
        return new_stop < current_stop

    async def ensure_native_stop(
        self,
        protection: StopProtection,
        volume: Decimal,
        *,
        adapter: Any | None = None,
    ) -> str | None:
        """在交易所侧挂出或收紧 ``reduce_only`` 原生保护单（不撤销重启前已挂保护单）。"""
        placer = getattr(adapter, "place_stop_order", None) if adapter is not None else None
        if placer is None or volume <= 0:
            return None
        existing = self._native_stops.get(protection.protection_id)
        if existing is not None:
            existing_oid, existing_price = existing
            if not self.is_tighter_stop(
                protection.position_side, existing_price, protection.stop_loss_price
            ):
                return existing_oid
        try:
            order = await placer(
                symbol=protection.symbol,
                position_side=PositionSide(protection.position_side),
                volume=volume,
                stop_price=protection.stop_loss_price,
                client_order_id=f"sl_{protection.protection_id[:12]}_{utc_now_ms() % 100000}",
            )
            oid = str(getattr(order, "exchange_order_id", "") or "")
            if oid:
                self._native_stops[protection.protection_id] = (oid, protection.stop_loss_price)
                return oid
        except Exception as exc:
            logger.warning(
                "risk.native_stop_place_failed",
                protection_id=protection.protection_id,
                symbol=protection.symbol,
                error=str(exc),
            )
        return None

    def _sync_restored_state(self, items: list[StopProtection]) -> None:
        for item in items:
            self._excursion_tracker.restore(item)
            if (
                item.initial_stop_loss_price is not None
                and item.stop_loss_price != item.initial_stop_loss_price
            ):
                self._trailing_tightened.add(item.protection_id)

    async def _update_excursion(self, protection: StopProtection, price: Decimal) -> None:
        """按每次巡检行情累计持仓期间的最大顺向/逆向波动，并在刷新极值时持久化。"""
        prev = self._excursion_tracker.records.get(protection.protection_id)
        prev_mfe = prev.get("mfe_price") if prev else None
        prev_mae = prev.get("mae_price") if prev else None
        updated = self._excursion_tracker.update(protection, price)
        if updated is None:
            return
        if updated.get("mfe_price") == prev_mfe and updated.get("mae_price") == prev_mae:
            return
        saver = getattr(self._risk, "save_excursion", None)
        payload = self._excursion_tracker.serialize(protection.protection_id)
        if saver is not None and payload is not None:
            try:
                await saver(protection.protection_id, payload)
            except Exception as exc:
                logger.debug(
                    "risk.excursion_persist_failed",
                    protection_id=protection.protection_id,
                    error=str(exc),
                )

    async def _close_linked_signals(self, strategy_id: str) -> None:
        """全平后收口关联信号状态（覆盖信号仅通过 strategy_id 绑定的场景）。"""
        if self._signal_status is None:
            return
        closer = getattr(self._signal_status, "close_signals_for_strategy", None)
        if closer is None:
            return
        try:
            await closer(strategy_id, new_status="closed")
        except Exception as exc:
            logger.warning("risk.signal_close_failed", strategy_id=strategy_id, error=str(exc))

    async def _summarize_order_fills(self, local_order_id: str) -> dict[str, Any]:
        """从 ``trade_fill`` 汇总本次离场单的手续费与已实现盈亏（不含开仓手续费）。"""
        if self._fill_lookup is None or not local_order_id:
            return summarize_fills(())
        try:
            fills = await self._fill_lookup(local_order_id)
        except Exception:
            logger.debug("risk.stop_fill_lookup_failed", local_order_id=local_order_id)
            return summarize_fills(())
        return summarize_fills(fills)

    async def _summarize_strategy_fills(self, strategy_id: str) -> dict[str, Any]:
        """从 ``trade_fill`` 汇总策略全生命周期（开仓 + 平仓）总手续费与净盈亏。"""
        if self._strategy_fill_lookup is None or not strategy_id:
            return summarize_strategy_totals(())
        try:
            grouped = await self._strategy_fill_lookup([strategy_id])
        except Exception:
            logger.debug(
                "risk.stop_fill_lookup_failed",
                strategy_id=strategy_id,
                scope="strategy",
            )
            return summarize_strategy_totals(())
        return summarize_strategy_totals(grouped.get(strategy_id, ()))

    async def _record_exit_event(
        self,
        protection: StopProtection,
        order: Any,
        *,
        trigger_reason: str,
        trigger_price: Decimal,
        partial: bool = False,
    ) -> None:
        """向策略执行时间线写入结构化离场事件（含标准 ``exit_cause`` 与真实成交盈亏）。"""
        if self._strategy_repository is None or not protection.strategy_id:
            return
        exit_cause = _classify_exit_cause(
            protection,
            trigger_reason,
            trailing_tightened=protection.protection_id in self._trailing_tightened,
        )
        local_order_id = str(getattr(order, "local_order_id", "") or "")
        fill_metrics = await self._summarize_order_fills(local_order_id)
        # 仅在全平时写入策略级 total_fee / net_pnl（开+平全部费用）；部分止盈保持 None。
        strategy_totals = (
            summarize_strategy_totals(())
            if partial
            else await self._summarize_strategy_fills(protection.strategy_id)
        )
        status_obj = getattr(order, "status", None)
        status_text = (
            str(getattr(status_obj, "value", status_obj))
            if status_obj is not None
            else ("partial" if partial else "filled")
        )
        avg_price = getattr(order, "avg_price", None)
        filled_vol = getattr(order, "filled_volume", None)
        updated_at = getattr(order, "updated_at_ms", None)
        ref_price = (
            protection.take_profit_price
            if exit_cause == "take_profit"
            else protection.stop_loss_price
        )
        slippage_abs: str | None = None
        slippage_pct: str | None = None
        if ref_price is not None and ref_price > 0 and avg_price:
            exec_dec = Decimal(str(avg_price))
            # 正数表示不利滑点：多单卖出价低于目标/止损价，空单买入价高于目标/止损价
            adverse = (
                ref_price - exec_dec if protection.position_side == "long" else exec_dec - ref_price
            )
            slippage_abs = str(clean_decimal(adverse))
            slippage_pct = str((adverse / ref_price).quantize(Decimal("0.000001")))
        excursion_fields = build_excursion_fields(
            self._excursion_tracker.get(protection.protection_id),
            protection=protection,
            exit_price=(
                Decimal(str(avg_price))
                if avg_price
                else Decimal(str(trigger_price))
                if trigger_price is not None
                else None
            ),
        )
        try:
            await self._strategy_repository.append_execution(
                protection.strategy_id,
                StrategyEventType.POSITION_CLOSED,
                status=status_text,
                message=f"{exit_cause}@{trigger_price}",
                payload={
                    "local_order_id": local_order_id or None,
                    "exit_cause": exit_cause,
                    "exit_kind": exit_cause,
                    "trigger_reason": trigger_reason,
                    "trigger_price": str(trigger_price),
                    "reference_price": str(ref_price) if ref_price is not None else None,
                    "slippage_abs": slippage_abs,
                    "slippage_pct": slippage_pct,
                    **excursion_fields,
                    "partial": partial,
                    "exit_price": str(avg_price) if avg_price else None,
                    "exit_qty": str(filled_vol) if filled_vol else None,
                    # 离场单口径：仅包含本次平仓订单成交的手续费与盈亏。
                    "fee": fill_metrics["fee"],
                    "fee_currency": fill_metrics["fee_currency"],
                    "realized_pnl": fill_metrics["realized_pnl"],
                    "realized_pnl_net": fill_metrics["realized_pnl_net"],
                    # 策略全生命周期口径（仅全平时有值）：包含开仓与平仓全部手续费。
                    "total_fee": strategy_totals["total_fee"],
                    "net_pnl": strategy_totals["net_pnl"],
                    "closed_at_ms": updated_at,
                },
            )
            if not partial:
                # 全平离场后同步将策略状态置为 STOPPED，防止继续停留在 running 阻塞后续开仓。
                await self._strategy_repository.update_status(
                    protection.strategy_id, StrategyStatus.STOPPED
                )
                if self._signal_status is not None:
                    strat = await self._strategy_repository.get(protection.strategy_id)
                    sig_id = (
                        strat.direct.signal_id
                        if strat is not None and strat.direct is not None
                        else None
                    )
                    if sig_id:
                        await self._signal_status.transition_status(
                            sig_id,
                            new_status="closed",
                            expected_statuses=("pending_entry", "filled", "approved"),
                        )
                    await self._close_linked_signals(protection.strategy_id)
        except Exception as exc:
            logger.warning(
                "risk.stop_exit_event_failed",
                strategy_id=protection.strategy_id,
                error=str(exc),
            )

    async def _record_missing_position_exit(
        self,
        protection: StopProtection,
        *,
        trigger_reason: str,
        trigger_price: Decimal,
    ) -> None:
        """触发保护时持仓已不存在：补写离场事件并联动停止策略/收口信号。"""
        if self._strategy_repository is None or not protection.strategy_id:
            return
        exit_cause = classify_exit_cause(
            trigger_reason,
            protection=protection,
            trailing_tightened=protection.protection_id in self._trailing_tightened,
        )
        excursion_fields = build_excursion_fields(
            self._excursion_tracker.get(protection.protection_id),
            protection=protection,
        )
        try:
            await self._strategy_repository.append_execution(
                protection.strategy_id,
                StrategyEventType.POSITION_CLOSED,
                status="closed",
                message=f"{exit_cause}@{trigger_price}",
                payload={
                    "local_order_id": None,
                    "exit_cause": exit_cause,
                    "exit_kind": exit_cause,
                    "trigger_reason": trigger_reason,
                    "trigger_price": str(trigger_price),
                    "note": "position_missing",
                    **excursion_fields,
                    "partial": False,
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
            await self._strategy_repository.update_status(
                protection.strategy_id, StrategyStatus.STOPPED
            )
            if self._signal_status is not None:
                strat = await self._strategy_repository.get(protection.strategy_id)
                sig_id = (
                    strat.direct.signal_id
                    if strat is not None and strat.direct is not None
                    else None
                )
                if sig_id:
                    await self._signal_status.transition_status(
                        sig_id,
                        new_status="closed",
                        expected_statuses=("pending_entry", "filled", "approved"),
                    )
                await self._close_linked_signals(protection.strategy_id)
        except Exception as exc:
            logger.warning(
                "risk.missing_position_exit_event_failed",
                strategy_id=protection.strategy_id,
                error=str(exc),
            )

    @property
    def protections(self) -> list[StopProtection]:
        return list(self._protections.values())

    async def restore(self) -> int:
        items = await self._risk.active_protections()
        self._protections = {item.protection_id: item for item in items}
        self._sync_restored_state(items)
        if items:
            logger.info("risk.protections_restored", count=len(items))
        return len(items)

    async def check_once(self) -> list[str]:
        """检查所有活跃保护：先同步最新保护列表，再判定止损/止盈与保本移动止损。"""
        items = await self._risk.active_protections()
        self._protections = {item.protection_id: item for item in items}
        self._sync_restored_state(items)
        now_ms = utc_now_ms()
        triggered: list[str] = []
        for protection in list(self._protections.values()):
            retry_info = self._retry_state.get(protection.protection_id)
            retry_due = retry_info is not None and now_ms >= retry_info[1]
            is_retryable_unknown = (
                protection.status is ProtectionStatus.UNKNOWN
                and ("平仓" in protection.note or retry_info is not None)
            )
            if (
                protection.status not in {ProtectionStatus.ACTIVE, ProtectionStatus.PENDING}
                and not is_retryable_unknown
            ):
                continue
            if retry_info is not None and not retry_due:
                continue
            price = await self._latest_price(protection.symbol)
            await self._update_excursion(protection, price)
            if protection.should_trigger(price):
                await self._trigger(protection, price, "stop_loss")
                triggered.append(protection.protection_id)
            elif protection.should_take_profit(price):
                if not protection.t1_triggered and protection.target2_price is not None:
                    await self._trigger_partial_t1(protection, price)
                else:
                    await self._trigger(
                        protection,
                        price,
                        "take_profit_t2" if protection.t1_triggered else "take_profit",
                    )
                    triggered.append(protection.protection_id)
            else:
                await self._maybe_tighten_trailing(protection, price)
        return triggered

    async def _maybe_tighten_trailing(self, protection: StopProtection, price: Decimal) -> None:
        """浮盈达标后自动将止损收紧至保本位并随盈利方向移动追踪。

        启用 T1/T2 分批止盈时，在 T1 尚未触达前延迟推保本（除非浮盈已达 1.2R），
        避免正常回踩震荡提前扫出产生保本手续费磨损。
        """
        config = await self._risk.config_for(protection.symbol)
        trail_enabled = (
            protection.trailing_stop_enabled
            if protection.trailing_stop_enabled is not None
            else config.trailing_stop_enabled
        )
        if not trail_enabled:
            return
        if protection.target2_price is not None and not protection.t1_triggered:
            init_stop = protection.initial_stop_loss_price or protection.stop_loss_price
            init_risk = abs(protection.entry_price - init_stop)
            favorable = (
                price - protection.entry_price
                if protection.position_side == "long"
                else protection.entry_price - price
            )
            if init_risk > 0 and favorable < init_risk * Decimal("1.2"):
                return
        be_trigger = (
            protection.breakeven_trigger_atr
            if protection.breakeven_trigger_atr is not None
            else config.breakeven_trigger_atr
        )
        be_buffer = (
            protection.breakeven_fee_buffer
            if protection.breakeven_fee_buffer is not None
            else config.breakeven_fee_buffer
        )
        trail_atr = (
            protection.trailing_stop_atr
            if protection.trailing_stop_atr is not None
            else config.trailing_stop_atr
        )
        candidate = protection.trailing_stop_candidate(
            price,
            breakeven_trigger_atr=be_trigger,
            breakeven_fee_buffer=be_buffer,
            trailing_stop_atr=trail_atr,
        )
        if candidate is None:
            return
        await self._risk.tighten_stop(protection.protection_id, candidate)
        self._protections[protection.protection_id] = replace(protection, stop_loss_price=candidate)
        self._trailing_tightened.add(protection.protection_id)
        logger.info(
            "risk.trailing_stop_tightened",
            protection_id=protection.protection_id,
            symbol=protection.symbol,
            position_side=protection.position_side,
            price=str(price),
            old_stop=str(protection.stop_loss_price),
            new_stop=str(candidate),
        )

    async def _trigger_partial_t1(self, protection: StopProtection, price: Decimal) -> None:
        """T1 分批止盈：平仓 50% 并将剩余仓位止损推至保本 + 手续费缓冲；仅 1 张不可拆时直接推保本博 T2。"""
        positions = await self._engine.positions()
        position = next(
            (
                item
                for item in positions
                if item.symbol == protection.symbol
                and item.position_side.value == protection.position_side
            ),
            None,
        )
        if position is None or position.volume <= 0:
            await self._risk.mark_protection(
                protection.protection_id,
                ProtectionStatus.CLOSED,
                reason="持仓已不存在",
            )
            self._protections.pop(protection.protection_id, None)
            return

        config = await self._risk.config_for(protection.symbol)
        raw_fee_buf = (
            protection.breakeven_fee_buffer
            if protection.breakeven_fee_buffer is not None
            else config.breakeven_fee_buffer
        )
        fee_buf = max(raw_fee_buf, Decimal("0.0015"))
        be_stop = (
            protection.entry_price * (Decimal("1") + fee_buf)
            if protection.position_side == "long"
            else protection.entry_price * (Decimal("1") - fee_buf)
        )
        effective_stop = (
            max(protection.stop_loss_price, be_stop)
            if protection.position_side == "long"
            else min(protection.stop_loss_price, be_stop)
        )

        avail_vol = position.available or position.volume
        step = protection.min_volume if protection.min_volume > 0 else Decimal("1")
        close_units = ((avail_vol * protection.partial_ratio) / step).to_integral_value(
            rounding=ROUND_DOWN
        )
        close_vol = close_units * step
        rem_vol = avail_vol - close_vol

        if close_vol >= step and rem_vol >= step:
            order = await self._engine.close_position(
                symbol=protection.symbol,
                position_side=PositionSide(protection.position_side),
                volume=close_vol,
                strategy_id=protection.strategy_id,
                idempotency_key=f"tp1_{protection.protection_id}",
                reason="take_profit_t1",
            )
            await self._record_exit_event(
                protection,
                order,
                trigger_reason="take_profit_t1",
                trigger_price=price,
                partial=True,
            )

        await self._risk.mark_t1_triggered(
            protection.protection_id,
            new_stop_price=effective_stop,
            new_take_profit_price=protection.target2_price,
        )
        self._protections[protection.protection_id] = replace(
            protection,
            t1_triggered=True,
            stop_loss_price=effective_stop,
            take_profit_price=protection.target2_price,
        )
        self._trailing_tightened.add(protection.protection_id)
        logger.info(
            "risk.partial_t1_completed",
            protection_id=protection.protection_id,
            symbol=protection.symbol,
            price=str(price),
            closed_volume=str(close_vol if (close_vol >= step and rem_vol >= step) else 0),
            breakeven_stop=str(effective_stop),
            next_target=str(protection.target2_price),
        )

    async def _trigger(
        self,
        protection: StopProtection,
        price: Decimal,
        reason: str,
    ) -> None:
        positions = await self._engine.positions()
        position = next(
            (
                item
                for item in positions
                if item.symbol == protection.symbol
                and item.position_side.value == protection.position_side
            ),
            None,
        )
        if position is None or position.volume <= 0:
            await self._risk.mark_protection(
                protection.protection_id,
                ProtectionStatus.CLOSED,
                reason="持仓已不存在",
            )
            self._protections.pop(protection.protection_id, None)
            self._trailing_tightened.discard(protection.protection_id)
            await self._record_missing_position_exit(
                protection,
                trigger_reason=reason,
                trigger_price=price,
            )
            self._excursion_tracker.discard(protection.protection_id)
            return

        await self._risk.mark_protection(
            protection.protection_id,
            ProtectionStatus.TRIGGERED,
            reason=f"{reason}@{price}",
        )
        try:
            order = await self._engine.close_position(
                symbol=protection.symbol,
                position_side=PositionSide(protection.position_side),
                volume=position.available or position.volume,
                strategy_id=protection.strategy_id,
                idempotency_key=f"stop_{protection.protection_id}_{reason}",
                reason=reason,
            )
        except Exception as exc:
            prev_attempts = self._retry_state.get(protection.protection_id, (0, 0))[0]
            attempts = prev_attempts + 1
            backoff_ms = min(60_000, 5_000 * (2 ** min(attempts - 1, 4)))
            self._retry_state[protection.protection_id] = (attempts, utc_now_ms() + backoff_ms)
            logger.exception(
                "risk.stop_close_failed_retrying",
                protection_id=protection.protection_id,
                symbol=protection.symbol,
                attempts=attempts,
                retry_in_ms=backoff_ms,
                error=str(exc),
            )
            # 保持 ACTIVE 状态以确保下一轮与进程重启后持续重试，绝不永久遗弃强制止损。
            await self._risk.mark_protection(
                protection.protection_id,
                ProtectionStatus.ACTIVE,
                reason=f"{reason} 平仓失败重试中(#{attempts}): {exc}",
            )
            return
        self._retry_state.pop(protection.protection_id, None)
        await self._record_exit_event(
            protection,
            order,
            trigger_reason=reason,
            trigger_price=price,
            partial=False,
        )
        self._protections.pop(protection.protection_id, None)
        self._trailing_tightened.discard(protection.protection_id)
        self._excursion_tracker.discard(protection.protection_id)


__all__ = ["StopLossMonitor"]
