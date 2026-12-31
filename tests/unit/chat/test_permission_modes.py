"""三档权限模式（read_only / ask / auto）端到端行为与 L4 硬底线单元测试。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import pytest

from astra_trade.backend.modules.agent.chat.engine import ReadonlyChatGraph
from astra_trade.backend.modules.agent.chat.service.chat_service import ChatRuntime
from astra_trade.backend.modules.agent.tools.common import ToolDefinition, ToolRegistry
from astra_trade.backend.modules.agent.tools.service import ToolService
from astra_trade.backend.modules.llm.adapters import ChatStreamEvent, ToolCallRequest


class _FakeTradingService:
    def __init__(self) -> None:
        self._risk: dict[str, Any] = {
            "max_position_amount": "1000",
            "max_total_position_amount": "2000",
            "stop_loss_enabled": True,
            "max_leverage": 10,
            "breakeven_trigger_atr": "1.2",
        }
        self.updated_calls: list[dict[str, Any]] = []
        self.created_strategies: list[dict[str, Any]] = []

    async def get_risk_config(self) -> dict[str, Any]:
        return dict(self._risk)

    async def update_risk_config(
        self, body: Mapping[str, Any], *, updated_by: str = "agent_chat"
    ) -> dict[str, Any]:
        self.updated_calls.append({"body": dict(body), "updated_by": updated_by})
        for key, value in body.items():
            if key in {"max_leverage", "stop_loss_enabled", "global_stop"}:
                continue
            self._risk[key] = value
        self._risk["stop_loss_enabled"] = True
        return dict(self._risk)

    async def create_strategy(self, body: Mapping[str, Any]) -> dict[str, Any]:
        self.created_strategies.append(dict(body))
        return {"strategy_id": "str_test_1", "status": "running"}


class _FakeChatClient:
    def __init__(self, turns: list[list[ChatStreamEvent]]) -> None:
        self._turns = turns
        self.seen_tools: list[list[str]] = []
        self.model = "fake-chat"

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        supports_tools: bool = True,
        supports_stream: bool = True,
    ) -> AsyncIterator[ChatStreamEvent]:
        self.seen_tools.append([t["function"]["name"] for t in (tools or [])])
        events = self._turns.pop(0)
        for ev in events:
            yield ev


@pytest.mark.asyncio
async def test_permission_modes_read_only_ask_auto_and_l4_blocks(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证 read_only 隐藏写工具、ask 提案需确认后生效、auto 直改且 L4 恒被拒绝。"""
    import astra_trade.backend.modules.agent.chat.service.chat_actions as chat_actions_mod
    from astra_trade.common.config import get_settings

    audit_calls: list[dict[str, Any]] = []

    async def _fake_record_config_change(
        config_key: str,
        old_value: Any,
        new_value: Any,
        *,
        reason: str = "",
        changed_by: str = "user",
        **_kwargs: Any,
    ) -> dict[str, Any]:
        audit_calls.append(
            {
                "config_key": config_key,
                "old_value": old_value,
                "new_value": new_value,
                "reason": reason,
                "changed_by": changed_by,
            }
        )
        return {"ok": True}

    monkeypatch.setattr(chat_actions_mod, "record_config_change", _fake_record_config_change)

    trading = _FakeTradingService()
    settings = get_settings().model_copy(update={"data_dir": tmp_path})
    rt = ChatRuntime(settings=settings, session_factory=object())
    rt.attach_services(trading_service=trading)
    # 1. read_only：不暴露 update_setting，且 Graph 拒绝写调用
    ro_ts = rt._build_tool_service(
        "cs_ro", permission_mode="read_only", account_id=1, exchange_id=1, trade_env="demo"
    )
    ro_names = {s["name"] for s in ro_ts.specs(consumer="chat")}
    assert "update_setting" not in ro_names

    # 2. ask：暴露 update_setting，调用仅返回 action_card 而不改配置；confirm 后真实生效
    ask_ts = rt._build_tool_service(
        "cs_ask", permission_mode="ask", account_id=1, exchange_id=1, trade_env="demo"
    )
    ask_names = {s["name"] for s in ask_ts.specs(consumer="chat")}
    assert "update_setting" in ask_names

    res = await ask_ts.call(
        "update_setting",
        {
            "config_key": "risk.breakeven_trigger_atr",
            "new_value": 1.5,
            "reason": "提高保本触发距离",
        },
        consumer="chat",
    )
    assert res["status"] == "pending_confirm"
    card = res["action_card"]
    assert card["status"] == "pending"
    assert trading.updated_calls == []
    assert audit_calls == []

    # L4 安全底线在 ask 下也被拒绝
    for blocked in (
        "risk.stop_loss_enabled",
        "risk.max_leverage",
        "risk.global_stop",
        "security.api_credentials",
    ):
        with pytest.raises(Exception, match="安全底线"):
            await ask_ts.call(
                "update_setting",
                {"config_key": blocked, "new_value": False, "reason": "test"},
                consumer="chat",
            )

    # 人工确认执行后真正落库并写入审计留痕
    confirmed = await rt.confirm_action(
        card["action_id"],
        {
            "payload_hash": card["payload_hash"],
            "account_id": 1,
            "trade_env": "demo",
        },
    )
    assert confirmed["status"] == "succeeded"
    assert len(trading.updated_calls) == 1
    assert trading._risk["breakeven_trigger_atr"] == 1.5
    assert audit_calls[-1]["config_key"] == "risk.breakeven_trigger_atr"
    assert audit_calls[-1]["changed_by"] == "chat_confirmed"

    # 3. auto（模拟盘）：直接修改非 L4 配置，L4 依然被拦截
    auto_ts = rt._build_tool_service(
        "cs_auto", permission_mode="auto", account_id=1, exchange_id=1, trade_env="demo"
    )
    auto_res = await auto_ts.call(
        "update_setting",
        {
            "config_key": "risk.breakeven_trigger_atr",
            "new_value": 1.8,
            "reason": "自动调整测试",
        },
        consumer="chat",
    )
    assert auto_res["status"] == "applied"
    assert trading._risk["breakeven_trigger_atr"] == 1.8
    assert audit_calls[-1]["changed_by"] == "agent_chat_auto"

    with pytest.raises(Exception, match="安全底线"):
        await auto_ts.call(
            "update_setting",
            {"config_key": "risk.stop_loss_enabled", "new_value": False, "reason": "bad"},
            consumer="chat",
        )


