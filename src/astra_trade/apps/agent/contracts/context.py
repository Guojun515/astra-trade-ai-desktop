"""传给 Agent 的只读上下文。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AgentContext(BaseModel):
    """传给 Agent 的只读上下文摘要。"""

    model_config = ConfigDict(extra="forbid")

    symbols: list[str] = Field(default_factory=list)
    trade_mode: Literal["DIRECT", "GRID", "AUTO"] = "AUTO"
    allowed_actions: list[str] = Field(default_factory=list)
    market: dict[str, object] = Field(default_factory=dict)
    positions: list[dict[str, object]] = Field(default_factory=list)
    strategies: list[dict[str, object]] = Field(default_factory=list)
    risk: dict[str, object] = Field(default_factory=dict)
    # 平仓后的反向研判信息；为空表示常规分析轮次。
    reverse_probe: dict[str, object] = Field(default_factory=dict)
    # 可插拔能力模块注入的扩展上下文分段（如 sentiment）。
    sections: dict[str, object] = Field(default_factory=dict)
    # 本轮触发元信息（reason / symbols / event_ids 等）。
    trigger: dict[str, object] = Field(default_factory=dict)
    # 规则引擎与 12 项硬闸门预筛后的候选信号（仅 setup_candidate 复核轮次注入）。
    candidate: dict[str, object] | None = None


__all__ = ["AgentContext"]
