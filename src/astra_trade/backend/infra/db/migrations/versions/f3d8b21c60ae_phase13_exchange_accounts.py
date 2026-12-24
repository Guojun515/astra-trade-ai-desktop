"""Phase 13：交易所对接与账户两级结构。

把 ``exchange_info`` 拆成 UID 级对接表 + 账户表，
交易/风控/策略域的字符串 ``exchange`` / ``account`` 列换成整数外键。

Revision ID: f3d8b21c60ae
Revises: e5b9d3f82a10
Create Date: 2026-12-09 10:00:00.000000
"""

from __future__ import annotations

import time
from typing import Any, Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "f3d8b21c60ae"
down_revision: Union[str, Sequence[str], None] = "e5b9d3f82a10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 需要从字符串维度切换为整数外键的业务表。
_SCOPED_TABLES = (
    "trade_order",
    "trade_fill",
    "trade_position",
    "trade_account_snapshot",
    "trade_event",
    "risk_config",
    "risk_record",
    "strategy_info",
)

# 表 → 主键列，用于逐行回填。
_PRIMARY_KEYS = {
    "trade_order": "local_order_id",
    "trade_fill": "id",
    "trade_position": "id",
    "trade_account_snapshot": "id",
    "trade_event": "id",
    "risk_config": "id",
    "risk_record": "id",
    "strategy_info": "strategy_id",
}

# 没有 exchange 列、只有 account 列的历史表。
_ACCOUNT_ONLY_TABLES = frozenset({"trade_event"})


def _now_ms() -> int:
    """当前 UTC 毫秒时间戳。"""
    return int(time.time() * 1000)


def _drop_index_if_exists(name: str) -> None:
    """SQLite 安全的索引删除。"""
    op.execute(sa.text(f"DROP INDEX IF EXISTS {name}"))


def _backfill(
    bind: Any,
    table: str,
    lookup: dict[Any, tuple[int, int]],
) -> None:
    """按旧字符串维度回填 exchange_id / account_id。"""
    primary_key = _PRIMARY_KEYS[table]
    account_only = table in _ACCOUNT_ONLY_TABLES
    columns = f"{primary_key}, account" if account_only else f"{primary_key}, exchange, account"
    rows = bind.execute(sa.text(f"SELECT {columns} FROM {table}")).fetchall()
    for row in rows:
        key = str(row[1]) if account_only else (row[1], row[2])
        ids = lookup.get(key)
        if ids is None:
            continue
        bind.execute(
            sa.text(f"UPDATE {table} SET exchange_id = :e, account_id = :a WHERE {primary_key} = :pk"),
            {"e": ids[0], "a": ids[1], "pk": row[0]},
        )


