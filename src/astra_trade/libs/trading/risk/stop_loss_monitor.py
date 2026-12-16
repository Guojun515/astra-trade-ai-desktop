"""本地止损与止盈监控。"""

from __future__ import annotations

from dataclasses import replace
from decimal import ROUND_DOWN, Decimal
from typing import TYPE_CHECKING, Any

import structlog

from astra_trade.libs.domain.risk import ProtectionStatus, StopProtection
from astra_trade.libs.domain.trading import PositionSide
from astra_trade.libs.trading.risk.ports import PriceProvider

if TYPE_CHECKING:
    from astra_trade.libs.trading.risk.manager import RiskManager

logger = structlog.get_logger(__name__)


class StopLossMonitor:
    """可重启的本地止损保护兜底监控器。"""

    def __init__(
        self,
        engine: Any,
        risk: RiskManager,
        prices: PriceProvider,
    ) -> None:
        self._engine = engine
        self._risk = risk
        self._prices = prices
        self._protections: dict[str, StopProtection] = {}

    @property
    def protections(self) -> list[StopProtection]:
        return list(self._protections.values())

    async def restore(self) -> int:
        items = await self._risk.active_protections()
        self._protections = {item.protection_id: item for item in items}
        if items:
            logger.info("risk.protections_restored", count=len(items))
        return len(items)

    async def check_once(self) -> list[str]:
        """检查所有活跃保护：先同步最新保护列表，再判定止损/止盈与保本移动止损。"""
        items = await self._risk.active_protections()
        self._protections = {item.protection_id: item for item in items}
        triggered: list[str] = []
        for protection in list(self._protections.values()):
            if protection.status not in {ProtectionStatus.ACTIVE, ProtectionStatus.PENDING}:
                continue
            price = await self._prices.price(protection.symbol)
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
        """浮盈达标后自动将止损收紧至保本位并随盈利方向移动追踪。"""
        config = await self._risk.config_for(protection.symbol)
        if not config.trailing_stop_enabled:
            return
        candidate = protection.trailing_stop_candidate(
            price,
            breakeven_trigger_atr=config.breakeven_trigger_atr,
            breakeven_fee_buffer=config.breakeven_fee_buffer,
            trailing_stop_atr=config.trailing_stop_atr,
        )
        if candidate is None:
            return
        await self._risk.tighten_stop(protection.protection_id, candidate)
        self._protections[protection.protection_id] = replace(
            protection, stop_loss_price=candidate
        )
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
        fee_buf = max(config.breakeven_fee_buffer, Decimal("0.0015"))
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
            await self._engine.close_position(
                symbol=protection.symbol,
                position_side=PositionSide(protection.position_side),
                volume=close_vol,
                strategy_id=protection.strategy_id,
                idempotency_key=f"tp1_{protection.protection_id}",
                reason="take_profit_t1",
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
            return

        await self._risk.mark_protection(
            protection.protection_id,
            ProtectionStatus.TRIGGERED,
            reason=f"{reason}@{price}",
        )
        try:
            await self._engine.close_position(
                symbol=protection.symbol,
                position_side=PositionSide(protection.position_side),
                volume=position.available or position.volume,
                strategy_id=protection.strategy_id,
                idempotency_key=f"stop_{protection.protection_id}_{reason}",
                reason=reason,
            )
        except Exception as exc:
            logger.exception(
                "risk.stop_close_failed",
                protection_id=protection.protection_id,
                error=str(exc),
            )
            await self._risk.mark_protection(
                protection.protection_id,
                ProtectionStatus.UNKNOWN,
                reason=f"{reason} 平仓失败: {exc}",
            )
            return
        self._protections.pop(protection.protection_id, None)


__all__ = ["StopLossMonitor"]
