"""波段机会发现、结果追踪、扫盘配置与因子评估持久化模型。"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.backend.infra.db import Base
from astra_trade.common.utils.time import utc_now_ms

DECIMAL_TYPE = Numeric(38, 18)
RATIO_TYPE = Numeric(18, 6)


class MarketSignal(Base):
    """全生命周期波段/多周期候选信号记录（含被闸门拦截与被 LLM 否决的样本）。"""

    __tablename__ = "market_signal"
    __table_args__ = (
        Index("ix_market_signal_symbol_created", "symbol", "created_at_ms"),
        Index("ix_market_signal_status_valid", "status", "valid_until_ms"),
    )

    signal_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String(160), index=True)
    exchange_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    account_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    setup_type: Mapped[str] = mapped_column(String(32), index=True)
    direction: Mapped[str] = mapped_column(String(16))
    regime: Mapped[str] = mapped_column(String(24))
    score: Mapped[int] = mapped_column(Integer, default=0)

    entry_low: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    entry_high: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    suggested_entry: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    stop_price: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    target1: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    target2: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    rr_t1: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)

    status: Mapped[str] = mapped_column(String(24), index=True, default="candidate")
    reject_code: Mapped[str] = mapped_column(String(32), default="")
    reasons_json: Mapped[str] = mapped_column(Text, default="[]")
    score_json: Mapped[str] = mapped_column(Text, default="{}")
    gate_json: Mapped[str] = mapped_column(Text, default="[]")
    features_json: Mapped[str] = mapped_column(Text, default="{}")
    feature_set_json: Mapped[str] = mapped_column(Text, default="{}")

    execution_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    decision_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    strategy_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    llm_confidence: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    size_factor: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)

    anchor_open_time_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, index=True)
    valid_until_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)


class SignalOutcome(Base):
    """信号事后走势与反事实评估（所有状态信号均回填，用于评估闸门与 LLM 否决价值）。"""

    __tablename__ = "signal_outcome"
    __table_args__ = (
        UniqueConstraint("signal_id", "horizon", name="uq_signal_outcome_signal_horizon"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    signal_id: Mapped[str] = mapped_column(String(64), index=True)
    horizon: Mapped[str] = mapped_column(String(16))  # "1h" / "4h" / "24h" / "72h"
    entry_touched: Mapped[bool] = mapped_column(Boolean, default=False)
    mfe_r: Mapped[Decimal] = mapped_column(RATIO_TYPE, default=Decimal("0"))
    mae_r: Mapped[Decimal] = mapped_column(RATIO_TYPE, default=Decimal("0"))
    hit_t1_first: Mapped[bool] = mapped_column(Boolean, default=False)
    hit_stop_first: Mapped[bool] = mapped_column(Boolean, default=False)
    simulated_r: Mapped[Decimal] = mapped_column(RATIO_TYPE, default=Decimal("0"))
    realized_r: Mapped[Decimal | None] = mapped_column(RATIO_TYPE, nullable=True)
    computed_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)


class SetupConfigRow(Base):
    """账户级扫盘时机、交易风格预设与形态闸门配置。"""

    __tablename__ = "setup_config"
    __table_args__ = (
        UniqueConstraint("exchange_id", "account_id", name="uq_setup_config_account"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    account_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    mode: Mapped[str] = mapped_column(String(16), default="off")  # off / live
    scan_profile: Mapped[str] = mapped_column(String(16), default="swing")
    trend_timeframe: Mapped[str] = mapped_column(String(16), default="1d")
    structure_timeframe: Mapped[str] = mapped_column(String(16), default="4h")
    trigger_timeframe: Mapped[str] = mapped_column(String(16), default="1h")
    bar_close_delay_seconds: Mapped[int] = mapped_column(Integer, default=2)
    enabled_setups_json: Mapped[str] = mapped_column(
        Text, default='["trend_pullback","range_reversion"]'
    )
    symbols_json: Mapped[str] = mapped_column(Text, default="[]")
    min_score: Mapped[int] = mapped_column(Integer, default=60)
    min_rr: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("2.0"))
    fee_rate: Mapped[Decimal] = mapped_column(Numeric(10, 6), default=Decimal("0.0004"))
    signal_valid_bars: Mapped[int] = mapped_column(Integer, default=3)
    max_same_direction: Mapped[int] = mapped_column(Integer, default=2)
    gate_overrides_json: Mapped[str] = mapped_column(Text, default="{}")
    symbol_overrides_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)


class FactorReport(Base):
    """离线因子 IC / RankIC / 条件分组评估报告记录。"""

    __tablename__ = "factor_report"
    __table_args__ = (
        Index("ix_factor_report_lookup", "provider_namespace", "feature_key", "symbol", "horizon"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    provider_namespace: Mapped[str] = mapped_column(String(32))
    provider_version: Mapped[str] = mapped_column(String(32), default="1.0.0")
    feature_key: Mapped[str] = mapped_column(String(128))
    symbol: Mapped[str] = mapped_column(String(64))
    horizon: Mapped[str] = mapped_column(String(16))
    conditional_setup: Mapped[str] = mapped_column(String(32), default="ALL")
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    ic_mean: Mapped[Decimal] = mapped_column(RATIO_TYPE, default=Decimal("0"))
    rank_ic_mean: Mapped[Decimal] = mapped_column(RATIO_TYPE, default=Decimal("0"))
    ic_ir: Mapped[Decimal] = mapped_column(RATIO_TYPE, default=Decimal("0"))
    top_bottom_spread_r: Mapped[Decimal] = mapped_column(RATIO_TYPE, default=Decimal("0"))
    evaluated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, index=True)


class GateConfigRow(Base):
    """账户级入场闸门独立配置表（每账户 × 每条闸门一行）。

    仅保存用户启停开关、排序与私有参数 JSON；规则逻辑、说明与参数边界由代码
    ``GATE_RULE_SPECS`` 维护，公共全局参数（``fee_rate`` / ``risk_per_trade_pct``）
    只读引用顶层配置，严禁写入本表。
    """

    __tablename__ = "gate_config"
    __table_args__ = (
        UniqueConstraint(
            "exchange_id", "account_id", "gate_code", name="uq_gate_config_account_code"
        ),
        Index("ix_gate_config_account_order", "exchange_id", "account_id", "priority_order"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange_id: Mapped[int] = mapped_column(Integer, default=0)
    account_id: Mapped[int] = mapped_column(Integer, default=0)
    gate_code: Mapped[str] = mapped_column(String(32))
    priority_order: Mapped[int] = mapped_column(Integer, default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    params_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)


__all__ = ["FactorReport", "GateConfigRow", "MarketSignal", "SetupConfigRow", "SignalOutcome"]
