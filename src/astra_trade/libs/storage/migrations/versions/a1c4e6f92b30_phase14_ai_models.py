"""Phase 14：供应商下的多模型与任务模型绑定。

把 ``ai_provider.model`` 下移为 ``ai_model`` 子表，一个供应商可以提供多个模型；
新增 ``ai_task_binding``，让行情分析、策略决策、工具调用三类任务可以绑定不同模型。
历史 Provider 的模型会迁移为该供应商下的一个模型，并成为默认模型，
三类任务全部绑定到它，行为与迁移前保持一致。

Revision ID: a1c4e6f92b30
Revises: f3d8b21c60ae
Create Date: 2026-12-09 16:00:00.000000
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "a1c4e6f92b30"
down_revision: Union[str, Sequence[str], None] = "f3d8b21c60ae"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DECIMAL = sa.Numeric(precision=38, scale=18)

# 与 astra_trade.apps.agent.config.models.AI_TASKS 保持一致；迁移不依赖应用代码。
_TASKS = ("market_analysis", "strategy_decision", "tool_call")


def _now_ms() -> int:
    """当前 UTC 毫秒时间戳。"""
    return int(time.time() * 1000)


def _drop_index_if_exists(name: str) -> None:
    """SQLite 安全的索引删除。"""
    op.execute(sa.text(f"DROP INDEX IF EXISTS {name}"))


def upgrade() -> None:
    """升级到供应商 + 模型 + 任务绑定三级结构。"""
    bind = op.get_bind()
    now_ms = _now_ms()

    # ------------------------------------------------------------------
    # 1) 模型表与任务绑定表。
    # ------------------------------------------------------------------
    op.create_table(
        "ai_model",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("model_id", sa.String(length=64), nullable=False),
        sa.Column("provider_id", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("max_tokens", sa.Integer(), nullable=False, server_default="2048"),
        sa.Column("temperature", DECIMAL, nullable=False, server_default="0.2"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("extra_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_model")),
        sa.UniqueConstraint("model_id", name=op.f("uq_ai_model_model_id")),
        sa.UniqueConstraint("provider_id", "model_name", name="uq_ai_model_provider_name"),
    )
    op.create_index(op.f("ix_ai_model_model_id"), "ai_model", ["model_id"], unique=True)
    op.create_index(op.f("ix_ai_model_provider_id"), "ai_model", ["provider_id"])

    op.create_table(
        "ai_task_binding",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("task", sa.String(length=32), nullable=False),
        sa.Column("model_id", sa.String(length=64), nullable=False),
        sa.Column("updated_at_ms", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_task_binding")),
        sa.UniqueConstraint("task", name=op.f("uq_ai_task_binding_task")),
    )
    op.create_index(op.f("ix_ai_task_binding_task"), "ai_task_binding", ["task"], unique=True)
    op.create_index(op.f("ix_ai_task_binding_model_id"), "ai_task_binding", ["model_id"])

    # ------------------------------------------------------------------
    # 2) 数据迁移：Provider 的模型列 → 该供应商下的一个模型。
    # ------------------------------------------------------------------
    provider_rows = bind.execute(
        sa.text(
            "SELECT provider_id, model, max_tokens, temperature, enabled, is_default"
            " FROM ai_provider ORDER BY id"
        )
    ).fetchall()

    migrated: list[dict[str, Any]] = []
    for row in provider_rows:
        model_name = str(row[1] or "").strip()
        if not model_name:
            continue
        migrated.append(
            {
                "model_id": f"model_{uuid.uuid4().hex}",
                "provider_id": str(row[0]),
                "model_name": model_name,
                "max_tokens": int(row[2] or 2048),
                "temperature": row[3] if row[3] is not None else "0.2",
                "enabled": 1 if row[4] else 0,
                "provider_is_default": bool(row[5]),
            }
        )

    default_model_id = ""
    if migrated:
        preferred = next(
            (item for item in migrated if item["provider_is_default"]),
            next((item for item in migrated if item["enabled"]), migrated[0]),
        )
        default_model_id = str(preferred["model_id"])
        for item in migrated:
            bind.execute(
                sa.text(
                    "INSERT INTO ai_model (model_id, provider_id, model_name, display_name,"
                    " max_tokens, temperature, enabled, is_default, extra_json,"
                    " created_at_ms, updated_at_ms)"
                    " VALUES (:model_id, :provider_id, :model_name, '', :max_tokens,"
                    " :temperature, :enabled, :is_default, '{}', :now, :now)"
                ),
                {
                    "model_id": item["model_id"],
                    "provider_id": item["provider_id"],
                    "model_name": item["model_name"],
                    "max_tokens": item["max_tokens"],
                    "temperature": item["temperature"],
                    "enabled": item["enabled"],
                    "is_default": 1 if item["model_id"] == default_model_id else 0,
                    "now": now_ms,
                },
            )
        for task in _TASKS:
            bind.execute(
                sa.text(
                    "INSERT INTO ai_task_binding (task, model_id, updated_at_ms)"
                    " VALUES (:task, :model_id, :now)"
                ),
                {"task": task, "model_id": default_model_id, "now": now_ms},
            )

    # ------------------------------------------------------------------
    # 3) 下线 Provider 的模型参数列与 Agent 配置的 Provider 引用。
    # ------------------------------------------------------------------
    with op.batch_alter_table("ai_provider") as batch:
        batch.drop_column("model")
        batch.drop_column("max_tokens")
        batch.drop_column("temperature")
        batch.drop_column("is_default")

    with op.batch_alter_table("agent_config") as batch:
        batch.drop_column("provider_id")


def downgrade() -> None:
    """回退到单 Provider 单模型结构。

    Warning:
        该回退只恢复结构，多余的模型与任务绑定数据会被丢弃。
    """
    with op.batch_alter_table("agent_config") as batch:
        batch.add_column(sa.Column("provider_id", sa.String(length=64), nullable=True))

    with op.batch_alter_table("ai_provider") as batch:
        batch.add_column(
            sa.Column("model", sa.String(length=128), nullable=False, server_default="")
        )
        batch.add_column(
            sa.Column("max_tokens", sa.Integer(), nullable=False, server_default="2048")
        )
        batch.add_column(sa.Column("temperature", DECIMAL, nullable=False, server_default="0.2"))
        batch.add_column(
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("0"))
        )

    # 把默认模型回填到所属 Provider，尽量还原迁移前的配置。
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT provider_id, model_name, max_tokens, temperature, enabled, is_default"
            " FROM ai_model ORDER BY is_default DESC, id"
        )
    ).fetchall()
    seen: set[str] = set()
    for row in rows:
        provider_id = str(row[0])
        if provider_id in seen:
            continue
        seen.add(provider_id)
        bind.execute(
            sa.text(
                "UPDATE ai_provider SET model = :model, max_tokens = :max_tokens,"
                " temperature = :temperature, is_default = :is_default"
                " WHERE provider_id = :provider_id"
            ),
            {
                "model": str(row[1] or ""),
                "max_tokens": int(row[2] or 2048),
                "temperature": row[3] if row[3] is not None else "0.2",
                "is_default": 1 if row[5] else 0,
                "provider_id": provider_id,
            },
        )

    _drop_index_if_exists("ix_ai_task_binding_model_id")
    _drop_index_if_exists("ix_ai_task_binding_task")
    op.drop_table("ai_task_binding")
    _drop_index_if_exists("ix_ai_model_provider_id")
    _drop_index_if_exists("ix_ai_model_model_id")
    op.drop_table("ai_model")


__all__ = ["branch_labels", "depends_on", "down_revision", "revision"]
