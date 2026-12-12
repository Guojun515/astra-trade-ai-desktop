"""账户资金流水表：记录充入 / 划出的每一笔资金划转。

Revision ID: a7c4e2b90d15
Revises: c5d8a3f17e64
Create Date: 2026-12-13 01:05:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "a7c4e2b90d15"
down_revision: Union[str, Sequence[str], None] = "c5d8a3f17e64"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DECIMAL = sa.Numeric(precision=38, scale=18)


def upgrade() -> None:
    """创建资金流水表，并回填历史模拟资金为一笔充入记录。

    ``exchange_cash_flow`` 只用逻辑 ``exchange_id`` / ``account_id``（不建外键）：
    流水是历史事实，删除账户时应由仓储显式清理，而不是随账户一起被级联删除。
    """
    op.create_table(
        "exchange_cash_flow",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("exchange_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("account_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("flow_type", sa.String(16), nullable=False, server_default="deposit"),
        sa.Column("amount", DECIMAL, nullable=False, server_default="0"),
        sa.Column("balance_after", DECIMAL, nullable=False, server_default="0"),
        sa.Column("currency", sa.String(16), nullable=False, server_default="USDT"),
        sa.Column("remark", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index("ix_exchange_cash_flow_exchange_id", "exchange_cash_flow", ["exchange_id"])
    op.create_index(
        "ix_exchange_cash_flow_account_time",
        "exchange_cash_flow",
        ["account_id", "created_at_ms"],
    )
    # 回填：升级前已有的模拟资金没有流水，补一笔「期初余额」，
    # 让 demo_balance 从第一天起就能与流水逐笔对上。
    op.get_bind().execute(
        sa.text(
            "INSERT INTO exchange_cash_flow "
            "(exchange_id, account_id, flow_type, amount, balance_after, currency, remark, "
            "created_at_ms) "
            "SELECT exchange_id, id, 'deposit', demo_balance, demo_balance, 'USDT', "
            "'期初余额（升级回填）', updated_at_ms "
            "FROM exchange_account WHERE demo_balance > 0"
        )
    )


def downgrade() -> None:
    """删除资金流水表。"""
    op.drop_index("ix_exchange_cash_flow_account_time", table_name="exchange_cash_flow")
    op.drop_index("ix_exchange_cash_flow_exchange_id", table_name="exchange_cash_flow")
    op.drop_table("exchange_cash_flow")


__all__ = ["branch_labels", "depends_on", "down_revision", "revision"]
