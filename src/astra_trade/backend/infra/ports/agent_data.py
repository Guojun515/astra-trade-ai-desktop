"""Agent 数据行为端口：跨模块共享的只读查询与状态回写协议。

交易模块位于 Agent 之下层，不能直接依赖 ``modules/agent``；这里定义行为端口，
由 ``modules/agent`` 提供实现（Agent 仓储），并在 ``backend/bootstrap.py`` 注入。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol


class AgentDecisionLookup(Protocol):
    """AI 决策只读查询端口。"""

    async def latest_decision(
        self,
        *,
        strategy_id: str,
        symbol: str,
        fallback_by_symbol: bool = False,
    ) -> dict[str, Any] | None:
        """查询归属指定策略的最新一条 AI 决策（默认不跨策略按交易对回退）。"""
        ...

    async def list_strategy_decisions(
        self,
        *,
        strategy_id: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """按时间倒序读取归属指定策略的多轮 AI 决策。"""
        ...


class SignalStatusUpdater(Protocol):
    """信号状态回写端口（策略成交/平仓后同步 Agent 侧流水）。"""

    async def transition_status(
        self,
        signal_id: str,
        *,
        new_status: str,
        expected_statuses: Sequence[str] | None = None,
        reject_code: str | None = None,
    ) -> bool:
        """按预期前置状态原子迁移信号状态。"""
        ...

    async def close_signals_for_strategy(
        self,
        strategy_id: str,
        *,
        new_status: str = "closed",
    ) -> int:
        """策略停止或平仓后，将关联的在途信号统一收口为指定状态。"""
        ...


__all__ = ["AgentDecisionLookup", "SignalStatusUpdater"]
