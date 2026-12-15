"""风控新增 AGENT 模式默认 ATR 上限止盈倍数。

Revision ID: b1d3e5f7a902
Revises: a8f4c2e19b07
Create Date: 2026-12-16 00:52:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b1d3e5f7a902"
down_revision: str | Sequence[str] | None = "a8f4c2e19b07"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增 take_profit_atr_multiplier，默认 4.0×ATR 兜底上限止盈。"""
    with op.batch_alter_table("risk_config") as batch:
        batch.add_column(
            sa.Column(
                "take_profit_atr_multiplier",
                sa.Numeric(precision=38, scale=18),
                nullable=True,
                server_default="4.0",
            )
        )


def downgrade() -> None:
    """删除 AGENT 模式默认 ATR 止盈倍数。"""
    with op.batch_alter_table("risk_config") as batch:
        batch.drop_column("take_profit_atr_multiplier")
