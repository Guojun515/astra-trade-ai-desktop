"""独立舆情库（``astra_intel.db``）ORM 模型定义。"""

from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.storage.intel.db import IntelBase


class IntelSentimentItem(IntelBase):
    """单条舆情新闻/快讯条目。

    完整正文 ``raw_content`` 默认仅保留 3 天后置空，轻量 ``ai_summary``
    与结构化打分默认保留 30 天。
    """

    __tablename__ = "sentiment_item"
    __table_args__ = (
        Index("ix_sentiment_item_pub", "published_at_ms"),
        Index("ix_sentiment_item_fetched", "fetched_at_ms"),
        Index("ix_sentiment_item_source_pub", "source_id", "published_at_ms"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    item_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    source_id: Mapped[str] = mapped_column(String(64))
    external_id: Mapped[str] = mapped_column(String(256), default="")
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    lang: Mapped[str] = mapped_column(String(16), default="zh")
    title: Mapped[str] = mapped_column(Text)
    raw_content: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    ai_summary: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(Text, default="")
    symbols_json: Mapped[str] = mapped_column(Text, default="[]")
    event_type: Mapped[str] = mapped_column(String(32), default="general")
    sentiment_score: Mapped[str] = mapped_column(String(16), default="0")
    importance: Mapped[int] = mapped_column(Integer, default=1)
    scored_by: Mapped[str] = mapped_column(String(64), default="rule")
    published_at_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    fetched_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)


class IntelSentimentMetric(IntelBase):
    """第三方情绪时间序列指标（如 Alternative.me / CMC 恐惧贪婪指数）。"""

    __tablename__ = "sentiment_metric"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "symbol",
            "metric",
            "period",
            "ts_ms",
            name="uq_sentiment_metric_key",
        ),
        Index("ix_sentiment_metric_lookup", "symbol", "metric", "ts_ms"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(32), default="MARKET")
    metric: Mapped[str] = mapped_column(String(64))
    period: Mapped[str] = mapped_column(String(16), default="1d")
    value_text: Mapped[str] = mapped_column(String(64), default="0")
    ts_ms: Mapped[int] = mapped_column(BigInteger)


class IntelSentimentSnapshot(IntelBase):
    """按币种聚合的舆情态势快照（含综合分、态势简报与新鲜度）。"""

    __tablename__ = "sentiment_snapshot"
    __table_args__ = (
        UniqueConstraint("symbol", "window_end_ms", name="uq_sentiment_snapshot_key"),
        Index("ix_sentiment_snapshot_symbol_ts", "symbol", "window_end_ms"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(64))
    window_end_ms: Mapped[int] = mapped_column(BigInteger)
    composite_score: Mapped[str] = mapped_column(String(16), default="0")
    label: Mapped[str] = mapped_column(String(32), default="中性")
    narrative: Mapped[str] = mapped_column(Text, default="")
    data_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    components_json: Mapped[str] = mapped_column(Text, default="{}")
    top_event_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    freshness_json: Mapped[str] = mapped_column(Text, default="{}")


class IntelFetchLog(IntelBase):
    """数据源拉取日志与搜索预算消耗流水。"""

    __tablename__ = "sentiment_fetch_log"
    __table_args__ = (Index("ix_sentiment_fetch_log_src_ts", "source_id", "started_at_ms"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(64))
    started_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    status: Mapped[str] = mapped_column(String(32), default="ok")
    items_count: Mapped[int] = mapped_column(Integer, default=0)
    cost_units: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")


class IntelTriggerLog(IntelBase):
    """舆情异动唤醒 Agent 的触发审计日志。"""

    __tablename__ = "sentiment_trigger_log"
    __table_args__ = (Index("ix_sentiment_trigger_log_ts", "created_at_ms"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    reason: Mapped[str] = mapped_column(String(64))
    symbols_json: Mapped[str] = mapped_column(Text, default="[]")
    event_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    accepted: Mapped[bool] = mapped_column(Boolean, default=False)
    merged: Mapped[bool] = mapped_column(Boolean, default=False)
    reject_reason: Mapped[str] = mapped_column(Text, default="")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)


__all__ = [
    "IntelFetchLog",
    "IntelSentimentItem",
    "IntelSentimentMetric",
    "IntelSentimentSnapshot",
    "IntelTriggerLog",
]
