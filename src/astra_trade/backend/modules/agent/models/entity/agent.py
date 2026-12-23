"""Agent 域持久化模型。"""

from __future__ import annotations

from sqlalchemy import BigInteger, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.backend.infra.db import Base
from astra_trade.common.utils.time import utc_now_ms


class AgentExecution(Base):
    """一次 Agent 运行记录。"""

    __tablename__ = "agent_execution"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    execution_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    model: Mapped[str] = mapped_column(String(64), default="")
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    prompt_hash: Mapped[str] = mapped_column(String(32), default="")
    prompt_versions_json: Mapped[str] = mapped_column(Text, default="[]")
    sentiment_refs_json: Mapped[str] = mapped_column(Text, default="[]")
    started_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    finished_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)


class AgentModelCall(Base):
    """一次实际模型调用，包含入参、结果与 Token 用量。"""

    __tablename__ = "agent_model_call"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    execution_id: Mapped[str] = mapped_column(String(64), index=True)
    # 调用发生时对应的交易所与账户（审计归属）。
    exchange_id: Mapped[int] = mapped_column(Integer, default=0)
    account_id: Mapped[int] = mapped_column(Integer, default=0)
    account_label: Mapped[str] = mapped_column(String(128), default="")
    model_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    model: Mapped[str] = mapped_column(String(128), default="")
    task: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(32), default="ok")
    request_json: Mapped[str] = mapped_column(Text, default="{}")
    response_text: Mapped[str] = mapped_column(Text, default="")
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, index=True)


class AgentDecision(Base):
    """AI 决策记录。"""

    __tablename__ = "agent_decision"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    decision_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    execution_id: Mapped[str] = mapped_column(String(64), index=True)
    # 决策发生时对应的交易所与账户（审计归属）。
    exchange_id: Mapped[int] = mapped_column(Integer, default=0)
    account_id: Mapped[int] = mapped_column(Integer, default=0)
    account_label: Mapped[str] = mapped_column(String(128), default="")
    # 产出该决策的模型（配置 ID 与模型名），便于按模型回溯决策。
    model_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    model: Mapped[str] = mapped_column(String(128), default="")
    strategy_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    symbol: Mapped[str] = mapped_column(String(64), index=True, default="")
    action: Mapped[str] = mapped_column(String(32), index=True)
    direction: Mapped[str] = mapped_column(String(16), default="")
    confidence: Mapped[str] = mapped_column(String(16), default="0")
    reason: Mapped[str] = mapped_column(Text, default="")
    decision_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, index=True)


class AgentToolCall(Base):
    """Agent 工具调用记录。"""

    __tablename__ = "agent_tool_call"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    execution_id: Mapped[str] = mapped_column(String(64), index=True)
    # 调用发生时对应的交易所与账户（审计归属）。
    exchange_id: Mapped[int] = mapped_column(Integer, default=0)
    account_id: Mapped[int] = mapped_column(Integer, default=0)
    account_label: Mapped[str] = mapped_column(String(128), default="")
    source: Mapped[str] = mapped_column(String(32), default="auto", index=True)
    session_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    tool_name: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), default="ok")
    arguments_json: Mapped[str] = mapped_column(Text, default="{}")
    result_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms, index=True)


class AgentPrompt(Base):
    """用户自定义的提示词片段覆盖。"""

    __tablename__ = "agent_prompt"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    content: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[str] = mapped_column(String(16), default="replace")
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)


__all__ = ["AgentDecision", "AgentExecution", "AgentModelCall", "AgentPrompt", "AgentToolCall"]
