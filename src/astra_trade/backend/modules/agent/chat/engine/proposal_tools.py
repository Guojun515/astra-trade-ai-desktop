"""对话写操作提案构造与双次风控预检执行器（纯编排层，经回调直调服务）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from astra_trade.backend.modules.agent.chat.common import L4_BLOCKED_SETTING_KEYS
from astra_trade.backend.modules.agent.chat.service import (
    ActionRecord,
    ActionStateError,
    ChatActionManager,
    RiskLevelCode,
)
from astra_trade.backend.modules.system.service import validate_and_classify_setting
from astra_trade.common.contracts.strategy_draft import StrategyDraftDTO

RiskPrecheckFn = Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]]
ApplySettingFn = Callable[[str, Any, str], Awaitable[dict[str, Any]]]
TradingActionFn = Callable[[str, Mapping[str, Any]], Awaitable[dict[str, Any]]]


async def propose_strategy(
    manager: ChatActionManager,
    draft: StrategyDraftDTO,
    *,
    session_id: str,
    account_id: int,
    exchange_id: int = 0,
    trade_env: str = "demo",
    precheck: RiskPrecheckFn,
    external_context: bool = False,
) -> ActionRecord:
    """生成策略提案并执行**首次**风控预检（强制 ``source='chat'``）。"""
    payload = draft.model_dump(mode="json")
    payload["source"] = "chat"
    check = await precheck(payload)
    if not check.get("allowed", False):
        raise ActionStateError(f"策略风控预检未通过: {check.get('reason') or '拒绝'}")
    return manager.propose(
        session_id=session_id,
        action_type="propose_strategy",
        risk_level="L3",
        payload=payload,
        preview={"risk_check": check, "direction": draft.direction, "mode": draft.mode},
        exchange_id=exchange_id,
        account_id=account_id,
        trade_env=trade_env,
        reason=draft.reason,
        external_context=external_context,
    )


async def confirm_strategy_with_recheck(
    manager: ChatActionManager,
    action_id: str,
    *,
    payload_hash: str,
    current_account_id: int,
    current_trade_env: str,
    precheck: RiskPrecheckFn,
    create_strategy: TradingActionFn,
    expected_live_phrase: str = "",
    confirm_phrase: str = "",
) -> ActionRecord:
    """确认策略提案时执行**第二次**风控预检，通过后幂等创建策略。"""

    async def _exec(act_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        recheck = await precheck(payload)
        if not recheck.get("allowed", False):
            raise ActionStateError(f"确认后二次风控预检未通过: {recheck.get('reason') or '拒绝'}")
        return await create_strategy(act_id, {**payload, "source": "chat"})

    return await manager.confirm_and_execute(
        action_id,
        payload_hash=payload_hash,
        current_account_id=current_account_id,
        current_trade_env=current_trade_env,
        expected_live_phrase=expected_live_phrase,
        confirm_phrase=confirm_phrase,
        executor=_exec,
    )


def propose_setting_change(
    manager: ChatActionManager,
    *,
    session_id: str,
    config_key: str,
    old_value: Any,
    new_value: Any,
    reason: str = "",
    account_id: int = 0,
    exchange_id: int = 0,
    trade_env: str = "demo",
    external_context: bool = False,
) -> ActionRecord:
    """校验系统参数并按风险方向（收紧 L2 / 放宽 L3 / 锁死 L4 拒）生成提案。"""
    if config_key in L4_BLOCKED_SETTING_KEYS:
        raise ActionStateError(f"参数 {config_key} 属于 L4 硬底线，禁止通过对话修改")
    try:
        checked = validate_and_classify_setting(config_key, old_value, new_value)
    except ValueError as exc:
        raise ActionStateError(str(exc)) from exc
    level_str = str(checked["risk_level"])
    if level_str == "L4":
        raise ActionStateError(f"参数 {config_key} 判定为 L4，禁止修改")
    risk_code: RiskLevelCode = "L3" if level_str == "L3" else ("L1" if level_str == "L1" else "L2")
    norm_val = checked["normalized_value"]
    return manager.propose(
        session_id=session_id,
        action_type="propose_setting_change",
        risk_level=risk_code,
        payload={
            "config_key": config_key,
            "old_value": old_value,
            "new_value": norm_val,
            "risk_level": risk_code,
        },
        preview={
            "title": str(checked["title"]),
            "old_value": old_value,
            "new_value": norm_val,
            "diff_direction": "loosen" if risk_code == "L3" else "tighten",
        },
        exchange_id=exchange_id,
        account_id=account_id,
        trade_env=trade_env,
        reason=reason,
        external_context=external_context,
    )


def propose_trading_control(
    manager: ChatActionManager,
    *,
    session_id: str,
    action_type: str,
    payload: Mapping[str, Any],
    account_id: int,
    exchange_id: int = 0,
    trade_env: str = "demo",
    reason: str = "",
    external_context: bool = False,
) -> ActionRecord:
    """生成交易控制提案（平仓 / 撤单 / 全局停止 / 改策略）。"""
    risk_map: dict[str, RiskLevelCode] = {
        "propose_strategy_change": "L3",
        "propose_close_position": "L2",
        "propose_cancel_order": "L2",
        "propose_kill_switch": "L2",
    }
    if action_type not in risk_map:
        raise ActionStateError(f"不支持的交易控制提案类型: {action_type}")
    return manager.propose(
        session_id=session_id,
        action_type=action_type,
        risk_level=risk_map[action_type],
        payload=payload,
        preview={"action_type": action_type, **dict(payload)},
        exchange_id=exchange_id,
        account_id=account_id,
        trade_env=trade_env,
        reason=reason,
        external_context=external_context,
    )


__all__ = [
    "ApplySettingFn",
    "RiskPrecheckFn",
    "TradingActionFn",
    "confirm_strategy_with_recheck",
    "propose_setting_change",
    "propose_strategy",
    "propose_trading_control",
]
