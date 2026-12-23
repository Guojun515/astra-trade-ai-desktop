"""T17 机会参数 What-if 历史回放单元测试。"""

from __future__ import annotations

from astra_trade.backend.modules.agent.chat.engine.what_if import simulate_setup_change


def test_simulate_setup_change_recalculates_expectancy() -> None:
    """验证提高最低评分门槛后过滤低分亏损单并提升平均净期望 R。"""
    signals = [
        {"score": 55, "net_rr": 2.1, "net_r": -1.0, "failed_gates": []},
        {"score": 65, "net_rr": 2.2, "net_r": -0.5, "failed_gates": ["volume"]},
        {"score": 80, "net_rr": 2.8, "net_r": 2.5, "failed_gates": []},
        {"score": 90, "net_rr": 3.0, "net_r": 3.0, "failed_gates": []},
    ]
    res = simulate_setup_change(
        signals,
        current_min_score=60,
        new_min_score=75,
        current_enabled_gates=[],
        new_enabled_gates=["volume"],
    )
    assert res["baseline"]["count"] == 3
    assert res["candidate"]["count"] == 2
    assert res["candidate"]["win_rate"] == 1.0
    assert res["delta"]["avg_net_r"] > 0
