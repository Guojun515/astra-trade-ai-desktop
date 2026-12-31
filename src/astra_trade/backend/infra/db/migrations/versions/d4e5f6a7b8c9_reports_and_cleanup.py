"""新增 ``report_task`` / ``report_run`` 表，规整 ``setup_config.mode`` 并清理失效旧提示词。

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-31 13:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4e5f6a7b8c9"
down_revision: str | Sequence[str] | None = "c3d4e5f6a7b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OBSOLETE_PROMPT_KEYS: tuple[str, ...] = (
    "capability.sentiment",
    "decision.output",
    "decision.role",
    "decision.safety",
    "decision.strategy",
    "scenario.position_monitor",
    "scenario.reverse_probe",
    "scenario.sentiment_event",
    "scenario.setup_review",
)


def upgrade() -> None:
    """创建定时报告表、将存量 shadow 模式降为 off、清理孤立旧提示词覆盖行。"""
    op.create_table(
        "report_task",
        sa.Column("task_id", sa.String(length=64), primary_key=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column(
            "template_type", sa.String(length=32), nullable=False, server_default="daily_review"
        ),
        sa.Column("cron_expr", sa.String(length=64), nullable=False, server_default="0 9 * * *"),
        sa.Column(
            "timezone", sa.String(length=64), nullable=False, server_default="Asia/Shanghai"
        ),
        sa.Column("scope_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("prompt_override", sa.Text(), nullable=False, server_default=""),
        sa.Column("channels_json", sa.Text(), nullable=False, server_default='["web"]'),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("last_run_at_ms", sa.BigInteger(), nullable=True),
        sa.Column("next_run_at_ms", sa.BigInteger(), nullable=True),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
    )

    op.create_table(
        "report_run",
        sa.Column("run_id", sa.String(length=64), primary_key=True),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column(
            "trigger_source", sa.String(length=16), nullable=False, server_default="manual"
        ),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="running"),
        sa.Column("fact_snapshot_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("summary_md", sa.Text(), nullable=False, server_default=""),
        sa.Column("report_path", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("proposals_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("proposal_status", sa.String(length=24), nullable=False, server_default="none"),
        sa.Column("model", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("tokens_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("finished_at_ms", sa.BigInteger(), nullable=True),
    )
    op.create_index("ix_report_run_task_id", "report_run", ["task_id"])
    op.create_index("ix_report_run_created_at_ms", "report_run", ["created_at_ms"])
    op.create_index(
        "ix_report_run_task_created", "report_run", ["task_id", "created_at_ms"]
    )

    conn = op.get_bind()
    # 0.2.3 移除 shadow 模式，存量 shadow 统一规整为 off，防止升级后意外开仓。
    conn.execute(sa.text("UPDATE setup_config SET mode = 'off' WHERE lower(mode) = 'shadow'"))
    # 清理已删除内置提示词在 agent_prompt 表中的孤立覆盖行。
    placeholders = ", ".join(f":k{i}" for i in range(len(_OBSOLETE_PROMPT_KEYS)))
    params = {f"k{i}": key for i, key in enumerate(_OBSOLETE_PROMPT_KEYS)}
    conn.execute(sa.text(f"DELETE FROM agent_prompt WHERE key IN ({placeholders})"), params)


def downgrade() -> None:
    """删除 ``report_run`` 与 ``report_task`` 表。"""
    op.drop_index("ix_report_run_task_created", table_name="report_run")
    op.drop_index("ix_report_run_created_at_ms", table_name="report_run")
    op.drop_index("ix_report_run_task_id", table_name="report_run")
    op.drop_table("report_run")
    op.drop_table("report_task")
