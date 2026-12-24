"""B4 孤儿策略状态对账与 DirectStrategyEngine 手续费/盈亏汇总测试。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from astra_trade.backend.modules.trading.engine.direct.engine import DirectStrategyEngine
from astra_trade.backend.modules.trading.repository import StrategyRepository
from astra_trade.backend.modules.trading.service.strategy_reconcile import (
    reconcile_orphan_stopped_strategies,
)
from astra_trade.common.domain.strategy import (
    DirectConfig,
    StrategyDefinition,
    StrategyEventType,
    StrategyMode,
    StrategyStatus,
)
from astra_trade.common.domain.trading import FillSnapshot, OrderSide, PositionSide


@pytest.mark.asyncio
async def test_reconcile_orphan_stopped_strategies_is_idempotent(session_factory: Any) -> None:
    """dry-run 不落库；apply 补写不伪造字段的 position_closed 且二次运行幂等为空。"""
    repo = StrategyRepository(session_factory, account_id=1)
    strat = await repo.create(
        StrategyDefinition(
            strategy_id="str_orphan_test",
            name="孤儿测试",
            symbol="XRP-USDT",
            mode=StrategyMode.DIRECT,
            direct=DirectConfig(
                direction="long",
                amount=Decimal("100"),
                leverage=10,
                contract_size=Decimal("1"),
                min_volume=Decimal("1"),
            ),
            budget=Decimal("1000"),
            account_id=1,
        )
    )
    await repo.append_execution(
        strat.strategy_id,
        StrategyEventType.POSITION_OPENED,
        status="running",
        message="开仓",
    )
    await repo.update_status(strat.strategy_id, StrategyStatus.STOPPED)

    preview = await reconcile_orphan_stopped_strategies(session_factory, account_id=1, apply=False)
    assert len(preview) == 1
    assert preview[0]["strategy_id"] == strat.strategy_id
    assert preview[0]["backfilled"] is False
    assert preview[0]["payload"]["backfill_source"] == "unknown"
    assert preview[0]["payload"]["unattributable"] is True
    assert preview[0]["payload"]["exit_price"] is None
    assert preview[0]["payload"]["fee"] is None
    assert preview[0]["payload"]["realized_pnl"] is None

    applied = await reconcile_orphan_stopped_strategies(session_factory, account_id=1, apply=True)
    assert len(applied) == 1
    assert applied[0]["backfilled"] is True

    again = await reconcile_orphan_stopped_strategies(session_factory, account_id=1, apply=True)
    assert again == []

    events = await repo.list_executions(strat.strategy_id)
    assert events[0]["event_type"] == StrategyEventType.POSITION_CLOSED.value
    assert events[0]["payload"]["unattributable"] is True


@pytest.mark.asyncio
async def test_direct_engine_summarize_order_fills() -> None:
    """手续费与已实现盈亏应按 trade_fill 真实汇总；无记录返回 None。"""

    async def _fills(order_id: str) -> list[FillSnapshot]:
        if order_id == "ord_empty":
            return []
        return [
            FillSnapshot(
                exchange_trade_id="t1",
                exchange_order_id="e1",
                symbol="LINK-USDT",
                side=OrderSide.BUY,
                position_side=PositionSide.SHORT,
                price=Decimal("7.5"),
                volume=Decimal("100"),
                fee=Decimal("0.05"),
                fee_currency="USDT",
                realized_pnl=Decimal("2.50"),
                created_at_ms=1000,
            ),
            FillSnapshot(
                exchange_trade_id="t2",
                exchange_order_id="e1",
                symbol="LINK-USDT",
                side=OrderSide.BUY,
                position_side=PositionSide.SHORT,
                price=Decimal("7.5"),
                volume=Decimal("100"),
                fee=Decimal("0.07"),
                fee_currency="USDT",
                realized_pnl=Decimal("3.50"),
                created_at_ms=1001,
            ),
        ]

    engine = DirectStrategyEngine(
        repository=None,  # type: ignore[arg-type]
        trading=None,  # type: ignore[arg-type]
        risk=None,  # type: ignore[arg-type]
        market=None,  # type: ignore[arg-type]
        fill_lookup=_fills,
    )
    empty = await engine._summarize_order_fills("ord_empty")
    assert empty["fee"] is None
    assert empty["realized_pnl"] is None

    summary = await engine._summarize_order_fills("ord_1")
    assert summary["fee"] == "0.12"
    assert summary["fee_currency"] == "USDT"
    assert summary["realized_pnl"] == "6"
    assert summary["realized_pnl_net"] == "5.88"
