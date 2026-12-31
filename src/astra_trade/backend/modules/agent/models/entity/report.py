"""定时报告任务与执行历史 ORM 模型（硬约束：仅 L0/L1 只读与提案生成）。"""

from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.backend.infra.db import Base
from astra_trade.common.utils.time import utc_now_ms


class ReportTaskRow(Base):
    """用户可配置的 Cron 定时报告任务（仅 L0/L1 只读/导出权限）。"""

    __tablename__ = "report_task"

    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    template_type: Mapped[str] = mapped_column(String(32), default="daily_review")
    cron_expr: Mapped[str] = mapped_column(String(64), default="0 9 * * *")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Shanghai")
    model_id: Mapped[str] = mapped_column(String(64), default="")
    scope_json: Mapped[str] = mapped_column(Text, default="{}")
    prompt_override: Mapped[str] = mapped_column(Text, default="")
    channels_json: Mapped[str] = mapped_column(Text, default='["web"]')
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_run_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    next_run_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)


class ReportRunRow(Base):
    """报告执行历史、真实指标事实快照与结构化提案记录。"""

    __tablename__ = "report_run"
    __table_args__ = (Index("ix_report_run_task_created", "task_id", "created_at_ms"),)

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    trigger_source: Mapped[str] = mapped_column(String(16), default="manual")
    status: Mapped[str] = mapped_column(String(16), default="running")
    fact_snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    summary_md: Mapped[str] = mapped_column(Text, default="")
    report_path: Mapped[str] = mapped_column(String(512), default="")
    proposals_json: Mapped[str] = mapped_column(Text, default="[]")
    proposal_status: Mapped[str] = mapped_column(String(24), default="none")
    model: Mapped[str] = mapped_column(String(128), default="")
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, index=True)
    finished_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


__all__ = ["ReportRunRow", "ReportTaskRow"]
