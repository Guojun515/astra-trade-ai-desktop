"""交易模块 API 请求/响应 DTO 定义（全显式强类型字段）。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ClosePositionRequest(BaseModel):
    """手动平仓请求体（仅允许减仓）。"""

    model_config = ConfigDict(extra="ignore")

    symbol: str = Field(..., min_length=1, description="合约交易对，如 BTC-USDT")
    position_side: Literal["long", "short"] = Field(..., description="持仓方向")
    volume: Decimal = Field(..., gt=0, description="平仓数量（必须大于 0）")
    strategy_id: str | None = Field(default=None, description="可选关联策略 ID")


class ClosePositionResponse(BaseModel):
    """手动平仓结果响应。"""

    model_config = ConfigDict(extra="ignore")

    local_order_id: str = ""
    status: str = ""
    strategy_ids: list[str] | None = None


class OrderCancelResponse(BaseModel):
    """撤单结果响应。"""

    model_config = ConfigDict(extra="ignore")

    local_order_id: str = ""
    status: str = ""


class AccountSnapshotDTO(BaseModel):
    """账户快照响应。"""

    model_config = ConfigDict(extra="ignore")

    exchange_id: int | None = None
    account_id: int | None = None
    currency: str | None = None
    equity: str | None = None
    available: str | None = None
    margin: str | None = None
    unrealized_pnl: str | None = None
    updated_at_ms: int | None = None


class AccountSummaryDTO(BaseModel):
    """已加载交易所账户摘要视图。"""

    model_config = ConfigDict(extra="ignore")

    exchange_id: int = 0
    account_id: int = 0
    exchange_code: str = ""
    exchange_no: str = ""
    exchange_name: str = ""
    account_code: str = ""
    account_name: str = ""
    account_type: str = ""
    demo: bool = False
    enabled: bool = True
    trading_enabled: bool = False
    has_credentials: bool = False
    trading_paused: bool = False
    pause_reason: str = ""
    active_protections: int = 0


class PositionDTO(BaseModel):
    """当前持仓视图。"""

    model_config = ConfigDict(extra="ignore")

    exchange_id: int = 0
    account_id: int = 0
    symbol: str = ""
    position_side: str = ""
    margin_mode: str = ""
    volume: str = "0"
    available: str = "0"
    notional: str = "0"
    initial_margin: str = "0"
    entry_price: str = "0"
    mark_price: str = "0"
    unrealized_pnl: str = "0"
    profit_rate: str | None = None
    margin_rate: str | None = None
    leverage: int = 1
    liquidation_price: str | None = None


class OrderDTO(BaseModel):
    """订单列表项视图。"""

    model_config = ConfigDict(extra="ignore")

    local_order_id: str = ""
    exchange_id: int = 0
    account_id: int = 0
    exchange_order_id: str | None = None
    symbol: str = ""
    side: str = ""
    position_side: str = ""
    order_type: str = ""
    status: str = ""
    price: str | None = None
    volume: str = "0"
    filled_volume: str = "0"
    avg_price: str = "0"
    fee: str = "0"
    reduce_only: bool = False
    strategy_id: str | None = None
    created_at_ms: int = 0
    updated_at_ms: int = 0


class PnlSummaryDTO(BaseModel):
    """盈亏汇总指标。"""

    model_config = ConfigDict(extra="ignore")

    realized_pnl: str = "0"
    fees: str = "0"
    fill_count: int = 0
    win_count: int = 0
    loss_count: int = 0
    win_rate: str | float | None = None


class PnlSymbolBucketDTO(BaseModel):
    """按交易对聚合的盈亏条目。"""

    model_config = ConfigDict(extra="ignore")

    symbol: str = ""
    realized_pnl: str = "0"
    fees: str = "0"
    fill_count: int = 0
    win_count: int = 0
    loss_count: int = 0
    win_rate: str | float | None = None


class PnlDailyBucketDTO(BaseModel):
    """按日期聚合的盈亏条目（含当日交易对拆解）。"""

    model_config = ConfigDict(extra="ignore")

    date: str = ""
    realized_pnl: str = "0"
    fees: str = "0"
    fill_count: int = 0
    win_count: int = 0
    loss_count: int = 0
    win_rate: str | float | None = None
    symbols: list[PnlSymbolBucketDTO] = Field(default_factory=list)


class PnlAnalysisResponse(BaseModel):
    """盈亏分析响应。"""

    model_config = ConfigDict(extra="ignore")

    days: int = 30
    summary: PnlSummaryDTO = Field(default_factory=PnlSummaryDTO)
    symbols: list[PnlSymbolBucketDTO] = Field(default_factory=list)
    daily: list[PnlDailyBucketDTO] = Field(default_factory=list)


class TradeEventDTO(BaseModel):
    """合并后的交易/策略/风控事件条目。"""

    model_config = ConfigDict(extra="ignore")

    event_id: str = ""
    local_order_id: str | None = None
    category: str = ""
    strategy_id: str | None = None
    strategy_name: str | None = None
    symbol: str | None = None
    event_type: str = ""
    status: str | None = None
    message: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at_ms: int = 0


class StrategyWriteRequest(BaseModel):
    """创建或编辑策略请求体。"""

    model_config = ConfigDict(extra="ignore")

    strategy_id: str | None = None
    name: str | None = None
    mode: str | None = None
    strategy_type: str | None = None
    symbol: str | None = Field(default=None, description="交易对，如 BTC-USDT")
    source: str | None = None
    source_execution_id: str | None = None
    source_decision_id: str | None = None
    idempotency_key: str | None = None
    auto_start: bool | None = None
    direction: str | None = Field(default=None, description="方向：long / short")
    amount: Decimal | float | str | None = None
    leverage: int | None = None
    contract_size: Decimal | float | str | None = None
    price_tick: Decimal | float | str | None = None
    min_volume: Decimal | float | str | None = None
    take_profit_mode: str | None = None
    take_profit_distance: Decimal | float | str | None = None
    entry_type: str | None = None
    entry_price: Decimal | float | str | None = None
    stop_loss_price: Decimal | float | str | None = None
    target1_price: Decimal | float | str | None = None
    target2_price: Decimal | float | str | None = None
    expire_at_ms: int | None = None
    entry_drift_ceiling: Decimal | float | str | None = None
    signal_id: str | None = None
    grid_mode: str | None = None
    lower_price: Decimal | float | str | None = None
    upper_price: Decimal | float | str | None = None
    grid_count: int | None = None
    quantity_per_grid: Decimal | float | str | None = None
    stop_atr_multiplier: Decimal | float | str | None = None
    max_position_amount: Decimal | float | str | None = None


class StrategyDTO(BaseModel):
    """策略详情与动作响应视图。"""

    model_config = ConfigDict(extra="ignore")

    strategy_id: str = ""
    name: str = ""
    source: str = ""
    source_execution_id: str | None = None
    source_decision_id: str | None = None
    agent_monitored: bool = False
    exchange_id: int = 0
    account_id: int = 0
    symbol: str = ""
    mode: str = ""
    status: str = ""
    budget: str = "0"
    notional: str | None = None
    stop_loss_enabled: bool = True
    error: str = ""
    created_at_ms: int = 0
    updated_at_ms: int = 0
    direct: dict[str, Any] | None = None
    grid: dict[str, Any] | None = None
    ai_decision: dict[str, Any] | None = None
    ai_decisions: list[dict[str, Any]] | None = None
    executions: list[dict[str, Any]] | None = None
    engine_loaded: bool | None = None
    open_order_count: int | None = None
    health: str | None = None
    generation: int | None = None
    last_fill_at: int | None = None
    occupied_notional: str | None = None
    occupied_source: str | None = None
    risk_position_limit: str | None = None
    orders: list[str] | None = None
    message: str | None = None


class DashboardResponse(BaseModel):
    """仪表盘聚合响应。"""

    model_config = ConfigDict(extra="ignore")

    account: dict[str, Any] | None = None
    pnl: dict[str, Any] | None = None
    positions: list[dict[str, Any]] | dict[str, Any] | None = None
    strategies: list[dict[str, Any]] | dict[str, Any] | None = None
    events: list[dict[str, Any]] | dict[str, Any] | None = None
    risk: dict[str, Any] | None = None
    worker: dict[str, Any] | None = None
    agent: dict[str, Any] | None = None
    backend: dict[str, Any] = Field(default_factory=dict)


class RiskConfigDTO(BaseModel):
    """账户风控配置视图。"""

    model_config = ConfigDict(extra="ignore")

    max_leverage: int = 10
    max_position_amount: str = "1000"
    max_total_position_amount: str = "5000"
    stop_loss_enabled: bool = True
    atr_timeframe: str = "1h"
    atr_period: int = 14
    atr_multiplier: str = "2.0"
    take_profit_mode: str = "AGENT"
    take_profit: str | None = None
    enable_trading: bool = False
    global_stop: bool = False
    trailing_stop_enabled: bool = True
    breakeven_trigger_atr: str = "1.0"
    breakeven_fee_buffer: str = "0.001"
    trailing_stop_atr: str = "1.0"
    take_profit_atr_multiplier: str | None = "4.0"
    symbol_overrides: dict[str, Any] | list[dict[str, Any]] | None = None
    symbol_leverages: dict[str, int] | None = None
    effective_flags: dict[str, Any] | None = None


class RiskConfigUpdateRequest(BaseModel):
    """更新账户风控配置请求体。"""

    model_config = ConfigDict(extra="ignore")

    max_position_amount: Decimal | float | str | None = None
    max_total_position_amount: Decimal | float | str | None = None
    stop_loss_enabled: bool | None = None
    atr_timeframe: str | None = None
    atr_period: int | None = None
    atr_multiplier: Decimal | float | str | None = None
    take_profit_mode: str | None = None
    take_profit: Decimal | float | str | None = None
    enable_trading: bool | None = None
    trailing_stop_enabled: bool | None = None
    breakeven_trigger_atr: Decimal | float | str | None = None
    breakeven_fee_buffer: Decimal | float | str | None = None
    trailing_stop_atr: Decimal | float | str | None = None
    take_profit_atr_multiplier: Decimal | float | str | None = None


class RiskOverrideUpdateRequest(BaseModel):
    """保存币种风控覆盖请求体。"""

    model_config = ConfigDict(extra="ignore")

    max_position_amount: Decimal | float | str | None = None
    atr_timeframe: str | None = None
    atr_period: int | None = None
    atr_multiplier: Decimal | float | str | None = None
    take_profit_mode: str | None = None
    take_profit: Decimal | float | str | None = None


class RiskOverrideResponse(BaseModel):
    """币种风控覆盖保存或删除响应。"""

    model_config = ConfigDict(extra="ignore")

    symbol: str = ""
    override: dict[str, Any] | None = None
    effective: dict[str, Any] | None = None
    deleted: bool | None = None


class RiskRecordDTO(BaseModel):
    """风控审计记录视图。"""

    model_config = ConfigDict(extra="ignore")

    record_id: str = ""
    exchange_id: int = 0
    account_id: int = 0
    record_type: str = ""
    strategy_id: str | None = None
    symbol: str = ""
    position_side: str = ""
    status: str = ""
    reason: str = ""
    atr_timeframe: str | None = None
    atr_period: int | None = None
    atr_multiplier: str | None = None
    atr_value: str | None = None
    entry_price: str | None = None
    stop_loss_price: str | None = None
    take_profit_price: str | None = None
    take_profit_mode: str | None = None
    source: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at_ms: int = 0
    updated_at_ms: int = 0


class KillSwitchRequest(BaseModel):
    """全局停止/恢复新开仓请求体。"""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    reason: str = "ui"


class TradingProfileWriteRequest(BaseModel):
    """创建或更新交易方案请求体。"""

    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    description: str | None = None
    sort_order: int | None = None
    scan_profile: str | None = None
    setup_params: dict[str, Any] | None = None
    risk_params: dict[str, Any] | None = None


class TradingProfileDTO(BaseModel):
    """交易方案详情视图。"""

    model_config = ConfigDict(extra="ignore")

    profile_id: str = ""
    name: str = ""
    description: str = ""
    is_builtin: bool = False
    sort_order: int = 0
    setup_params: dict[str, Any] = Field(default_factory=dict)
    risk_params: dict[str, Any] = Field(default_factory=dict)
    created_at_ms: int = 0
    updated_at_ms: int = 0


class TradingProfileListResponse(BaseModel):
    """交易方案列表与当前账户匹配响应。"""

    model_config = ConfigDict(extra="ignore")

    items: list[TradingProfileDTO] = Field(default_factory=list)
    matched_profile_id: str | None = None


class TradingProfileApplyResponse(BaseModel):
    """应用交易方案后的联动结果响应。"""

    model_config = ConfigDict(extra="ignore")

    profile: TradingProfileDTO = Field(default_factory=TradingProfileDTO)
    setup_config: dict[str, Any] = Field(default_factory=dict)
    risk_config: dict[str, Any] = Field(default_factory=dict)
    gates: dict[str, dict[str, Any]] = Field(default_factory=dict)
    kept_safety_fields: list[str] = Field(default_factory=list)


__all__ = [
    "AccountSnapshotDTO",
    "AccountSummaryDTO",
    "ClosePositionRequest",
    "ClosePositionResponse",
    "DashboardResponse",
    "KillSwitchRequest",
    "OrderCancelResponse",
    "OrderDTO",
    "PnlAnalysisResponse",
    "PositionDTO",
    "RiskConfigDTO",
    "RiskConfigUpdateRequest",
    "RiskOverrideResponse",
    "RiskOverrideUpdateRequest",
    "RiskRecordDTO",
    "StrategyDTO",
    "StrategyWriteRequest",
    "TradeEventDTO",
    "TradingProfileApplyResponse",
    "TradingProfileDTO",
    "TradingProfileListResponse",
    "TradingProfileWriteRequest",
]
