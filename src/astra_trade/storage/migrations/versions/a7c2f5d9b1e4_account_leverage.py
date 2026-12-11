"""账户合约杠杆配置表。

Revision ID: a7c2f5d9b1e4
Revises: e3b8c1f57d92
Create Date: 2026-12-10 10:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7c2f5d9b1e4"
down_revision: str | Sequence[str] | None = "e3b8c1f57d92"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """创建账户杠杆表：交易所杠杆的唯一事实来源。"""
    op.create_table(
        "account_leverage",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("exchange_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey("exchange_account.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("symbol", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("margin_mode", sa.String(length=16), nullable=False, server_default="cross"),
        sa.Column("position_side", sa.String(length=16), nullable=False, server_default="both"),
        sa.Column("lever_rate", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("synced_lever_rate", sa.Integer(), nullable=True),
        sa.Column("sync_status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("sync_message", sa.Text(), nullable=False, server_default=""),
        sa.Column("synced_at_ms", sa.BigInteger(), nullable=True),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.UniqueConstraint("account_id", "symbol", name="uq_account_leverage_symbol"),
    )
    op.create_index("ix_account_leverage_account_id", "account_leverage", ["account_id"])
    op.create_index("ix_account_leverage_exchange_id", "account_leverage", ["exchange_id"])
    op.create_index("ix_account_leverage_symbol", "account_leverage", ["symbol"])


def downgrade() -> None:
    """删除账户杠杆表。"""
    op.drop_index("ix_account_leverage_symbol", table_name="account_leverage")
    op.drop_index("ix_account_leverage_exchange_id", table_name="account_leverage")
    op.drop_index("ix_account_leverage_account_id", table_name="account_leverage")
    op.drop_table("account_leverage")
