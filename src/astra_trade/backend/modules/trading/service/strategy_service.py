"""策略写操作服务：风控预检 + 落库 + 迁移。

交易模块的业务规则集中在 ``service/`` 层；Agent 工具层只做薄包装调用本服务。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from astra_trade.common.domain.strategy import StrategyValidationError


class StrategyCommandBackend(Protocol):
    """策略写操作协议（由 ``TradingAccountService`` 实现）。"""

    async def check_strategy_risk(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """预检策略计划，不创建策略或下单。"""
        ...

    async def create_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """创建策略。"""
        ...

    async def edit_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """编辑未启动策略。"""
        ...

    async def migrate_strategy(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """迁移未成交限价挂单策略。"""
        ...


async def create_strategy(
    backend: StrategyCommandBackend,
    params: Mapping[str, Any],
) -> dict[str, Any]:
    """预检通过后创建策略。

    Args:
        backend: 策略写操作后端。
        params: 策略参数。

    Returns:
        新建策略的快照。

    Raises:
        StrategyValidationError: 风控预检未通过。
    """
    preflight = await backend.check_strategy_risk(params)
    if not preflight.get("approved"):
        reason = preflight.get("reason") or "未知原因"
        retry = preflight.get("retry_after_ms")
        hint = f"；建议 {retry}ms 后重试" if retry else ""
        raise StrategyValidationError(f"策略风控预检拒绝: {reason}{hint}")
    merged = dict(params)
    adjusted = preflight.get("adjusted")
    if isinstance(adjusted, Mapping):
        # 预检已把超限金额降到单笔上限，创建时必须用降额后的参数。
        merged.update(adjusted)
    return await backend.create_strategy(merged)


async def edit_strategy(
    backend: StrategyCommandBackend,
    params: Mapping[str, Any],
) -> dict[str, Any]:
    """编辑未启动策略。

    Args:
        backend: 策略写操作后端。
        params: 含 ``strategy_id`` 的策略参数。

    Returns:
        编辑后的策略快照。
    """
    return await backend.edit_strategy(params)


async def migrate_strategy(
    backend: StrategyCommandBackend,
    params: Mapping[str, Any],
) -> dict[str, Any]:
    """迁移未成交限价挂单策略：撤销旧挂单并按新信号改价重挂。

    Args:
        backend: 策略写操作后端。
        params: 含 ``strategy_id`` 的迁移参数。

    Returns:
        迁移后的策略快照。
    """
    return await backend.migrate_strategy(params)


__all__ = [
    "StrategyCommandBackend",
    "create_strategy",
    "edit_strategy",
    "migrate_strategy",
]
