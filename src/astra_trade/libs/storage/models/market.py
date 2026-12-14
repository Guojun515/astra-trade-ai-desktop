"""行情域持久化模型。

参考 Java 版 ``market_kline`` 表：交易所行情 K 线本地持久化，
历史查询优先读本地库、缺口再回源交易所补齐；所有时间字段使用 UTC Unix 毫秒。
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, Index, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.libs.storage.models.base import Base

# 金额/价格统一精度，与交易域保持一致。
DECIMAL_TYPE = Numeric(38, 18)


class MarketKline(Base):
    """一根 K 线（按 交易所+合约+周期+开盘时间 唯一）。

    未收盘 K 线随推送反复更新（close/high/low/volume 滚动覆盖），
    ``closed`` 置位后视为终值，指标计算只允许使用 closed=True 的数据。
    """

    __tablename__ = "market_kline"
    __table_args__ = (
        UniqueConstraint(
            "exchange",
            "symbol",
            "timeframe",
            "open_time_ms",
            name="uq_market_kline_exchange_symbol_timeframe_open_time",
        ),
        Index("ix_market_kline_symbol_time", "exchange", "symbol", "timeframe", "open_time_ms"),
    )

    # SQLite 只有 ``INTEGER PRIMARY KEY`` 才是 rowid 别名（会自增）；
    # 直接声明 BigInteger 会生成 ``BIGINT PRIMARY KEY``，插入时 id 必填而报
    # NOT NULL 约束错误，因此这里在 SQLite 上降为 Integer。
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    exchange: Mapped[str] = mapped_column(String(32), default="htx")
    symbol: Mapped[str] = mapped_column(String(64))
    timeframe: Mapped[str] = mapped_column(String(16))  # HTX 官方周期：15min/60min/...
    open_time_ms: Mapped[int] = mapped_column(BigInteger)

    open: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    high: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    low: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    close: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)
    volume: Mapped[Decimal] = mapped_column(DECIMAL_TYPE)  # 币数量
    closed: Mapped[bool] = mapped_column(Boolean, default=False)

    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    source: Mapped[str] = mapped_column(String(16), default="ws")  # ws / rest


class MarketDerivativeMetric(Base):
    """HTX 衍生品情绪指标采样（资金费率 / 持仓量 / 精英多空比）。"""

    __tablename__ = "market_derivative_metric"
    __table_args__ = (
        UniqueConstraint(
            "exchange_id",
            "symbol",
            "metric",
            "period",
            "ts_ms",
            name="uq_market_derivative_metric_key",
        ),
        Index("ix_market_derivative_metric_lookup", "exchange_id", "symbol", "metric", "ts_ms"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    exchange_id: Mapped[int] = mapped_column(Integer, default=0)
    symbol: Mapped[str] = mapped_column(String(64))
    metric: Mapped[str] = mapped_column(String(32))
    period: Mapped[str] = mapped_column(String(16), default="5m")
    value_text: Mapped[str] = mapped_column(String(64), default="0")
    ts_ms: Mapped[int] = mapped_column(BigInteger)


__all__ = ["MarketDerivativeMetric", "MarketKline"]
