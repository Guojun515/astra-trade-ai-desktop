"""AI Provider、模型、任务绑定与 Agent 配置持久化模型。"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.backend.infra.db import Base
from astra_trade.common.utils.time import utc_now_ms

DECIMAL_TYPE = Numeric(38, 18)


class AIProvider(Base):
    """一个模型服务供应商，只保存连接信息与凭证。

    ``provider_type`` 允许 deepseek、openai_compatible、anthropic、custom 等，
    不为 DeepSeek 写死。API Key 只保存密文。具体模型由 :class:`AIModel` 维护，
    一个供应商可以提供多个模型。
    """

    __tablename__ = "ai_provider"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    provider_type: Mapped[str] = mapped_column(String(32), index=True, default="openai_compatible")
    base_url: Mapped[str] = mapped_column(String(512), default="")
    api_key_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    api_key_hint: Mapped[str] = mapped_column(String(32), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    timeout_seconds: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("30"))
    extra_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)


class AIModel(Base):
    """供应商下的一个具体模型。

    采样参数随模型走：同一个供应商的不同模型可以有不同的 ``max_tokens``
    与 ``temperature``。``is_default`` 全局唯一，作为任务未绑定模型时的兜底。
    """

    __tablename__ = "ai_model"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    provider_id: Mapped[str] = mapped_column(String(64), index=True)
    model_name: Mapped[str] = mapped_column(String(128))
    display_name: Mapped[str] = mapped_column(String(128), default="")
    max_tokens: Mapped[int] = mapped_column(Integer, default=4096)
    temperature: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("0.2"))
    supports_tools: Mapped[bool] = mapped_column(Boolean, default=True)
    supports_vision: Mapped[bool] = mapped_column(Boolean, default=False)
    supports_stream: Mapped[bool] = mapped_column(Boolean, default=True)
    context_window: Mapped[int] = mapped_column(Integer, default=65536)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    extra_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)

    __table_args__ = (
        UniqueConstraint("provider_id", "model_name", name="uq_ai_model_provider_name"),
    )


class AITaskBinding(Base):
    """任务 → 模型的显式绑定。

    一个任务最多绑定一个模型；未绑定的任务在运行时回退到默认模型。
    """

    __tablename__ = "ai_task_binding"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    model_id: Mapped[str] = mapped_column(String(64), index=True)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)


class AgentConfig(Base):
    """Agent 全局配置，固定使用 id=1 的单例行。"""

    __tablename__ = "agent_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    interval_seconds: Mapped[Decimal] = mapped_column(DECIMAL_TYPE, default=Decimal("300"))
    symbols_json: Mapped[str] = mapped_column(Text, default='["BTC-USDT","ETH-USDT"]')
    trade_mode: Mapped[str] = mapped_column(String(16), default="AUTO")
    max_tool_calls: Mapped[int] = mapped_column(Integer, default=8)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, onupdate=utc_now_ms)

    __table_args__ = (UniqueConstraint("id", name="uq_agent_config_singleton"),)


__all__ = ["AIModel", "AIProvider", "AITaskBinding", "AgentConfig"]