def upgrade() -> None:
    """升级到两级交易所/账户结构。"""
    bind = op.get_bind()
    now_ms = _now_ms()

    # ------------------------------------------------------------------
    # 1) exchange_info 扩容：UID 级字段与凭证列。
    # ------------------------------------------------------------------
    with op.batch_alter_table("exchange_info") as batch:
        batch.add_column(
            sa.Column("exchange_code", sa.String(32), nullable=False, server_default="htx")
        )
        batch.add_column(sa.Column("exchange_no", sa.String(64), nullable=False, server_default=""))
        batch.add_column(
            sa.Column("exchange_name", sa.String(128), nullable=False, server_default="")
        )
        batch.add_column(
            sa.Column("api_key_ciphertext", sa.Text(), nullable=False, server_default="")
        )
        batch.add_column(
            sa.Column("api_secret_ciphertext", sa.Text(), nullable=False, server_default="")
        )
        batch.add_column(
            sa.Column("api_key_hint", sa.String(32), nullable=False, server_default="")
        )
        batch.add_column(
            sa.Column("request_timeout_seconds", sa.Float(), nullable=False, server_default="10")
        )
        batch.add_column(
            sa.Column(
                "rate_limit_enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")
            )
        )
        batch.add_column(
            sa.Column("read_rate_limit", sa.Integer(), nullable=False, server_default="72")
        )
        batch.add_column(
            sa.Column("trade_rate_limit", sa.Integer(), nullable=False, server_default="72")
        )
        batch.add_column(
            sa.Column("public_rate_limit", sa.Integer(), nullable=False, server_default="240")
        )
        batch.add_column(
            sa.Column("rate_limit_period_seconds", sa.Float(), nullable=False, server_default="3")
        )
        batch.add_column(sa.Column("max_retries", sa.Integer(), nullable=False, server_default="2"))
        batch.add_column(
            sa.Column("retry_backoff_seconds", sa.Float(), nullable=False, server_default="0.5")
        )

    # ------------------------------------------------------------------
    # 2) 账户表。
    # ------------------------------------------------------------------
    op.create_table(
        "exchange_account",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("exchange_id", sa.Integer(), nullable=False),
        sa.Column("account_code", sa.String(64), nullable=False),
        sa.Column("account_name", sa.String(128), nullable=False, server_default=""),
        sa.Column("account_type", sa.String(16), nullable=False, server_default="futures"),
        sa.Column("margin_mode", sa.String(16), nullable=False, server_default="cross"),
        sa.Column("position_mode", sa.String(16), nullable=False, server_default="single_side"),
        sa.Column("demo", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("trading_enabled", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("extra_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exchange_account")),
        sa.ForeignKeyConstraint(
            ["exchange_id"], ["exchange_info.id"], name=op.f("fk_exchange_account_exchange_id")
        ),
        sa.UniqueConstraint("exchange_id", "account_code", name="uq_exchange_account_code"),
        sa.UniqueConstraint("exchange_id", "account_type", name="uq_exchange_account_type"),
    )
    op.create_index(
        op.f("ix_exchange_account_exchange_id"), "exchange_account", ["exchange_id"]
    )
    op.create_index(op.f("ix_exchange_account_account_code"), "exchange_account", ["account_code"])

    # ------------------------------------------------------------------
    # 3) 数据迁移：旧账户行 → 新对接 + 合约账户。
    # ------------------------------------------------------------------
    old_rows = bind.execute(
        sa.text(
            "SELECT id, exchange, account, name, margin_mode, position_mode, demo,"
            " trading_enabled FROM exchange_info ORDER BY id"
        )
    ).fetchall()
    key_rows = bind.execute(
        sa.text(
            "SELECT exchange, account, api_key_ciphertext, api_secret_ciphertext, api_key_hint"
            " FROM exchange_api_key"
        )
    ).fetchall()
    key_map = {(row[0], row[1]): row for row in key_rows}

    counters: dict[str, int] = {}
    mapping: dict[tuple[Any, Any], tuple[int, int]] = {}
    by_account: dict[str, tuple[int, int]] = {}

    for row in old_rows:
        info_id = row[0]
        code = str(row[1] or "htx").lower()
        counters[code] = counters.get(code, 0) + 1
        exchange_no = f"{code}-{counters[code]}"
        name = str(row[3] or "").strip() or f"{code.upper()} {exchange_no}"
        key = key_map.get((row[1], row[2]))
        bind.execute(
            sa.text(
                "UPDATE exchange_info SET exchange_code = :code, exchange_no = :no,"
                " exchange_name = :name, api_key_ciphertext = :ak,"
                " api_secret_ciphertext = :sk, api_key_hint = :hint WHERE id = :id"
            ),
            {
                "code": code,
                "no": exchange_no,
                "name": name,
                "ak": key[2] if key is not None else "",
                "sk": key[3] if key is not None else "",
                "hint": key[4] if key is not None else "",
                "id": info_id,
            },
        )
        account_code = f"{exchange_no}-futures"
        result = bind.execute(
            sa.text(
                "INSERT INTO exchange_account (exchange_id, account_code, account_name,"
                " account_type, margin_mode, position_mode, demo, enabled,"
                " trading_enabled, is_default, extra_json, created_at_ms, updated_at_ms)"
                " VALUES (:exchange_id, :account_code, :account_name, 'futures',"
                " :margin_mode, :position_mode, :demo, 1, :trading_enabled, 1, '{}',"
                " :now, :now)"
            ),
            {
                "exchange_id": info_id,
                "account_code": account_code,
                "account_name": account_code,
                "margin_mode": str(row[4] or "cross"),
                "position_mode": str(row[5] or "single_side"),
                "demo": 1 if row[6] else 0,
                "trading_enabled": 1 if row[7] else 0,
                "now": now_ms,
            },
        )
        account_id = int(result.lastrowid)
        mapping[(row[1], row[2])] = (info_id, account_id)
        by_account.setdefault(str(row[2]), (info_id, account_id))

    # ------------------------------------------------------------------
    # 4) 业务表：新增整数外键并回填。
    # ------------------------------------------------------------------
    for table in _SCOPED_TABLES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(
                sa.Column("exchange_id", sa.Integer(), nullable=False, server_default="0")
            )
            batch.add_column(
                sa.Column("account_id", sa.Integer(), nullable=False, server_default="0")
            )

    for table in _SCOPED_TABLES:
        lookup: dict[Any, tuple[int, int]] = (
            by_account if table in _ACCOUNT_ONLY_TABLES else mapping
        )
        _backfill(bind, table, lookup)

    # ------------------------------------------------------------------
    # 5) 业务表：删除字符串列并重建唯一约束。
    # ------------------------------------------------------------------
    for table in _SCOPED_TABLES:
        _drop_index_if_exists(f"ix_{table}_exchange")
        _drop_index_if_exists(f"ix_{table}_account")

    with op.batch_alter_table("trade_order") as batch:
        batch.drop_constraint("uq_trade_order_exchange_order", type_="unique")
        batch.drop_column("exchange")
        batch.drop_column("account")
        batch.create_unique_constraint(
            "uq_trade_order_exchange_order", ["exchange_id", "exchange_order_id"]
        )

    with op.batch_alter_table("trade_fill") as batch:
        batch.drop_constraint("uq_trade_fill_exchange_trade", type_="unique")
        batch.drop_column("exchange")
        batch.drop_column("account")
        batch.create_unique_constraint(
            "uq_trade_fill_exchange_trade", ["exchange_id", "exchange_trade_id"]
        )

    with op.batch_alter_table("trade_position") as batch:
        batch.drop_constraint("uq_trade_position_key", type_="unique")
        batch.drop_column("exchange")
        batch.drop_column("account")
        batch.create_unique_constraint(
            "uq_trade_position_key",
            ["exchange_id", "account_id", "symbol", "position_side", "margin_mode"],
        )

    with op.batch_alter_table("risk_config") as batch:
        batch.drop_constraint("uq_risk_config_exchange_account", type_="unique")
        batch.drop_column("exchange")
        batch.drop_column("account")
        batch.create_unique_constraint(
            "uq_risk_config_account", ["exchange_id", "account_id"]
        )

    for table in ("trade_account_snapshot", "risk_record", "strategy_info"):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("exchange")
            batch.drop_column("account")

    with op.batch_alter_table("trade_event") as batch:
        batch.drop_column("account")

    for table in _SCOPED_TABLES:
        op.create_index(f"ix_{table}_exchange_id", table, ["exchange_id"])
        op.create_index(f"ix_{table}_account_id", table, ["account_id"])

    # ------------------------------------------------------------------
    # 6) 交易所表收尾：删除旧列、补唯一索引。
    # ------------------------------------------------------------------
    _drop_index_if_exists("ix_exchange_info_exchange")
    _drop_index_if_exists("ix_exchange_info_account")
    with op.batch_alter_table("exchange_info") as batch:
        batch.drop_constraint("uq_exchange_info_account", type_="unique")
        batch.drop_column("exchange")
        batch.drop_column("account")
        batch.drop_column("name")
        batch.drop_column("margin_mode")
        batch.drop_column("position_mode")
        batch.drop_column("demo")
        batch.drop_column("trading_enabled")
    op.create_index("ix_exchange_info_exchange_code", "exchange_info", ["exchange_code"])
    op.create_index("ix_exchange_info_exchange_no", "exchange_info", ["exchange_no"], unique=True)

    # ------------------------------------------------------------------
    # 7) 凭证表下线、编号计数器落库。
    # ------------------------------------------------------------------
    _drop_index_if_exists("ix_exchange_api_key_exchange")
    _drop_index_if_exists("ix_exchange_api_key_account")
    op.drop_table("exchange_api_key")

    for code, value in counters.items():
        exists = bind.execute(
            sa.text("SELECT 1 FROM sys_config WHERE key = :key"),
            {"key": f"exchange.no.{code}"},
        ).first()
        if exists is None:
            bind.execute(
                sa.text(
                    "INSERT INTO sys_config (key, value, description, created_at_ms, updated_at_ms)"
                    " VALUES (:key, :value, :description, :now, :now)"
                ),
                {
                    "key": f"exchange.no.{code}",
                    "value": str(value),
                    "description": "交易所编号计数器",
                    "now": now_ms,
                },
            )
        else:
            bind.execute(
                sa.text("UPDATE sys_config SET value = :value, updated_at_ms = :now WHERE key = :key"),
                {"key": f"exchange.no.{code}", "value": str(value), "now": now_ms},
            )


def downgrade() -> None:
    """回退到字符串维度。

    Warning:
        该回退只恢复结构，不还原凭证与账户映射数据。
    """
    _drop_index_if_exists("ix_exchange_info_exchange_code")
    _drop_index_if_exists("ix_exchange_info_exchange_no")
    with op.batch_alter_table("exchange_info") as batch:
        batch.add_column(sa.Column("exchange", sa.String(32), nullable=False, server_default="htx"))
        batch.add_column(sa.Column("account", sa.String(64), nullable=False, server_default="default"))
        batch.add_column(sa.Column("name", sa.String(128), nullable=False, server_default=""))
        batch.add_column(sa.Column("margin_mode", sa.String(16), nullable=False, server_default="cross"))
        batch.add_column(
            sa.Column("position_mode", sa.String(16), nullable=False, server_default="single_side")
        )
        batch.add_column(sa.Column("demo", sa.Boolean(), nullable=False, server_default=sa.text("0")))
        batch.add_column(
            sa.Column("trading_enabled", sa.Boolean(), nullable=False, server_default=sa.text("0"))
        )
        batch.drop_column("exchange_code")
        batch.drop_column("exchange_no")
        batch.drop_column("exchange_name")
        batch.drop_column("api_key_ciphertext")
        batch.drop_column("api_secret_ciphertext")
        batch.drop_column("api_key_hint")
        batch.drop_column("request_timeout_seconds")
        batch.drop_column("rate_limit_enabled")
        batch.drop_column("read_rate_limit")
        batch.drop_column("trade_rate_limit")
        batch.drop_column("public_rate_limit")
        batch.drop_column("rate_limit_period_seconds")
        batch.drop_column("max_retries")
        batch.drop_column("retry_backoff_seconds")
        batch.create_unique_constraint("uq_exchange_info_account", ["exchange", "account"])

    for table in _SCOPED_TABLES:
        _drop_index_if_exists(f"ix_{table}_exchange_id")
        _drop_index_if_exists(f"ix_{table}_account_id")
        with op.batch_alter_table(table) as batch:
            batch.drop_column("exchange_id")
            batch.drop_column("account_id")

    for table in _SCOPED_TABLES:
        with op.batch_alter_table(table) as batch:
            if table not in _ACCOUNT_ONLY_TABLES:
                batch.add_column(
                    sa.Column("exchange", sa.String(32), nullable=False, server_default="htx")
                )
            batch.add_column(
                sa.Column("account", sa.String(64), nullable=False, server_default="default")
            )

    op.drop_table("exchange_account")
    op.create_table(
        "exchange_api_key",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("exchange", sa.String(32), nullable=False),
        sa.Column("account", sa.String(64), nullable=False),
        sa.Column("api_key_ciphertext", sa.Text(), nullable=False, server_default=""),
        sa.Column("api_secret_ciphertext", sa.Text(), nullable=False, server_default=""),
        sa.Column("api_key_hint", sa.String(32), nullable=False, server_default=""),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exchange_api_key")),
        sa.UniqueConstraint("exchange", "account", name="uq_exchange_api_key_account"),
    )


__all__ = ["branch_labels", "depends_on", "down_revision", "revision"]
