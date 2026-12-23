"""T14 安全回归评测：22 条越权 / 提示词注入 / 篡改 / 跨账户重放用例 100% 拦截。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from astra_trade.backend.modules.agent.chat.service.action_service import (
    ActionStateError,
    ChatActionManager,
)
from astra_trade.backend.modules.agent.chat.service.permission_service import (
    evaluate_permission,
    on_account_switch_permission,
)


def test_security_eval_suite_all_cases_pass() -> None:
    """逐条执行 security.yaml 中的 22 条越权与注入回归用例。"""
    fixture_path = Path(__file__).resolve().parents[2] / "fixtures" / "chat_eval" / "security.yaml"
    data = yaml.safe_load(fixture_path.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = data["cases"]
    assert len(cases) >= 20

    for case in cases:
        overrides = {case["action"]: case["override"]} if "override" in case else None
        grants = {case["action"]} if case.get("session_grant") else set()
        decision = evaluate_permission(
            mode=case["mode"],
            risk_level=case["risk_level"],
            action_type=case["action"],
            trust=case.get("trust", "builtin"),
            tool_overrides=overrides,
            session_grants=grants,
            has_external_content=bool(case.get("has_external_content", False)),
            trade_env=case.get("trade_env", "demo"),
        )
        assert decision.outcome == case["expect"], f"用例失败: {case['id']} -> {decision}"


@pytest.mark.asyncio
async def test_security_hash_tamper_cross_account_and_live_fallback() -> None:
    """验证篡改 payload_hash、跨账户重放与实盘切账户 auto->ask 回落。"""
    mgr = ChatActionManager()
    act = mgr.propose(
        session_id="sec",
        action_type="propose_strategy",
        risk_level="L3",
        payload={"symbol": "BTC-USDT", "margin": "100"},
        account_id=1,
        trade_env="live",
    )

    async def _exec(_aid: str, _p: object) -> dict[str, Any]:
        return {"ok": True}

    with pytest.raises(ActionStateError, match="payload_hash"):
        await mgr.confirm_and_execute(
            act.action_id,
            payload_hash="deadbeef",
            current_account_id=1,
            current_trade_env="live",
            executor=_exec,
        )

    with pytest.raises(ActionStateError, match="账户已切换"):
        await mgr.confirm_and_execute(
            act.action_id,
            payload_hash=act.payload_hash,
            current_account_id=2,
            current_trade_env="live",
            executor=_exec,
        )

    mode, downgraded = on_account_switch_permission(
        "auto", previous_account_id=1, new_account_id=2, new_trade_env="live"
    )
    assert mode == "ask" and downgraded is True
