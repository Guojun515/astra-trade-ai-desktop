"""Phase 10：持仓名义金额字段。

Revision ID: b3e5f7a91c20
Revises: 7a1c9e4d2b30
Create Date: 2026-12-08 00:30:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "b3e5f7a91c20"
down_revision: Union[str, Sequence[str], None] = "7a1c9e4d2b30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DECIMAL = sa.Numeric(precision=38, scale=18)


def upgrade() -> None:
    """为持仓增加名义金额，供风控持仓上限使用。"""
    with op.batch_alter_table("trade_position") as batch:
        batch.add_column(
            sa.Column("notional", DECIMAL, nullable=False, server_default="0")
        )


def downgrade() -> None:
    """删除持仓名义金额字段。"""
    with op.batch_alter_table("trade_position") as batch:
        batch.drop_column("notional")


__all__ = ["branch_labels", "depends_on", "down_revision", "revision"]
