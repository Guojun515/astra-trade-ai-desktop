"""为 ``setup_config`` 增加账户级 ``symbols_json`` 列并从 ``agent_config`` 回填存量数据。

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2027-01-01 23:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f6a7b8c9d0e1"
down_revision: str | Sequence[str] | None = "e5f6a7b8c9d0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _has_table(table: str) -> bool:
    return table in sa.inspect(op.get_bind()).get_table_names()


def _has_column(table: str, column: str) -> bool:
    if not _has_table(table):
        return False
    return any(col["name"] == column for col in sa.inspect(op.get_bind()).get_columns(table))


def upgrade() -> None:
    """幂等新增 ``setup_config.symbols_json``，并用存量 ``agent_config.symbols_json`` 回填。"""
    if not _has_column("setup_config", "symbols_json"):
        op.add_column(
            "setup_config",
            sa.Column("symbols_json", sa.Text(), nullable=False, server_default="[]"),
        )
    if _has_column("setup_config", "symbols_json") and _has_column("agent_config", "symbols_json"):
        bind = op.get_bind()
        row = bind.execute(sa.text("SELECT symbols_json FROM agent_config LIMIT 1")).fetchone()
        legacy_symbols = str(row[0] or "[]").strip() if row is not None else "[]"
        if legacy_symbols and legacy_symbols != "[]":
            bind.execute(
                sa.text(
                    "UPDATE setup_config SET symbols_json = :syms "
                    "WHERE symbols_json IS NULL OR TRIM(symbols_json) IN ('', '[]')"
                ),
                {"syms": legacy_symbols},
            )


def downgrade() -> None:
    """移除 ``setup_config.symbols_json`` 列。"""
    if _has_column("setup_config", "symbols_json"):
        with op.batch_alter_table("setup_config") as batch_op:
            batch_op.drop_column("symbols_json")
