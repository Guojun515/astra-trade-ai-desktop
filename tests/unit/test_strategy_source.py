"""策略创建来源与创建幂等持久化测试。"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.trading.repository.strategy_repository import StrategyRepository
from astra_trade.common.domain.risk import TakeProfitMode
from astra_trade.common.domain.strategy import (
    DirectConfig,
    StrategyDefinition,
    StrategyMode,
    StrategySource,
    StrategyValidationError,
)


def manual_strategy(strategy_id: str = "str_manual") -> StrategyDefinition:
    """构造默认人工来源的策略。"""
    return StrategyDefinition(
        strategy_id=strategy_id,
        name="人工策略",
        symbol="BTC-USDT",
        mode=StrategyMode.DIRECT,
        direct=DirectConfig(),
    )


async def test_strategy_source_defaults_to_manual(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """历史与人工创建策略默认来源为 MANUAL。"""
    repository = StrategyRepository(session_factory)

    created = await repository.create(manual_strategy())
    loaded = await repository.get(created.strategy_id)

    assert loaded is not None
    assert loaded.source is StrategySource.MANUAL
    assert loaded.source_execution_id is None
    assert loaded.source_decision_id is None


async def test_agent_source_requires_provenance() -> None:
    """Agent 策略必须关联运行与决策，缺少时拒绝创建。"""
    with pytest.raises(StrategyValidationError, match="运行 ID"):
        StrategyDefinition(
            strategy_id="str_agent",
            name="Agent 策略",
            symbol="BTC-USDT",
            mode=StrategyMode.DIRECT,
            direct=DirectConfig(),
            source=StrategySource.AGENT,
        )


async def test_agent_source_rejects_disabled_take_profit() -> None:
    """Agent 策略必须启用止盈模式，不能落在 NONE。"""
    with pytest.raises(StrategyValidationError, match="止盈"):
        StrategyDefinition(
            strategy_id="str_agent",
            name="Agent 策略",
            symbol="BTC-USDT",
            mode=StrategyMode.DIRECT,
            direct=DirectConfig(),
            source=StrategySource.AGENT,
            source_execution_id="run_1",
            source_decision_id="decision_1",
        )


async def test_agent_source_is_persisted_and_immutable(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """来源与追溯 ID 可读取，但普通配置更新不能修改。"""
    repository = StrategyRepository(session_factory)
    strategy = replace(
        manual_strategy("str_agent"),
        direct=DirectConfig(
            take_profit_mode=TakeProfitMode.MANUAL,
            take_profit_distance=Decimal("20"),
        ),
        source=StrategySource.AGENT,
        source_execution_id="run_1",
        source_decision_id="decision_1",
    )
    await repository.create(strategy)

    updated = await repository.update_config(strategy.strategy_id, name="新名称")
    loaded = await repository.get(strategy.strategy_id)

    assert updated.name == "新名称"
    assert loaded is not None
    assert loaded.source is StrategySource.AGENT
    assert loaded.source_execution_id == "run_1"
    assert loaded.source_decision_id == "decision_1"


async def test_idempotent_create_returns_existing_strategy(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """相同幂等键重复创建只保留一条策略及一条创建事件。"""
    repository = StrategyRepository(session_factory)
    first = replace(manual_strategy("str_first"), idempotency_key="agent_create_run_1")
    retry = replace(manual_strategy("str_retry"), idempotency_key="agent_create_run_1")

    created = await repository.create(first)
    duplicate = await repository.create(retry)

    assert duplicate.strategy_id == created.strategy_id
    assert len(await repository.list_strategies()) == 1
    events = await repository.list_executions(created.strategy_id)
    assert [event["event_type"] for event in events] == ["created"]
