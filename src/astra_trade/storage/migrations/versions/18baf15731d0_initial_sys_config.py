"""初始迁移：创建系统配置表 sys_config。

Revision ID: 18baf15731d0
Revises:
Create Date: 2026-12-07 21:33:36.277249
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# Alembic 版本标识；不要随意修改。
revision: str = "18baf15731d0"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """升级：创建 sys_config 表及其唯一索引。"""
    # 系统配置表：key/value 形式，key 唯一。
    op.create_table(
        "sys_config",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        # 创建时间与更新时间均使用 UTC Unix 毫秒。
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sys_config")),
    )
    # 为 key 建唯一索引，保证配置键不重复。
    with op.batch_alter_table("sys_config", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_sys_config_key"), ["key"], unique=True)


def downgrade() -> None:
    """回退：删除索引与 sys_config 表。"""
    with op.batch_alter_table("sys_config", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_sys_config_key"))

    op.drop_table("sys_config")
