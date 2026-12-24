"""新增 market_derivative_metric、sentiment_source 表，并在 agent_execution 补充舆情引用列。

Revision ID: c9f5e3a1b720
Revises: b8e4d1f2a309
Create Date: 2026-12-14 19:25:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9f5e3a1b720"
down_revision: str | None = "b8e4d1f2a309"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级表结构。"""
    op.create_table(
        "market_derivative_metric",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("exchange_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("metric", sa.String(length=32), nullable=False),
        sa.Column("period", sa.String(length=16), nullable=False, server_default="5m"),
        sa.Column("value_text", sa.String(length=64), nullable=False, server_default="0"),
        sa.Column("ts_ms", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint(
            "exchange_id",
            "symbol",
            "metric",
            "period",
            "ts_ms",
            name="uq_market_derivative_metric_key",
        ),
    )
    op.create_index(
        "ix_market_derivative_metric_lookup",
        "market_derivative_metric",
        ["exchange_id", "symbol", "metric", "ts_ms"],
    )

    op.create_table(
        "sentiment_source",
        sa.Column("source_id", sa.String(length=64), primary_key=True),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("interval_seconds", sa.Integer(), nullable=False, server_default="120"),
        sa.Column("api_key_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("api_key_hint", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("options_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("monthly_budget", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("daily_budget", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("retention_raw_days", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("retention_summary_days", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index("ix_sentiment_source_provider", "sentiment_source", ["provider"])

    with op.batch_alter_table("agent_execution") as batch_op:
        batch_op.add_column(
            sa.Column("sentiment_refs_json", sa.Text(), nullable=False, server_default="[]")
        )


def downgrade() -> None:
    """回退表结构。"""
    with op.batch_alter_table("agent_execution") as batch_op:
        batch_op.drop_column("sentiment_refs_json")
    op.drop_index("ix_sentiment_source_provider", table_name="sentiment_source")
    op.drop_table("sentiment_source")
    op.drop_index("ix_market_derivative_metric_lookup", table_name="market_derivative_metric")
    op.drop_table("market_derivative_metric")
