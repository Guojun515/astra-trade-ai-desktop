"""风控新增 AI 反向研判参数：开关、最低置信度与冷却秒数。

Revision ID: f2b6c9d41e73
Revises: a4d1e8c27b35
Create Date: 2026-12-11 10:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2b6c9d41e73"
down_revision: str | Sequence[str] | None = "a4d1e8c27b35"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增反向研判三项配置；旧账户默认关闭。"""
    with op.batch_alter_table("risk_config") as batch:
        batch.add_column(
            sa.Column(
                "reverse_probe_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("0"),
            )
        )
        batch.add_column(
            sa.Column(
                "reverse_min_confidence",
                sa.Numeric(precision=38, scale=18),
                nullable=False,
                server_default="0.6",
            )
        )
        batch.add_column(
            sa.Column(
                "reverse_cooldown_seconds",
                sa.Integer(),
                nullable=False,
                server_default="900",
            )
        )


def downgrade() -> None:
    """删除反向研判配置。"""
    with op.batch_alter_table("risk_config") as batch:
        batch.drop_column("reverse_cooldown_seconds")
        batch.drop_column("reverse_min_confidence")
        batch.drop_column("reverse_probe_enabled")
