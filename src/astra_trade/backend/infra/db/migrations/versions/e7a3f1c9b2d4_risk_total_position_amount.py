"""风控去掉单笔上限，新增总名义额度仓位。

迁移规则：
- 新「单策略最大名义仓位」继承旧「单笔下单上限」(max_order_amount)；
- 新「总名义额度仓位」(max_total_position_amount) 继承旧「单策略最大名义仓位」
  (max_position_amount)；
- 删除 risk_config 与 risk_symbol_override 的 max_order_amount 列；
- 币种覆盖的 max_position_amount 继承旧覆盖的单笔上限（空值继续继承账户默认）。

Revision ID: e7a3f1c9b2d4
Revises: c9f5e3a1b720
Create Date: 2026-12-15 10:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7a3f1c9b2d4"
down_revision: str | Sequence[str] | None = "c9f5e3a1b720"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增总名义额度列并迁移旧单笔/仓位上限取值，然后删除单笔上限列。"""
    with op.batch_alter_table("risk_config") as batch:
        batch.add_column(
            sa.Column(
                "max_total_position_amount",
                sa.Numeric(precision=38, scale=18),
                nullable=False,
                server_default="5000",
            )
        )
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE risk_config "
            "SET max_total_position_amount = max_position_amount, "
            "max_position_amount = max_order_amount"
        )
    )
    conn.execute(
        sa.text(
            "UPDATE risk_symbol_override SET max_position_amount = max_order_amount"
        )
    )
    with op.batch_alter_table("risk_config") as batch:
        batch.drop_column("max_order_amount")
    with op.batch_alter_table("risk_symbol_override") as batch:
        batch.drop_column("max_order_amount")


def downgrade() -> None:
    """恢复单笔上限列并按同一规则反向回填。"""
    with op.batch_alter_table("risk_config") as batch:
        batch.add_column(
            sa.Column(
                "max_order_amount",
                sa.Numeric(precision=38, scale=18),
                nullable=False,
                server_default="1000",
            )
        )
    with op.batch_alter_table("risk_symbol_override") as batch:
        batch.add_column(
            sa.Column(
                "max_order_amount",
                sa.Numeric(precision=38, scale=18),
                nullable=True,
            )
        )
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE risk_config "
            "SET max_order_amount = max_position_amount, "
            "max_position_amount = max_total_position_amount"
        )
    )
    conn.execute(
        sa.text(
            "UPDATE risk_symbol_override SET max_order_amount = max_position_amount, "
            "max_position_amount = NULL"
        )
    )
    with op.batch_alter_table("risk_config") as batch:
        batch.drop_column("max_total_position_amount")
