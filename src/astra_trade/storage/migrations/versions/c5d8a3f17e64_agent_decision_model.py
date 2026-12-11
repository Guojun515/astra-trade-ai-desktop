"""AI 决策记录补充产出决策的模型。

Revision ID: c5d8a3f17e64
Revises: f2b6c9d41e73
Create Date: 2026-12-11 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5d8a3f17e64"
down_revision: str | Sequence[str] | None = "f2b6c9d41e73"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """决策记录新增模型 ID 与模型名；历史记录留空。"""
    with op.batch_alter_table("agent_decision") as batch:
        batch.add_column(
            sa.Column("model_id", sa.String(length=64), nullable=False, server_default="")
        )
        batch.add_column(
            sa.Column("model", sa.String(length=128), nullable=False, server_default="")
        )
    op.create_index(op.f("ix_agent_decision_model_id"), "agent_decision", ["model_id"])


def downgrade() -> None:
    """删除决策记录上的模型字段。"""
    op.drop_index(op.f("ix_agent_decision_model_id"), table_name="agent_decision")
    with op.batch_alter_table("agent_decision") as batch:
        batch.drop_column("model")
        batch.drop_column("model_id")
