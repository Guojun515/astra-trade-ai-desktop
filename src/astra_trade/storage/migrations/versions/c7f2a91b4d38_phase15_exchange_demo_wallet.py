"""Phase 15：模拟标记上移到交易所，账户新增虚拟资金余额。

``exchange_account.demo`` 表示"该账户是模拟盘"，语义上属于交易所对接（一个 UID）；
本迁移把它上移为 ``exchange_info.demo``，历史数据中任意账户为模拟盘的交易所整体标为模拟。
同时给 ``exchange_account`` 新增 ``demo_balance``，记录模拟账户可充入的虚拟资金。

Revision ID: c7f2a91b4d38
Revises: a1c4e6f92b30
Create Date: 2026-12-09 18:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "c7f2a91b4d38"
down_revision: Union[str, Sequence[str], None] = "a1c4e6f92b30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DECIMAL = sa.Numeric(precision=38, scale=18)


def upgrade() -> None:
    """上移模拟标记并为账户增加虚拟资金余额。"""
    bind = op.get_bind()
    demo_exchange_ids = [
        int(row[0])
        for row in bind.execute(
            sa.text("SELECT DISTINCT exchange_id FROM exchange_account WHERE demo = 1")
        ).fetchall()
    ]

    with op.batch_alter_table("exchange_info") as batch:
        batch.add_column(
            sa.Column("demo", sa.Boolean(), nullable=False, server_default=sa.text("0"))
        )

    with op.batch_alter_table("exchange_account") as batch:
        batch.add_column(
            sa.Column("demo_balance", DECIMAL, nullable=False, server_default="0")
        )
        batch.drop_column("demo")

    for exchange_id in demo_exchange_ids:
        bind.execute(
            sa.text("UPDATE exchange_info SET demo = 1 WHERE id = :id"),
            {"id": exchange_id},
        )


def downgrade() -> None:
    """回退到账户级模拟标记。

    Warning:
        虚拟资金余额会被丢弃；模拟标记按交易所回填到其下全部账户。
    """
    bind = op.get_bind()
    demo_exchange_ids = [
        int(row[0])
        for row in bind.execute(
            sa.text("SELECT id FROM exchange_info WHERE demo = 1")
        ).fetchall()
    ]

    with op.batch_alter_table("exchange_account") as batch:
        batch.add_column(
            sa.Column("demo", sa.Boolean(), nullable=False, server_default=sa.text("0"))
        )
        batch.drop_column("demo_balance")

    with op.batch_alter_table("exchange_info") as batch:
        batch.drop_column("demo")

    for exchange_id in demo_exchange_ids:
        bind.execute(
            sa.text("UPDATE exchange_account SET demo = 1 WHERE exchange_id = :id"),
            {"id": exchange_id},
        )
