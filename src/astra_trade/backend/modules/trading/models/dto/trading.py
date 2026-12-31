"""交易模块 API 请求/响应 DTO 定义。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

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


class TradingRecordDTO(BaseModel):
    """通用交易域对象视图（兼容直接/网格策略及动态风控字段）。"""

    model_config = ConfigDict(extra="allow")


class DashboardResponse(BaseModel):
    """仪表盘聚合响应。"""

    model_config = ConfigDict(extra="allow")

    account: Any = None
    pnl: Any = None
    positions: Any = None
    strategies: Any = None
    events: Any = None
    risk: Any = None
    worker: Any = None
    agent: Any = None
    backend: dict[str, Any] = Field(default_factory=dict)


class RiskConfigUpdateRequest(BaseModel):
    """更新账户风控配置请求体。"""

    model_config = ConfigDict(extra="allow")


class RiskOverrideUpdateRequest(BaseModel):
    """保存币种风控覆盖请求体。"""

    model_config = ConfigDict(extra="allow")


class KillSwitchRequest(BaseModel):
    """全局停止/恢复新开仓请求体。"""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    reason: str = "ui"


class TradingProfileWriteRequest(BaseModel):
    """创建或更新交易方案请求体。"""

    model_config = ConfigDict(extra="allow")

    name: str | None = None
    description: str | None = None
    setup_params: dict[str, Any] | None = None
    risk_params: dict[str, Any] | None = None


class TradingProfileListResponse(BaseModel):
    """交易方案列表与当前账户匹配响应。"""

    items: list[dict[str, Any]] = Field(default_factory=list)
    matched_profile_id: str | None = None


class TradingProfileApplyResponse(BaseModel):
    """应用交易方案后的联动结果响应。"""

    profile: dict[str, Any] = Field(default_factory=dict)
    setup_config: dict[str, Any] = Field(default_factory=dict)
    risk_config: dict[str, Any] = Field(default_factory=dict)
    kept_safety_fields: list[str] = Field(default_factory=list)


__all__ = [
    "ClosePositionRequest",
    "DashboardResponse",
    "KillSwitchRequest",
    "RiskConfigUpdateRequest",
    "RiskOverrideUpdateRequest",
    "StrategyWriteRequest",
    "TradingProfileApplyResponse",
    "TradingProfileListResponse",
    "TradingProfileWriteRequest",
    "TradingRecordDTO",
]
