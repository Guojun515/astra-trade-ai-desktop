"""Skill 包、外部工具源与工具授权 ORM 实体（P2 T15 / T16）。"""

from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.backend.infra.db import Base
from astra_trade.common.utils.time import utc_now_ms


class SkillPackage(Base):
    """已安装的声明式 ``SKILL.md`` 包记录。"""

    __tablename__ = "skill_package"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    skill_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    version: Mapped[str] = mapped_column(String(32), default="1.0.0")
    description: Mapped[str] = mapped_column(Text, default="")
    source_path: Mapped[str] = mapped_column(Text, default="")
    sha256: Mapped[str] = mapped_column(String(64), default="")
    max_risk_level: Mapped[str] = mapped_column(String(8), default="L1")
    allowed_tools_json: Mapped[str] = mapped_column(Text, default="[]")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    installed_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)


class ToolSource(Base):
    """外部工具源登记表（MCP / 可选 HTTP 等，凭证 Fernet 加密存储）。"""

    __tablename__ = "tool_source"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(32), default="mcp")
    transport: Mapped[str] = mapped_column(String(32), default="stdio")
    endpoint: Mapped[str] = mapped_column(Text, default="")
    command_json: Mapped[str] = mapped_column(Text, default="[]")
    env_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    headers_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    enabled_for_json: Mapped[str] = mapped_column(Text, default='["chat"]')
    trust: Mapped[str] = mapped_column(String(16), default="external")
    description_hash: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(32), default="idle")
    last_error: Mapped[str] = mapped_column(Text, default="")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)


class ToolGrant(Base):
    """统一工具授权表（同时承载内置工具启停与外部工具 ``allow/ask/deny``）。"""

    __tablename__ = "tool_grant"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    grant_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    source_key: Mapped[str] = mapped_column(String(128), index=True)
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_name: Mapped[str] = mapped_column(String(192))
    policy: Mapped[str] = mapped_column(String(16), default="ask")
    enabled_for_json: Mapped[str] = mapped_column(Text, default='["chat"]')
    description_hash: Mapped[str] = mapped_column(String(64), default="")
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)

    __table_args__ = (
        UniqueConstraint("source_key", "tool_name", name="uq_tool_grant_source_tool"),
    )


__all__ = ["SkillPackage", "ToolGrant", "ToolSource"]
