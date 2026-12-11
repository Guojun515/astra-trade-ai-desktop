"""交易所对接与账户持久化模型。

``ExchangeInfo`` 一行代表一个交易所对接（一个 UID 及其 API 凭证、限频参数），
``ExchangeAccount`` 一行代表该对接下的一个资金账户（现货 / 合约 / 杠杆等）。
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.common.time import utc_now_ms
from astra_trade.storage.models.base import Base

# 账户类型：本期仅实现 futures，其余为后续扩展预留。
ACCOUNT_TYPES: tuple[str, ...] = ("spot", "futures", "margin", "option")
IMPLEMENTED_ACCOUNT_TYPES: frozenset[str] = frozenset({"futures"})


class ExchangeInfo(Base):
    """交易所对接配置（UID 级）。

    同一 UID 共享一套 API 凭证与一份限频配额；``is_default`` 由仓储保证全局唯一。
    连接地址留空时回退系统设置。``demo`` 标记模拟交易所，其下账户使用本地虚拟资金。
    """

    __tablename__ = "exchange_info"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange_code: Mapped[str] = mapped_column(String(32), index=True)
    exchange_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    exchange_name: Mapped[str] = mapped_column(String(128), default="")

    rest_host: Mapped[str] = mapped_column(String(512), default="")
    ws_public_url: Mapped[str] = mapped_column(String(512), default="")
    ws_private_url: Mapped[str] = mapped_column(String(512), default="")

    api_key_ciphertext: Mapped[str] = mapped_column(Text, default="")
    api_secret_ciphertext: Mapped[str] = mapped_column(Text, default="")
    api_key_hint: Mapped[str] = mapped_column(String(32), default="")

    request_timeout_seconds: Mapped[float] = mapped_column(Float, default=10.0)
    rate_limit_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    read_rate_limit: Mapped[int] = mapped_column(Integer, default=72)
    trade_rate_limit: Mapped[int] = mapped_column(Integer, default=72)
    public_rate_limit: Mapped[int] = mapped_column(Integer, default=240)
    rate_limit_period_seconds: Mapped[float] = mapped_column(Float, default=3.0)
    max_retries: Mapped[int] = mapped_column(Integer, default=2)
    retry_backoff_seconds: Mapped[float] = mapped_column(Float, default=0.5)

    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    # 模拟交易所：账户余额取自本地虚拟资金，不向交易所读取。
    demo: Mapped[bool] = mapped_column(Boolean, default=False)
    extra_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)


class ExchangeAccount(Base):
    """交易所下的一个资金账户。

    保证金模式、持仓模式与交易开关是账户级语义；是否模拟继承所属交易所，
    ``demo_balance`` 记录模拟账户的虚拟资金余额（实盘账户恒为 0）。
    ``is_default`` 由仓储保证同一 ``exchange_id`` 下唯一。
    """

    __tablename__ = "exchange_account"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("exchange_info.id", ondelete="CASCADE"),
        index=True,
    )
    account_code: Mapped[str] = mapped_column(String(64), index=True)
    account_name: Mapped[str] = mapped_column(String(128), default="")
    account_type: Mapped[str] = mapped_column(String(16), default="futures")

    margin_mode: Mapped[str] = mapped_column(String(16), default="cross")
    position_mode: Mapped[str] = mapped_column(String(16), default="single_side")
    demo_balance: Mapped[Decimal] = mapped_column(
        Numeric(precision=38, scale=18), default=Decimal("0")
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    trading_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    extra_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)

    __table_args__ = (
        UniqueConstraint("exchange_id", "account_code", name="uq_exchange_account_code"),
        UniqueConstraint("exchange_id", "account_type", name="uq_exchange_account_type"),
    )


class AccountLeverage(Base):
    """账户在某合约上的杠杆设置（交易所杠杆的唯一事实来源）。

    HTX 的杠杆是账户 × 合约级别的持久状态，与策略无关：``lever_rate`` 是期望值，
    ``synced_lever_rate`` 是最近一次下发成功后交易所的实际值。保证金模式与持仓
    方向随账户配置，每个账户每个合约只保留一行。
    """

    __tablename__ = "account_leverage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    exchange_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    account_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("exchange_account.id", ondelete="CASCADE"),
        index=True,
    )
    symbol: Mapped[str] = mapped_column(String(64), index=True)
    margin_mode: Mapped[str] = mapped_column(String(16), default="cross")
    position_side: Mapped[str] = mapped_column(String(16), default="both")
    lever_rate: Mapped[int] = mapped_column(Integer, default=3)
    synced_lever_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sync_status: Mapped[str] = mapped_column(String(16), default="pending")
    sync_message: Mapped[str] = mapped_column(Text, default="")
    synced_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)

    __table_args__ = (UniqueConstraint("account_id", "symbol", name="uq_account_leverage_symbol"),)


__all__ = [
    "ACCOUNT_TYPES",
    "IMPLEMENTED_ACCOUNT_TYPES",
    "AccountLeverage",
    "ExchangeAccount",
    "ExchangeInfo",
]
