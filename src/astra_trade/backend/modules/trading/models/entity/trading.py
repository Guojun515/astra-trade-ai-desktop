"""交易域持久化模型。

订单、成交、持仓、账户快照与交易事件均按“交易所 + 账户”整数外键建模，
所有时间字段使用 UTC Unix 毫秒。

Note:
    ``exchange_id`` / ``account_id`` 是逻辑外键，故意不加数据库级 FK 约束：
    删除交易所对接时不应连带清空历史成交与事件。
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.backend.infra.db import Base
from astra_trade.common.utils.time import utc_now_ms

# 金额/价格统一精度，避免不同表之间出现精度差异。
DECIMAL_TYPE = Numeric(38, 18)


class TradeOrder(Base):
    """本地订单。

    本地订单 ID 与交易所订单 ID 分离；``idempotency_key`` 唯一，
    保证相同请求重复提交时不会产生第二笔订单。
    """

    __tablename__ = "trade_order"

    local_order_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    exchange_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    account_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    exchange_order_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    client_order_id: Mapped[str] = mapped_column(String(64), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    request_id: Mapped[str] = mapped_column(String(64))

    symbol: Mapped[str] = mapped_column(String(64), index=True)
    side: Mapped[str] = mapped_column(String(16))
    position_side: Mapped[str] = mapped_column(String(16))
    order_type: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32), index=True)
    margin_mode: Mapped[str] = mapped_column(String(16))
    time_in_force: Mapped[str] = mapped_column(String(16))
    strategy_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)

    price: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    volume: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    filled_volume: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    avg_price: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    reduce_only: Mapped[bool] = mapped_column(Boolean, default=False)

    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)
    submitted_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "exchange_id",
            "exchange_order_id",
            name="uq_trade_order_exchange_order",
        ),
    )


class TradeFill(Base):
    """成交记录。``exchange_trade_id`` 在交易所内唯一，用于幂等去重。"""

    __tablename__ = "trade_fill"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    account_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    exchange_trade_id: Mapped[str] = mapped_column(String(64), index=True)
    exchange_order_id: Mapped[str] = mapped_column(String(64), index=True)
    local_order_id: Mapped[str] = mapped_column(String(64), index=True)
    strategy_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)

    symbol: Mapped[str] = mapped_column(String(64), index=True)
    side: Mapped[str] = mapped_column(String(16))
    position_side: Mapped[str] = mapped_column(String(16))
    price: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    volume: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    fee: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    fee_currency: Mapped[str] = mapped_column(String(16), default="")
    realized_pnl: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)

    __table_args__ = (
        UniqueConstraint(
            "exchange_id",
            "exchange_trade_id",
            name="uq_trade_fill_exchange_trade",
        ),
    )


class TradePosition(Base):
    """当前持仓快照。同一账户、交易对、方向、保证金模式只有一条记录。"""

    __tablename__ = "trade_position"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    account_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    position_side: Mapped[str] = mapped_column(String(16))
    margin_mode: Mapped[str] = mapped_column(String(16))
    direction: Mapped[str] = mapped_column(String(16), default="")

    volume: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    available: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    entry_price: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    mark_price: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    unrealized_pnl: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    leverage: Mapped[int] = mapped_column(Integer, default=0)
    liquidation_price: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    notional: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    initial_margin: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0"))
    profit_rate: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    margin_rate: Mapped[Decimal | None] = mapped_column(DECIMAL_TYPE, nullable=True)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)

    __table_args__ = (
        UniqueConstraint(
            "exchange_id",
            "account_id",
            "symbol",
            "position_side",
            "margin_mode",
            name="uq_trade_position_key",
        ),
    )


class TradeAccountSnapshot(Base):
    """账户余额快照，按时间追加，便于审计与恢复。"""

    __tablename__ = "trade_account_snapshot"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    account_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    currency: Mapped[str] = mapped_column(String(16))
    equity: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    available: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    margin: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    unrealized_pnl: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, index=True)


class TradeEvent(Base):
    """交易事件日志。所有关键状态变化都必须追加事件。"""

    __tablename__ = "trade_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    exchange_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    account_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    local_order_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    event_type: Mapped[str] = mapped_column(String(32), index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, index=True)


__all__ = [
    "TradeAccountSnapshot",
    "TradeEvent",
    "TradeFill",
    "TradeOrder",
    "TradePosition",
]
