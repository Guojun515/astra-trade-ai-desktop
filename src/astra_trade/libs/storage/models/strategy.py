"""策略域持久化模型。"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.storage.models.base import Base

DECIMAL_TYPE = Numeric(38, 18)


class StrategyInfo(Base):
    """策略基本信息与运行状态。"""

    __tablename__ = "strategy_info"

    strategy_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    exchange_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    account_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="MANUAL")
    source_execution_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_decision_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    mode: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True, default="draft")
    budget: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    stop_loss_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)


class StrategyDirectConfig(Base):
    """DIRECT 策略配置。"""

    __tablename__ = "strategy_direct_config"

    strategy_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("strategy_info.strategy_id"), primary_key=True
    )
    direction: Mapped[str] = mapped_column(String(8))
    amount: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    leverage: Mapped[int] = mapped_column(Integer)
    contract_size: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("1"))
    take_profit_mode: Mapped[str] = mapped_column(String(16), default="NONE")
    take_profit_distance: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    price_tick: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0.01"))
    min_volume: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("1"))
    entry_type: Mapped[str] = mapped_column(String(16), default="market")
    entry_price: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    stop_loss_price: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    target1_price: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    target2_price: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    expire_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    entry_drift_ceiling: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    signal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pending_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class StrategyGridConfig(Base):
    """GRID 策略配置。"""

    __tablename__ = "strategy_grid_config"

    strategy_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("strategy_info.strategy_id"), primary_key=True
    )
    grid_mode: Mapped[str] = mapped_column(String(16))
    lower_price: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    upper_price: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    grid_count: Mapped[int] = mapped_column(Integer)
    quantity_per_grid: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    contract_size: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("1"))
    price_tick: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0.01"))
    take_profit_mode: Mapped[str] = mapped_column(String(16), default="NONE")
    take_profit_distance: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    stop_atr_multiplier: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("2.0"))
    max_position_amount: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)


class StrategyExecution(Base):
    """策略执行记录。"""

    __tablename__ = "strategy_execution"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    execution_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    strategy_id: Mapped[str] = mapped_column(String(64), index=True)
    event_type: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(32), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, index=True)


__all__ = [
    "StrategyDirectConfig",
    "StrategyExecution",
    "StrategyGridConfig",
    "StrategyInfo",
]
