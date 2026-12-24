"""策略创建来源与创建幂等键。

Revision ID: d9e5b7c31a24
Revises: c8d4f2a91e06
Create Date: 2026-12-09 22:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d9e5b7c31a24"
down_revision: str | Sequence[str] | None = "c8d4f2a91e06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """历史策略默认人工创建，新增不可变来源与唯一创建幂等键。"""
    with op.batch_alter_table("strategy_info") as batch:
        batch.add_column(
            sa.Column("source", sa.String(length=16), nullable=False, server_default="MANUAL")
        )
        batch.add_column(sa.Column("source_execution_id", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("source_decision_id", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("idempotency_key", sa.String(length=128), nullable=True))
        batch.create_unique_constraint("uq_strategy_info_idempotency_key", ["idempotency_key"])


def downgrade() -> None:
    """删除策略来源与创建幂等键。"""
    with op.batch_alter_table("strategy_info") as batch:
        batch.drop_constraint("uq_strategy_info_idempotency_key", type_="unique")
        batch.drop_column("idempotency_key")
        batch.drop_column("source_decision_id")
        batch.drop_column("source_execution_id")
        batch.drop_column("source")
