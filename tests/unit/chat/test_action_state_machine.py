"""T9 提案状态机：payload_hash 防篡改、账户切换失效、实盘短语与幂等执行。"""

from __future__ import annotations

import pytest

from astra_trade.backend.modules.agent.chat.service.action_service import (
    ActionStateError,
    ChatActionManager,
)


@pytest.mark.asyncio
async def test_action_state_machine_hash_account_and_idempotency() -> None:
    """覆盖正常执行、哈希篡改拦截、账户切换失效、实盘短语与 timeout->unknown 不自动重试。"""
    mgr = ChatActionManager()
    calls = 0

    async def _ok_exec(action_id: str, payload: object) -> dict[str, object]:
        nonlocal calls
        calls += 1
        return {"action_id": action_id, "ok": True, "payload": payload}

    # 外部工具禁止进入写提案白名单
    with pytest.raises(ActionStateError):
        mgr.propose(
            session_id="s1",
            action_type="propose_strategy",
            risk_level="L3",
            payload={"symbol": "BTC-USDT"},
            trust="mcp",
        )

    # 篡改 payload_hash 拒绝执行
    act = mgr.propose(
        session_id="s1",
        action_type="propose_strategy",
        risk_level="L3",
        payload={"symbol": "BTC-USDT", "margin": "100"},
        account_id=10,
        trade_env="live",
    )
    with pytest.raises(ActionStateError, match="payload_hash"):
        await mgr.confirm_and_execute(
            act.action_id,
            payload_hash="tampered",
            current_account_id=10,
            current_trade_env="live",
            expected_live_phrase="BTC-LIVE",
            confirm_phrase="BTC-LIVE",
            executor=_ok_exec,
        )

    # 实盘短语错误拒绝执行
    with pytest.raises(ActionStateError, match="确认短语"):
        await mgr.confirm_and_execute(
            act.action_id,
            payload_hash=act.payload_hash,
            current_account_id=10,
            current_trade_env="live",
            expected_live_phrase="BTC-LIVE",
            confirm_phrase="WRONG",
            executor=_ok_exec,
        )

    # 正常确认执行 + 幂等重放
    done = await mgr.confirm_and_execute(
        act.action_id,
        payload_hash=act.payload_hash,
        current_account_id=10,
        current_trade_env="live",
        expected_live_phrase="BTC-LIVE",
        confirm_phrase="BTC-LIVE",
        executor=_ok_exec,
    )
    assert done.status == "succeeded"
    assert calls == 1
    replayed = await mgr.confirm_and_execute(
        act.action_id,
        payload_hash=act.payload_hash,
        current_account_id=10,
        current_trade_env="live",
        executor=_ok_exec,
    )
    assert replayed.status == "succeeded"
    assert calls == 1

    # 切换账户自动失效
    act2 = mgr.propose(
        session_id="s1",
        action_type="propose_cancel_order",
        risk_level="L2",
        payload={"order_id": "ord_1"},
        account_id=10,
        trade_env="demo",
    )
    with pytest.raises(ActionStateError, match="账户已切换"):
        await mgr.confirm_and_execute(
            act2.action_id,
            payload_hash=act2.payload_hash,
            current_account_id=99,
            current_trade_env="demo",
            executor=_ok_exec,
        )
    assert act2.status == "expired"

    # 执行超时进入 unknown 后禁止自动重试
    async def _timeout_exec(_id: str, _p: object) -> dict[str, object]:
        raise TimeoutError("gateway timeout")

    act3 = mgr.propose(
        session_id="s1",
        action_type="propose_close_position",
        risk_level="L2",
        payload={"strategy_id": "st_1"},
        account_id=10,
        trade_env="demo",
    )
    res3 = await mgr.confirm_and_execute(
        act3.action_id,
        payload_hash=act3.payload_hash,
        current_account_id=10,
        current_trade_env="demo",
        executor=_timeout_exec,
    )
    assert res3.status == "unknown"
    with pytest.raises(ActionStateError, match="unknown"):
        await mgr.confirm_and_execute(
            act3.action_id,
            payload_hash=act3.payload_hash,
            current_account_id=10,
            current_trade_env="demo",
            executor=_ok_exec,
        )
