"""新增 skill_package、tool_source 与 tool_grant 表（对话模式 T15 / T16）。

Revision ID: b4c5d6e7f8a9
Revises: a3b4c5d6e7f8
Create Date: 2026-12-23 10:30:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b4c5d6e7f8a9"
down_revision: str | Sequence[str] | None = "a3b4c5d6e7f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """创建声明式 Skill 包、统一外部工具源与工具授权表。"""
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS skill_package (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            skill_id VARCHAR(64) NOT NULL UNIQUE,
            name VARCHAR(128) NOT NULL UNIQUE,
            version VARCHAR(32) NOT NULL DEFAULT '1.0.0',
            description TEXT NOT NULL DEFAULT '',
            source_path TEXT NOT NULL DEFAULT '',
            sha256 VARCHAR(64) NOT NULL DEFAULT '',
            max_risk_level VARCHAR(8) NOT NULL DEFAULT 'L1',
            allowed_tools_json TEXT NOT NULL DEFAULT '[]',
            enabled BOOLEAN NOT NULL DEFAULT 1,
            installed_at_ms BIGINT NOT NULL DEFAULT 0,
            updated_at_ms BIGINT NOT NULL DEFAULT 0
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS tool_source (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id VARCHAR(64) NOT NULL UNIQUE,
            name VARCHAR(128) NOT NULL,
            kind VARCHAR(32) NOT NULL DEFAULT 'mcp',
            transport VARCHAR(32) NOT NULL DEFAULT 'stdio',
            endpoint TEXT NOT NULL DEFAULT '',
            command_json TEXT NOT NULL DEFAULT '[]',
            env_ciphertext TEXT,
            headers_ciphertext TEXT,
            enabled BOOLEAN NOT NULL DEFAULT 1,
            enabled_for_json TEXT NOT NULL DEFAULT '["chat"]',
            trust VARCHAR(16) NOT NULL DEFAULT 'external',
            description_hash VARCHAR(64) NOT NULL DEFAULT '',
            status VARCHAR(32) NOT NULL DEFAULT 'idle',
            last_error TEXT NOT NULL DEFAULT '',
            created_at_ms BIGINT NOT NULL DEFAULT 0,
            updated_at_ms BIGINT NOT NULL DEFAULT 0
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS tool_grant (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            grant_id VARCHAR(64) NOT NULL UNIQUE,
            source_key VARCHAR(128) NOT NULL,
            source_id VARCHAR(64),
            tool_name VARCHAR(192) NOT NULL,
            policy VARCHAR(16) NOT NULL DEFAULT 'ask',
            enabled_for_json TEXT NOT NULL DEFAULT '["chat"]',
            description_hash VARCHAR(64) NOT NULL DEFAULT '',
            updated_at_ms BIGINT NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_tool_grant_source_tool "
        "ON tool_grant (source_key, tool_name)"
    )


def downgrade() -> None:
    """回退：移除 Skill 与外部工具表。"""
    op.execute("DROP INDEX IF EXISTS uq_tool_grant_source_tool")
    op.execute("DROP TABLE IF EXISTS tool_grant")
    op.execute("DROP TABLE IF EXISTS tool_source")
    op.execute("DROP TABLE IF EXISTS skill_package")


__all__ = ["downgrade", "upgrade"]
