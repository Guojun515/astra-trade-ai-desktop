"""Phase 11：多模型、多交易所账户与账户维度。

Revision ID: d4a8c2e61f70
Revises: b3e5f7a91c20
Create Date: 2026-12-08 12:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "d4a8c2e61f70"
down_revision: Union[str, Sequence[str], None] = "b3e5f7a91c20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DECIMAL = sa.Numeric(precision=38, scale=18)


def upgrade() -> None:
    """创建 AI/交易所配置表，并给交易与风控表增加 account 维度。"""
    op.create_table(
        "ai_provider",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("provider_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("provider_type", sa.String(length=32), nullable=False),
        sa.Column("base_url", sa.String(length=512), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("api_key_ciphertext", sa.Text(), nullable=True),
        sa.Column("api_key_hint", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("timeout_seconds", DECIMAL, nullable=False),
        sa.Column("max_tokens", sa.Integer(), nullable=False),
        sa.Column("temperature", DECIMAL, nullable=False),
        sa.Column("extra_json", sa.Text(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_provider")),
        sa.UniqueConstraint("provider_id", name=op.f("uq_ai_provider_provider_id")),
    )
    op.create_index(op.f("ix_ai_provider_provider_id"), "ai_provider", ["provider_id"], unique=True)
    op.create_index(op.f("ix_ai_provider_provider_type"), "ai_provider", ["provider_type"])

    op.create_table(
        "agent_config",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("provider_id", sa.String(length=64), nullable=True),
        sa.Column("interval_seconds", DECIMAL, nullable=False),
        sa.Column("symbols_json", sa.Text(), nullable=False),
        sa.Column("max_tool_calls", sa.Integer(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_config")),
        sa.UniqueConstraint("id", name="uq_agent_config_singleton"),
    )

    op.create_table(
        "exchange_info",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("account", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("rest_host", sa.String(length=512), nullable=False),
        sa.Column("ws_public_url", sa.String(length=512), nullable=False),
        sa.Column("ws_private_url", sa.String(length=512), nullable=False),
        sa.Column("margin_mode", sa.String(length=16), nullable=False),
        sa.Column("position_mode", sa.String(length=16), nullable=False),
        sa.Column("demo", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("trading_enabled", sa.Boolean(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("extra_json", sa.Text(), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exchange_info")),
        sa.UniqueConstraint("exchange", "account", name="uq_exchange_info_account"),
    )
    op.create_index(op.f("ix_exchange_info_exchange"), "exchange_info", ["exchange"])
    op.create_index(op.f("ix_exchange_info_account"), "exchange_info", ["account"])

    op.create_table(
        "exchange_api_key",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("account", sa.String(length=64), nullable=False),
        sa.Column("api_key_ciphertext", sa.Text(), nullable=False),
        sa.Column("api_secret_ciphertext", sa.Text(), nullable=False),
        sa.Column("api_key_hint", sa.String(length=32), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exchange_api_key")),
        sa.UniqueConstraint("exchange", "account", name="uq_exchange_api_key_account"),
    )
    op.create_index(op.f("ix_exchange_api_key_exchange"), "exchange_api_key", ["exchange"])
    op.create_index(op.f("ix_exchange_api_key_account"), "exchange_api_key", ["account"])

    # 交易/风控表增加 account 维度。
    for table in (
        "trade_order",
        "trade_fill",
        "trade_position",
        "trade_account_snapshot",
        "trade_event",
        "risk_record",
    ):
        with op.batch_alter_table(table) as batch:
            batch.add_column(
                sa.Column(
                    "account",
                    sa.String(length=64),
                    nullable=False,
                    server_default="default",
                )
            )
        op.create_index(op.f(f"ix_{table}_account"), table, ["account"])

    with op.batch_alter_table("trade_position") as batch:
        batch.drop_constraint("uq_trade_position_key", type_="unique")
        batch.create_unique_constraint(
            "uq_trade_position_key",
            ["exchange", "account", "symbol", "position_side", "margin_mode"],
        )

    with op.batch_alter_table("risk_config") as batch:
        batch.add_column(
            sa.Column(
                "account",
                sa.String(length=64),
                nullable=False,
                server_default="default",
            )
        )
        batch.drop_constraint("uq_risk_config_exchange", type_="unique")
        batch.create_unique_constraint(
            "uq_risk_config_exchange_account", ["exchange", "account"]
        )
    op.create_index(op.f("ix_risk_config_account"), "risk_config", ["account"])


def downgrade() -> None:
    """回退 Phase 11 表与 account 维度。"""
    with op.batch_alter_table("risk_config") as batch:
        batch.drop_constraint("uq_risk_config_exchange_account", type_="unique")
        batch.create_unique_constraint("uq_risk_config_exchange", ["exchange"])
        batch.drop_column("account")

    with op.batch_alter_table("trade_position") as batch:
        batch.drop_constraint("uq_trade_position_key", type_="unique")
        batch.create_unique_constraint(
            "uq_trade_position_key",
            ["exchange", "symbol", "position_side", "margin_mode"],
        )

    for table in (
        "trade_event",
        "trade_account_snapshot",
        "trade_position",
        "trade_fill",
        "trade_order",
        "risk_record",
    ):
        op.drop_index(op.f(f"ix_{table}_account"), table_name=table)
        with op.batch_alter_table(table) as batch:
            batch.drop_column("account")

    op.drop_table("exchange_api_key")
    op.drop_table("exchange_info")
    op.drop_table("agent_config")
    op.drop_table("ai_provider")


__all__ = ["branch_labels", "depends_on", "down_revision", "revision"]
