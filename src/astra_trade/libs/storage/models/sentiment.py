"""主库中的舆情数据源配置表（由 Supervisor 写入，API Key 使用 Fernet 加密）。"""

from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.storage.models.base import Base


class SentimentSource(Base):
    """舆情数据源配置。"""

    __tablename__ = "sentiment_source"

    source_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(32))  # metric / news / search
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    interval_seconds: Mapped[int] = mapped_column(Integer, default=120)
    api_key_enc: Mapped[str] = mapped_column(Text, default="")
    api_key_hint: Mapped[str] = mapped_column(String(32), default="")
    options_json: Mapped[str] = mapped_column(Text, default="{}")
    monthly_budget: Mapped[int] = mapped_column(Integer, default=0)
    daily_budget: Mapped[int] = mapped_column(Integer, default=0)
    retention_raw_days: Mapped[int] = mapped_column(Integer, default=3)
    retention_summary_days: Mapped[int] = mapped_column(Integer, default=30)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)


__all__ = ["SentimentSource"]