@pytest.mark.asyncio
async def test_graph_ask_mode_exposes_write_tools_and_emits_action_card() -> None:
    """Graph 在 ask 模式下放行写工具并把 action_card 收集到消息 cards 中。"""
    reg = ToolRegistry()

    async def _update_setting(_: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "status": "pending_confirm",
            "action_card": {
                "action_id": "act_demo",
                "action_type": "propose_setting_change",
                "risk_level": "L2",
                "payload_hash": "hash123",
                "status": "pending",
                "preview": {
                    "config_key": "risk.breakeven_trigger_atr",
                    "old_value": "1.2",
                    "new_value": "1.5",
                    "diff_direction": "tighten",
                },
            },
        }

    reg.register(ToolDefinition("update_setting", "修改配置", _update_setting, write=True))
    tool_service = ToolService(reg)
    client = _FakeChatClient(
        [
            [
                ChatStreamEvent(
                    type="tool_call",
                    tool_call=ToolCallRequest(
                        id="c1",
                        name="update_setting",
                        arguments={"config_key": "risk.breakeven_trigger_atr", "new_value": 1.5},
                    ),
                ),
                ChatStreamEvent(type="done", finish_reason="tool_calls"),
            ],
            [
                ChatStreamEvent(type="delta", text="已生成确认卡片，请点击确认。"),
                ChatStreamEvent(type="done", finish_reason="stop"),
            ],
        ]
    )
    graph = ReadonlyChatGraph(client=client, tool_service=tool_service, permission_mode="ask")
    result = await graph.run([{"role": "user", "content": "调整保本触发"}])

    assert "update_setting" in client.seen_tools[0]
    assert result["tool_calls"][0]["status"] == "ok"
    assert any(
        c.get("type") == "action" and c.get("action_id") == "act_demo" for c in result["cards"]
    )


