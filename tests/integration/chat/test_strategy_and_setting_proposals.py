"""T10 策略双次风控预检提案与系统参数变更提案集成测试。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from astra_trade.backend.modules.agent.chat.engine.proposal_tools import (
    confirm_strategy_with_recheck,
    propose_setting_change,
    propose_strategy,
    propose_trading_control,
)
from astra_trade.backend.modules.agent.chat.service.action_service import (
    ActionStateError,
    ChatActionManager,
)
from astra_trade.common.contracts.strategy_draft import StrategyDraftDTO


@pytest.mark.asyncio
async def test_strategy_dual_risk_precheck_and_setting_proposals() -> None:
    """校验策略创建双次预检、强制 source='chat' 与 L2/L3/L4 参数分级。"""
    mgr = ChatActionManager()
    draft = StrategyDraftDTO(
        symbol="BTC-USDT",
        mode="DIRECT",
        direction="long",
        margin_amount=Decimal("200"),
        leverage=5,
        reason="突破前高",
    )
    checks = 0

    async def _precheck(_payload: object) -> dict[str, Any]:
        nonlocal checks
        checks += 1
        return {"allowed": True, "max_margin": "500"}

    created_payloads: list[dict[str, Any]] = []

    async def _create(_action_id: str, payload: object) -> dict[str, Any]:
        assert isinstance(payload, dict)
        created_payloads.append(dict(payload))
        return {"strategy_id": "st_chat_1"}

    act = await propose_strategy(
        mgr,
        draft,
        session_id="s1",
        account_id=1,
        trade_env="demo",
        precheck=_precheck,
    )
    assert checks == 1
    assert act.risk_level == "L3"
    assert act.payload["source"] == "chat"

    done = await confirm_strategy_with_recheck(
        mgr,
        act.action_id,
        payload_hash=act.payload_hash,
        current_account_id=1,
        current_trade_env="demo",
        precheck=_precheck,
        create_strategy=_create,
    )
    assert checks == 2
    assert done.status == "succeeded"
    assert created_payloads[0]["source"] == "chat"

    # 二次预检拒绝时必须失败且不创建策略
    act_fail = await propose_strategy(
        mgr,
        draft,
        session_id="s1",
        account_id=1,
        trade_env="demo",
        precheck=_precheck,
    )

    async def _deny_precheck(_p: object) -> dict[str, Any]:
        return {"allowed": False, "reason": "保证金不足"}

    failed = await confirm_strategy_with_recheck(
        mgr,
        act_fail.action_id,
        payload_hash=act_fail.payload_hash,
        current_account_id=1,
        current_trade_env="demo",
        precheck=_deny_precheck,
        create_strategy=_create,
    )
    assert failed.status == "failed"
    assert "保证金不足" in failed.error
    assert len(created_payloads) == 1

    # 参数提案：收紧 L2 / 放宽 L3 / L4 拒
    tighten = propose_setting_change(
        mgr,
        session_id="s1",
        config_key="risk.max_position_amount",
        old_value="2000",
        new_value="1000",
    )
    assert tighten.risk_level == "L2"
    loosen = propose_setting_change(
        mgr,
        session_id="s1",
        config_key="risk.max_position_amount",
        old_value="1000",
        new_value="3000",
    )
    assert loosen.risk_level == "L3"
    with pytest.raises(ActionStateError, match="L4"):
        propose_setting_change(
            mgr,
            session_id="s1",
            config_key="risk.stop_loss_enabled",
            old_value=True,
            new_value=False,
        )

    # 交易控制提案
    kill_act = propose_trading_control(
        mgr,
        session_id="s1",
        action_type="propose_kill_switch",
        payload={"reason": "紧急停止"},
        account_id=1,
    )
    assert kill_act.risk_level == "L2"
