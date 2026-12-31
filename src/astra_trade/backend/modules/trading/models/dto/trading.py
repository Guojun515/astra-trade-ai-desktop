"""交易模块 API 请求/响应 DTO 定义。"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ClosePositionRequest(BaseModel):
    """手动平仓请求体（仅允许减仓）。"""

    symbol: str = Field(..., min_length=1, description="合约交易对，如 BTC-USDT")
    position_side: Literal["long", "short"] = Field(..., description="持仓方向")
    volume: Decimal = Field(..., gt=0, description="平仓数量（必须大于 0）")
    strategy_id: str | None = Field(default=None, description="可选关联策略 ID")


class StrategyWriteRequest(BaseModel):
    """创建或编辑策略请求体（允许携带直接/网格策略扩展字段）。"""

    model_config = ConfigDict(extra="allow")

    symbol: str | None = Field(default=None, description="交易对，如 BTC-USDT")
    strategy_type: str | None = Field(default=None, description="策略类型：direct / grid")
    direction: str | None = Field(default=None, description="方向：long / short")


__all__ = ["ClosePositionRequest", "StrategyWriteRequest"]
