"""风控新增本地保本与移动追踪止损参数。

Revision ID: a8f4c2e19b07
Revises: e7a3f1c9b2d4
Create Date: 2026-12-16 00:40:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a8f4c2e19b07"
down_revision: str | Sequence[str] | None = "e7a3f1c9b2d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增保本与移动追踪止损四项配置；默认开启。"""
    with op.batch_alter_table("risk_config") as batch:
        batch.add_column(
            sa.Column(
                "trailing_stop_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("1"),
            )
        )
        batch.add_column(
            sa.Column(
                "breakeven_trigger_atr",
                sa.Numeric(precision=38, scale=18),
                nullable=False,
                server_default="1.0",
            )
        )
        batch.add_column(
            sa.Column(
                "breakeven_fee_buffer",
                sa.Numeric(precision=38, scale=18),
                nullable=False,
                server_default="0.001",
            )
        )
        batch.add_column(
            sa.Column(
                "trailing_stop_atr",
                sa.Numeric(precision=38, scale=18),
                nullable=False,
                server_default="1.0",
            )
        )


def downgrade() -> None:
    """删除保本与移动追踪止损配置。"""
    with op.batch_alter_table("risk_config") as batch:
        batch.drop_column("trailing_stop_atr")
        batch.drop_column("breakeven_fee_buffer")
        batch.drop_column("breakeven_trigger_atr")
        batch.drop_column("trailing_stop_enabled")
