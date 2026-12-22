"""系统参数变更留痕模型。"""

from __future__ import annotations

from sqlalchemy import BigInteger, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.backend.infra.db import Base
from astra_trade.common.utils.time import utc_now_ms


class ConfigChangeLog(Base):
    """记录可修改系统参数的变更历史，用于审计与回滚。"""

    __tablename__ = "config_change_log"
    __table_args__ = (Index("ix_config_change_log_key_changed", "config_key", "changed_at_ms"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    config_key: Mapped[str] = mapped_column(String(256), index=True)
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    risk_level: Mapped[str] = mapped_column(String(16), default="L2")
    status: Mapped[str] = mapped_column(String(16), default="applied")
    changed_by: Mapped[str] = mapped_column(String(64), default="system")
    reason: Mapped[str] = mapped_column(Text, default="")
    request_id: Mapped[str] = mapped_column(String(64), default="")
    changed_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    rolled_back_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    rolled_back_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


__all__ = ["ConfigChangeLog"]
