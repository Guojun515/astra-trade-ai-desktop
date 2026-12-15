"""本地止损与止盈监控。"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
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
                await self._trigger(protection, price, "take_profit")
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
