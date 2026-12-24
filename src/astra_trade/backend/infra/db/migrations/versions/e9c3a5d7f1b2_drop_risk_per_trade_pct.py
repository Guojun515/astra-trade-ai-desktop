"""风控配置移除已废弃的 risk_per_trade_pct 列。

单笔仓位已改由名义上限/动态定仓计算，该列不再参与任何读写；
从 risk_config 表彻底移除，避免接口与 Agent 配置上下文继续暴露该字段。

Revision ID: e9c3a5d7f1b2
Revises: c5d6e7f8a9b0
Create Date: 2026-12-23 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e9c3a5d7f1b2"
down_revision: str | Sequence[str] | None = "c5d6e7f8a9b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """删除已废弃的 risk_per_trade_pct 列。"""
    with op.batch_alter_table("risk_config") as batch:
        batch.drop_column("risk_per_trade_pct")


def downgrade() -> None:
    """恢复 risk_per_trade_pct 列（历史默认值 0.01）。"""
    with op.batch_alter_table("risk_config") as batch:
        batch.add_column(
            sa.Column(
                "risk_per_trade_pct",
                sa.Numeric(precision=10, scale=6),
                nullable=False,
                server_default="0.01",
            )
        )
