"""signal_outcome.realized_r 自动回填单元测试。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from astra_trade.backend.modules.agent.auto.job.outcome_tracker import (
    OutcomeTracker,
    compute_signal_realized_r,
)


def test_compute_signal_realized_r_net_of_fee_and_skips_open() -> None:
    """未平仓策略返回 None；已平仓按净盈亏 / 初始总风险精确计算 realized_r。"""
    sig = {"signal_id": "sig_1", "suggested_entry": "7.6733", "stop_price": "7.74499316"}
    # 未平仓不回填
    assert (
        compute_signal_realized_r(
            sig,
            {
                "status": "running",
                "entry_price": "7.6733",
                "stop_loss_price": "7.74499316",
                "contract_size": "0.1",
                "close_volume": "460",
                "net_pnl": "-3.93352256",
            },
        )
        is None
    )
    # 已平仓：risk = 0.07169316 * 0.1 * 460 = 3.29788536
    # net_pnl = -3.93352256 -> realized_r = -1.1927
    r_val = compute_signal_realized_r(
        sig,
        {
            "status": "stopped",
            "entry_price": "7.6733",
            "stop_loss_price": "7.74499316",
            "contract_size": "0.1",
            "close_volume": "460",
            "net_pnl": "-3.93352256",
        },
    )
    assert r_val == Decimal("-1.1927")


@pytest.mark.asyncio
async def test_outcome_tracker_backfill_realized_r_calls_repo() -> None:
    """OutcomeTracker.backfill_realized_r 自动批量回填已平仓信号真实 realized_r。"""
    saved: list[tuple[str, Decimal]] = []

    class _FakeRepo:
        async def list_signals_needing_realized_r(
            self, *, limit: int = 200
        ) -> list[dict[str, Any]]:
            return [
                {
                    "signal_id": "sig_closed",
                    "strategy_id": "str_closed",
                    "suggested_entry": "100",
                    "stop_price": "95",
                },
                {
                    "signal_id": "sig_open",
                    "strategy_id": "str_open",
                    "suggested_entry": "100",
                    "stop_price": "95",
                },
            ]

        async def set_realized_r(self, signal_id: str, realized_r: Decimal) -> int:
            saved.append((signal_id, realized_r))
            return 2

    class _FakeService:
        async def list_strategy_realized_metrics(
            self, strategy_ids: list[str]
        ) -> dict[str, dict[str, Any]]:
            assert strategy_ids == ["str_closed", "str_open"]
            return {
                "str_closed": {
                    "status": "stopped",
                    "entry_price": "100",
                    "stop_loss_price": "95",
                    "contract_size": "1",
                    "close_volume": "2",
                    "net_pnl": "15",
                },
                "str_open": {
                    "status": "running",
                    "entry_price": "100",
                    "stop_loss_price": "95",
                    "contract_size": "1",
                    "close_volume": "0",
                    "net_pnl": "0",
                },
            }

    tracker = OutcomeTracker(_FakeRepo(), _FakeService())  # type: ignore[arg-type]
    updated = await tracker.backfill_realized_r()
    assert updated == 2
    assert saved == [("sig_closed", Decimal("1.5000"))]
