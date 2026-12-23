"""T9 预算与频率限制器单元测试。"""

from __future__ import annotations

import pytest

from astra_trade.backend.modules.agent.chat.service.permission_service import (
    BudgetExceededError,
    ChatLimits,
    ChatRateAndBudgetGuard,
)


def test_budget_and_l3_rate_limits() -> None:
    """验证单轮工具调用上限、每小时 L3 频次上限与 Token 预算提醒。"""
    guard = ChatRateAndBudgetGuard(
        ChatLimits(
            daily_token_budget=100,
            session_token_budget=50,
            max_tool_calls_per_turn=2,
            max_l3_per_hour=2,
        )
    )
    guard.check_tool_calls(1)
    with pytest.raises(BudgetExceededError):
        guard.check_tool_calls(2)

    guard.record_l3("s1", now_ms=1000)
    guard.record_l3("s1", now_ms=2000)
    with pytest.raises(BudgetExceededError):
        guard.check_l3_rate("s1", now_ms=3000)
    # 超过 1 小时窗口后恢复可用
    guard.check_l3_rate("s1", now_ms=3000 + 3600 * 1000)

    guard.add_daily_tokens("2026-12-23", 120)
    warnings = guard.check_token_budget(day_key="2026-12-23", session_tokens_used=60)
    assert len(warnings) == 2