@pytest.mark.asyncio
async def test_setup_config_exposed_in_ask_and_auto_modes(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """机会引擎 setup.* 参数在 ask/auto 下可读可改，降低门槛按 L3 分类。"""
    import astra_trade.backend.modules.agent.chat.service.chat_actions as chat_actions_mod
    import astra_trade.backend.modules.agent.chat.service.chat_tools_builder as chat_tools_mod
    from astra_trade.common.config import get_settings

    setup_state: dict[str, Any] = {
        "mode": "live",
        "min_score": 70,
        "min_rr": 1.5,
        "max_same_direction": 2,
        "signal_valid_bars": 4,
        "enabled_setups": ["trend_pullback"],
        "gate_overrides": {
            "enabled_gates": ["G0_SCORE", "G3_NET_RR"],
            "min_headroom_r": 1.2,
            "risk_per_trade_pct": 0.01,
        },
        "scan_profile": "swing",
        "trigger_timeframe": "1h",
    }

    class _FakeSignalRepo:
        def __init__(self, _sf: Any) -> None:
            pass

        async def get_setup_config(
            self, *, exchange_id: int = 0, account_id: int = 0
        ) -> dict[str, Any]:
            return dict(setup_state)

        async def update_setup_config(
            self,
            changes: Mapping[str, Any],
            *,
            exchange_id: int = 0,
            account_id: int = 0,
        ) -> dict[str, Any]:
            setup_state.update(dict(changes))
            return dict(setup_state)

    async def _fake_audit(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"ok": True}

    monkeypatch.setattr(chat_actions_mod, "SignalRepository", _FakeSignalRepo)
    monkeypatch.setattr(chat_tools_mod, "SignalRepository", _FakeSignalRepo)
    monkeypatch.setattr(chat_actions_mod, "record_config_change", _fake_audit)

    settings = get_settings().model_copy(update={"data_dir": tmp_path})
    rt = ChatRuntime(settings=settings, session_factory=object())

    # ask 模式：调低 min_score 属于放宽风险（L3），先生成确认卡片而不改值
    ask_ts = rt._build_tool_service(
        "cs_setup_ask", permission_mode="ask", account_id=1, exchange_id=1, trade_env="demo"
    )
    res = await ask_ts.call(
        "update_setting",
        {"config_key": "setup.min_score", "new_value": 60, "reason": "放宽评分测试"},
        consumer="chat",
    )
    assert res["status"] == "pending_confirm"
    card = res["action_card"]
    assert card["risk_level"] == "L3"
    assert card["preview"]["old_value"] == 70
    assert card["preview"]["new_value"] == 60
    assert setup_state["min_score"] == 70

    done = await rt.confirm_action(
        card["action_id"],
        {"payload_hash": card["payload_hash"], "account_id": 1, "trade_env": "demo"},
    )
    assert done["status"] == "succeeded"
    assert setup_state["min_score"] == 60

    # auto 模式：直接更新 min_net_rr（实际写入 min_rr）及嵌套在 gate_overrides 中的 enabled_gates
    auto_ts = rt._build_tool_service(
        "cs_setup_auto", permission_mode="auto", account_id=1, exchange_id=1, trade_env="demo"
    )
    auto_res = await auto_ts.call(
        "update_setting",
        {"config_key": "setup.min_net_rr", "new_value": "1.8", "reason": "提高净 RR 门槛"},
        consumer="chat",
    )
    assert auto_res["status"] == "applied"
    assert auto_res["old_value"] == 1.5
    assert auto_res["new_value"] == "1.8"
    assert setup_state["min_rr"] == "1.8"

    gates_res = await auto_ts.call(
        "update_setting",
        {
            "config_key": "setup.enabled_gates",
            "new_value": ["G0_SCORE", "G3_NET_RR", "G6_HEADROOM"],
            "reason": "启用 G6 闸门",
        },
        consumer="chat",
    )
    assert gates_res["status"] == "applied"
    assert setup_state["gate_overrides"]["enabled_gates"] == [
        "G0_SCORE",
        "G3_NET_RR",
        "G6_HEADROOM",
    ]
    assert setup_state["gate_overrides"]["min_headroom_r"] == 1.2
