"""系统参数变更留痕表。

Revision ID: d7e4b2c9a861
Revises: f4d9a1c2b3e5
Create Date: 2026-12-22 10:00:00.000000
"""

from typing import Sequence, Union

from alembic import op

revision: str = "d7e4b2c9a861"
down_revision: Union[str, Sequence[str], None] = "f4d9a1c2b3e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """创建系统参数变更留痕表及索引。"""
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS config_change_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            config_key VARCHAR(256) NOT NULL,
            old_value TEXT,
            new_value TEXT,
            risk_level VARCHAR(16) NOT NULL DEFAULT 'L2',
            status VARCHAR(16) NOT NULL DEFAULT 'applied',
            changed_by VARCHAR(64) NOT NULL DEFAULT 'system',
            reason TEXT NOT NULL DEFAULT '',
            request_id VARCHAR(64) NOT NULL DEFAULT '',
            changed_at_ms BIGINT NOT NULL DEFAULT 0,
            rolled_back_at_ms BIGINT,
            rolled_back_by VARCHAR(64)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_config_change_log_config_key "
        "ON config_change_log (config_key)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_config_change_log_key_changed "
        "ON config_change_log (config_key, changed_at_ms)"
    )


def downgrade() -> None:
    """回退：删除系统参数变更留痕表。"""
    op.execute("DROP TABLE IF EXISTS config_change_log")


__all__ = ["downgrade", "upgrade"]
