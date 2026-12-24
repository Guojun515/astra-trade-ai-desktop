"""策略草稿共享契约（供对话提案与策略服务复用）。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field


class StrategyDraftDTO(BaseModel):
    """统一的 DIRECT / GRID 策略提案草稿契约。"""

    symbol: str
    mode: Literal["DIRECT", "GRID"] = "DIRECT"
    direction: Literal["long", "short", "both"] = "long"
    margin_amount: Decimal = Field(gt=Decimal("0"))
    leverage: int = Field(default=3, ge=1, le=50)
    stop_loss_price: Decimal | None = None
    take_profit_price: Decimal | None = None
    grid_count: int | None = None
    grid_lower: Decimal | None = None
    grid_upper: Decimal | None = None
    source: str = "chat"
    reason: str = ""
    extra: dict[str, Any] = Field(default_factory=dict)


__all__ = ["StrategyDraftDTO"]
