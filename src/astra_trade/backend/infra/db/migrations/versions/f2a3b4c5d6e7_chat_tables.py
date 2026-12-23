"""新增对话模式主库业务表及 FTS5 附件分块索引表（对话模式 T3）。

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
Create Date: 2026-12-23 09:45:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f2a3b4c5d6e7"
down_revision: str | Sequence[str] | None = "e1f2a3b4c5d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """创建 chat_* 业务表与 chat_attachment_chunk FTS5 虚表。"""
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_session (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id VARCHAR(64) NOT NULL UNIQUE,
            title VARCHAR(256) NOT NULL DEFAULT '新对话',
            pinned BOOLEAN NOT NULL DEFAULT 0,
            archived BOOLEAN NOT NULL DEFAULT 0,
            exchange_id INTEGER NOT NULL DEFAULT 0,
            account_id INTEGER NOT NULL DEFAULT 0,
            account_label VARCHAR(128) NOT NULL DEFAULT '',
            trade_env VARCHAR(16) NOT NULL DEFAULT 'demo',
            model_id VARCHAR(64) NOT NULL DEFAULT '',
            permission_mode VARCHAR(32) NOT NULL DEFAULT 'read_only',
            active_skills_json TEXT NOT NULL DEFAULT '[]',
            summary TEXT NOT NULL DEFAULT '',
            token_used INTEGER NOT NULL DEFAULT 0,
            created_at_ms BIGINT NOT NULL DEFAULT 0,
            updated_at_ms BIGINT NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_chat_session_updated "
        "ON chat_session (pinned, updated_at_ms)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_message (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id VARCHAR(64) NOT NULL UNIQUE,
            session_id VARCHAR(64) NOT NULL,
            role VARCHAR(16) NOT NULL,
            content TEXT NOT NULL DEFAULT '',
            reasoning TEXT NOT NULL DEFAULT '',
            tool_calls_json TEXT NOT NULL DEFAULT '[]',
            tool_call_id VARCHAR(64) NOT NULL DEFAULT '',
            attachments_json TEXT NOT NULL DEFAULT '[]',
            cards_json TEXT NOT NULL DEFAULT '[]',
            model_id VARCHAR(64) NOT NULL DEFAULT '',
            model VARCHAR(128) NOT NULL DEFAULT '',
            prompt_tokens INTEGER NOT NULL DEFAULT 0,
            completion_tokens INTEGER NOT NULL DEFAULT 0,
            latency_ms INTEGER NOT NULL DEFAULT 0,
            status VARCHAR(32) NOT NULL DEFAULT 'done',
            error TEXT NOT NULL DEFAULT '',
            created_at_ms BIGINT NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_chat_message_session_created "
        "ON chat_message (session_id, created_at_ms)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_attachment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attachment_id VARCHAR(64) NOT NULL UNIQUE,
            session_id VARCHAR(64) NOT NULL,
            filename VARCHAR(256) NOT NULL,
            mime_type VARCHAR(128) NOT NULL DEFAULT '',
            file_ext VARCHAR(32) NOT NULL DEFAULT '',
            size_bytes INTEGER NOT NULL DEFAULT 0,
            sha256 VARCHAR(64) NOT NULL DEFAULT '',
            storage_path TEXT NOT NULL,
            parse_status VARCHAR(32) NOT NULL DEFAULT 'pending',
            parse_error TEXT NOT NULL DEFAULT '',
            chunk_count INTEGER NOT NULL DEFAULT 0,
            char_count INTEGER NOT NULL DEFAULT 0,
            expires_at_ms BIGINT,
            created_at_ms BIGINT NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_chat_attachment_session "
        "ON chat_attachment (session_id, created_at_ms)"
    )

    op.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS chat_attachment_chunk USING fts5(
            attachment_id UNINDEXED,
            session_id UNINDEXED,
            chunk_index UNINDEXED,
            title,
            content,
            tokenize='unicode61'
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_dataset (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dataset_id VARCHAR(64) NOT NULL UNIQUE,
            session_id VARCHAR(64) NOT NULL,
            name VARCHAR(256) NOT NULL DEFAULT '',
            source_tool VARCHAR(64) NOT NULL DEFAULT '',
            file_path TEXT NOT NULL,
            schema_json TEXT NOT NULL DEFAULT '[]',
            row_count INTEGER NOT NULL DEFAULT 0,
            expires_at_ms BIGINT,
            created_at_ms BIGINT NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_chat_dataset_session "
        "ON chat_dataset (session_id, created_at_ms)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_export (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            export_id VARCHAR(64) NOT NULL UNIQUE,
            session_id VARCHAR(64) NOT NULL,
            format VARCHAR(16) NOT NULL,
            title VARCHAR(256) NOT NULL DEFAULT '',
            file_path TEXT NOT NULL,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            row_count INTEGER NOT NULL DEFAULT 0,
            redacted BOOLEAN NOT NULL DEFAULT 1,
            expires_at_ms BIGINT,
            created_at_ms BIGINT NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_chat_export_session "
        "ON chat_export (session_id, created_at_ms)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_action (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action_id VARCHAR(64) NOT NULL UNIQUE,
            session_id VARCHAR(64) NOT NULL,
            message_id VARCHAR(64) NOT NULL DEFAULT '',
            action_type VARCHAR(64) NOT NULL,
            risk_level VARCHAR(16) NOT NULL DEFAULT 'L2',
            status VARCHAR(32) NOT NULL DEFAULT 'pending',
            payload_json TEXT NOT NULL DEFAULT '{}',
            payload_hash VARCHAR(64) NOT NULL DEFAULT '',
            preview_json TEXT NOT NULL DEFAULT '{}',
            exchange_id INTEGER NOT NULL DEFAULT 0,
            account_id INTEGER NOT NULL DEFAULT 0,
            trade_env VARCHAR(16) NOT NULL DEFAULT 'demo',
            reason TEXT NOT NULL DEFAULT '',
            result_json TEXT NOT NULL DEFAULT '{}',
            error TEXT NOT NULL DEFAULT '',
            expires_at_ms BIGINT,
            confirmed_at_ms BIGINT,
            executed_at_ms BIGINT,
            created_at_ms BIGINT NOT NULL DEFAULT 0,
            updated_at_ms BIGINT NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_chat_action_session_status "
        "ON chat_action (session_id, status)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_memory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            memory_id VARCHAR(64) NOT NULL UNIQUE,
            scope VARCHAR(16) NOT NULL DEFAULT 'global',
            account_id INTEGER NOT NULL DEFAULT 0,
            category VARCHAR(64) NOT NULL DEFAULT 'preference',
            content TEXT NOT NULL,
            source_session_id VARCHAR(64) NOT NULL DEFAULT '',
            enabled BOOLEAN NOT NULL DEFAULT 1,
            created_at_ms BIGINT NOT NULL DEFAULT 0,
            updated_at_ms BIGINT NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_chat_memory_scope_enabled "
        "ON chat_memory (scope, account_id, enabled)"
    )


def downgrade() -> None:
    """回退：按逆序删除对话模式全部表。"""
    for table in (
        "chat_memory",
        "chat_action",
        "chat_export",
        "chat_dataset",
        "chat_attachment_chunk",
        "chat_attachment",
        "chat_message",
        "chat_session",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table}")


__all__ = ["downgrade", "upgrade"]
