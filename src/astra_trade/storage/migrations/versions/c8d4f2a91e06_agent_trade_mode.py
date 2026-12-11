"""Agent 交易模式：直接交易、网格交易与自动选择。

Revision ID: c8d4f2a91e06
Revises: b7e2a9c41d83
Create Date: 2026-12-09 20:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8d4f2a91e06"
down_revision: str | Sequence[str] | None = "b7e2a9c41d83"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增 Agent 交易模式，旧配置默认自动选择。"""
    with op.batch_alter_table("agent_config") as batch:
        batch.add_column(
            sa.Column("trade_mode", sa.String(length=16), nullable=False, server_default="AUTO")
        )


def downgrade() -> None:
    """删除 Agent 交易模式字段。"""
    with op.batch_alter_table("agent_config") as batch:
        batch.drop_column("trade_mode")
