"""合并舆情表到单一主库。

Revision ID: f4d9a1c2b3e5
Revises: c2e4a6f8b013
Create Date: 2026-12-21 22:00:00.000000
"""

from typing import Sequence, Union

from alembic import op

revision: str = "f4d9a1c2b3e5"
down_revision: Union[str, Sequence[str], None] = "c2e4a6f8b013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """在主库幂等创建舆情表及索引（兼容旧独立库升级场景）。"""
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS sentiment_item (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id VARCHAR(64) NOT NULL UNIQUE,
            source_id VARCHAR(64) NOT NULL,
            external_id VARCHAR(256) NOT NULL DEFAULT '',
            content_hash VARCHAR(64) NOT NULL UNIQUE,
            lang VARCHAR(16) NOT NULL DEFAULT 'zh',
            title TEXT NOT NULL,
            raw_content TEXT,
            ai_summary TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            symbols_json TEXT NOT NULL DEFAULT '[]',
            event_type VARCHAR(32) NOT NULL DEFAULT 'general',
            sentiment_score VARCHAR(16) NOT NULL DEFAULT '0',
            importance INTEGER NOT NULL DEFAULT 1,
            scored_by VARCHAR(64) NOT NULL DEFAULT 'rule',
            published_at_ms BIGINT NOT NULL DEFAULT 0,
            fetched_at_ms BIGINT NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_sentiment_item_pub ON sentiment_item (published_at_ms)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_sentiment_item_fetched ON sentiment_item (fetched_at_ms)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_sentiment_item_source_pub "
        "ON sentiment_item (source_id, published_at_ms)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS sentiment_metric (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id VARCHAR(64) NOT NULL,
            symbol VARCHAR(32) NOT NULL DEFAULT 'MARKET',
            metric VARCHAR(64) NOT NULL,
            period VARCHAR(16) NOT NULL DEFAULT '1d',
            value_text VARCHAR(64) NOT NULL DEFAULT '0',
            ts_ms BIGINT NOT NULL,
            CONSTRAINT uq_sentiment_metric_key UNIQUE (source_id, symbol, metric, period, ts_ms)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_sentiment_metric_lookup "
        "ON sentiment_metric (symbol, metric, ts_ms)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS sentiment_snapshot (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol VARCHAR(64) NOT NULL,
            window_end_ms BIGINT NOT NULL,
            composite_score VARCHAR(16) NOT NULL DEFAULT '0',
            label VARCHAR(32) NOT NULL DEFAULT '中性',
            narrative TEXT NOT NULL DEFAULT '',
            data_fingerprint VARCHAR(64) NOT NULL DEFAULT '',
            components_json TEXT NOT NULL DEFAULT '{}',
            top_event_ids_json TEXT NOT NULL DEFAULT '[]',
            freshness_json TEXT NOT NULL DEFAULT '{}',
            CONSTRAINT uq_sentiment_snapshot_key UNIQUE (symbol, window_end_ms)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_sentiment_snapshot_symbol_ts "
        "ON sentiment_snapshot (symbol, window_end_ms)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS sentiment_fetch_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id VARCHAR(64) NOT NULL,
            started_at_ms BIGINT NOT NULL DEFAULT 0,
            status VARCHAR(32) NOT NULL DEFAULT 'ok',
            items_count INTEGER NOT NULL DEFAULT 0,
            cost_units INTEGER NOT NULL DEFAULT 0,
            error TEXT NOT NULL DEFAULT ''
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_sentiment_fetch_log_src_ts "
        "ON sentiment_fetch_log (source_id, started_at_ms)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS sentiment_trigger_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reason VARCHAR(64) NOT NULL,
            symbols_json TEXT NOT NULL DEFAULT '[]',
            event_ids_json TEXT NOT NULL DEFAULT '[]',
            accepted BOOLEAN NOT NULL DEFAULT 0,
            merged BOOLEAN NOT NULL DEFAULT 0,
            reject_reason TEXT NOT NULL DEFAULT '',
            created_at_ms BIGINT NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_sentiment_trigger_log_ts "
        "ON sentiment_trigger_log (created_at_ms)"
    )


def downgrade() -> None:
    """回退：移除主库中的舆情表。"""
    for table in (
        "sentiment_trigger_log",
        "sentiment_fetch_log",
        "sentiment_snapshot",
        "sentiment_metric",
        "sentiment_item",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table}")
