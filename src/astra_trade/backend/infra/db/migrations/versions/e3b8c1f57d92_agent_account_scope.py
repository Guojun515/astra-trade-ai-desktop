"""Agent 记录补充交易所账户归属。

Revision ID: e3b8c1f57d92
Revises: d9e5b7c31a24
Create Date: 2026-12-10 02:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e3b8c1f57d92"
down_revision: str | Sequence[str] | None = "d9e5b7c31a24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 决策、模型调用与工具调用都要能追溯到具体交易所账户。
_TABLES = ("agent_decision", "agent_model_call", "agent_tool_call")


def upgrade() -> None:
    """为 Agent 审计三张表补充 exchange_id / account_id / account_label。"""
    for table in _TABLES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(
                sa.Column("exchange_id", sa.Integer(), nullable=False, server_default="0")
            )
            batch.add_column(
                sa.Column("account_id", sa.Integer(), nullable=False, server_default="0")
            )
            batch.add_column(
                sa.Column("account_label", sa.String(length=128), nullable=False, server_default="")
            )


def downgrade() -> None:
    """移除账户归属列。"""
    for table in _TABLES:
        with op.batch_alter_table(table) as batch:
            batch.drop_column("account_label")
            batch.drop_column("account_id")
            batch.drop_column("exchange_id")
