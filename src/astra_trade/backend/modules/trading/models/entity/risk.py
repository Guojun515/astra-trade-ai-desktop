"""风控域持久化模型。"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.backend.infra.db import Base
from astra_trade.common.utils.time import utc_now_ms

DECIMAL_TYPE = Numeric(38, 18)


class RiskConfigRow(Base):
    """账户级风控配置：每个交易所账户保存一份。"""

    __tablename__ = "risk_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    account_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    max_leverage: Mapped[int] = mapped_column(Integer, default=10)
    max_position_amount: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    max_total_position_amount: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    stop_loss_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    atr_timeframe: Mapped[str] = mapped_column(String(8), default="1h")
    atr_period: Mapped[int] = mapped_column(Integer, default=14)
    atr_multiplier: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("2.0"))
    take_profit_mode: Mapped[str] = mapped_column(String(16), default="AGENT")
    take_profit: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    enable_trading: Mapped[bool] = mapped_column(Boolean, default=False)
    global_stop: Mapped[bool] = mapped_column(Boolean, default=False)
    # AI 平仓后反向研判：开关、最低置信度与同交易对冷却秒数。
    reverse_probe_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    reverse_min_confidence: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0.6"))
    reverse_cooldown_seconds: Mapped[int] = mapped_column(Integer, default=900)
    # 本地保本与移动追踪止损：开关、保本触发 ATR 倍数、保本手续费缓冲、追踪回撤 ATR 倍数。
    trailing_stop_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    breakeven_trigger_atr: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("1.0"))
    breakeven_fee_buffer: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0.001"))
    trailing_stop_atr: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("1.0"))
    take_profit_atr_multiplier: Mapped[Decimal | None] = mapped_column(
        DECIMAL_TYPE, nullable=True, default=Decimal("4.0")
    )
    updated_by: Mapped[str] = mapped_column(String(64), default="system")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)

    __table_args__ = (UniqueConstraint("exchange_id", "account_id", name="uq_risk_config_account"),)


class RiskSymbolOverride(Base):
    """按币种覆盖账户级风控参数。

    只保存需要覆盖的字段，``None`` 表示继承 ``risk_config`` 的账户默认值；
    杠杆不在此表（杠杆是账户 × 合约级的 ``account_leverage``）。
    """

    __tablename__ = "risk_symbol_override"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    account_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    max_position_amount: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    atr_timeframe: Mapped[str | None] = mapped_column(String(8), nullable=True)
    atr_period: Mapped[int | None] = mapped_column(Integer, nullable=True)
    atr_multiplier: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    take_profit_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    take_profit: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)

    __table_args__ = (UniqueConstraint("account_id", "symbol", name="uq_risk_override_symbol"),)


class RiskRecord(Base):
    """风控检查、止损保护与停止事件记录。"""

    __tablename__ = "risk_record"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    record_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    exchange_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    account_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    record_type: Mapped[str] = mapped_column(String(32), index=True)
    strategy_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    symbol: Mapped[str] = mapped_column(String(64), index=True, default="")
    position_side: Mapped[str] = mapped_column(String(16), default="")
    status: Mapped[str] = mapped_column(String(32), index=True, default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    atr_timeframe: Mapped[str] = mapped_column(String(8), default="")
    atr_period: Mapped[int] = mapped_column(Integer, default=0)
    atr_multiplier: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    atr_value: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    entry_price: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    stop_loss_price: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    take_profit_price: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    take_profit_mode: Mapped[str] = mapped_column(String(16), default="NONE")
    source: Mapped[str] = mapped_column(String(16), default="local")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, index=True)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)


class TradingProfileRow(Base):
    """统一交易方案模板：联动信号配置与风控风格参数，绝不包含账户安全底线字段。"""

    __tablename__ = "trading_profile"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    description: Mapped[str] = mapped_column(String(256), default="")
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=100)
    setup_params_json: Mapped[str] = mapped_column(Text, default="{}")
    risk_params_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)


__all__ = ["RiskConfigRow", "RiskRecord", "RiskSymbolOverride", "TradingProfileRow"]
