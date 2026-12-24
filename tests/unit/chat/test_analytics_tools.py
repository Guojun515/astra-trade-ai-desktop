"""只读数据分析查询工具与全局金额脱敏开关单元测试。"""

from __future__ import annotations

from typing import Any

import pytest

from astra_trade.backend.modules.agent.tools.builtin.chat import ChatToolDeps, build_chat_tools
from astra_trade.backend.modules.agent.tools.service import ToolService


@pytest.mark.asyncio
async def test_analytics_tools_respect_global_redaction_and_chat_isolation(tmp_path: Any) -> None:
    """4 个查询工具仅对 chat 可见；密钥恒脱敏，金额字段受全局开关统一控制。"""
    flag = {"mask": False}

    async def _fills(sym: str, since_hours: int, limit: int) -> dict[str, Any]:
        return {
            "summary": {
                "fill_count": 2,
                "win_rate": 0.5,
                "total_fee": "0.12",
                "total_realized_pnl": "6.14",
                "net_pnl": "6.02",
            },
            "items": [{"symbol": sym or "BTC-USDT", "price": "47000", "fee": "0.12"}],
        }

    async def _strat_hist(sid: str, limit: int) -> dict[str, Any]:
        return {
            "quality": {"orphan_status_count": 1, "exit_reason_completeness": 0.04},
            "items": [{"strategy_id": sid or "s1", "budget": "1000"}],
        }

    async def _decisions(sym: str, action: str, limit: int) -> dict[str, Any]:
        return {"decisions": [{"symbol": sym or "BTC-USDT", "action": action or "hold"}]}

    seen_since: list[int] = []

    async def _signals(
        sym: str,
        status: str,
        setup_type: str,
        include_outcomes: bool,
        limit: int,
        since_ms: int,
    ) -> dict[str, Any]:
        seen_since.append(since_ms)
        return {
            "summary": {"count": 1, "by_status": {status or "shadow": 1}},
            "items": [
                {
                    "signal_id": "sig_1",
                    "symbol": sym or "BTC-USDT",
                    "status": status or "shadow",
                    "setup_type": setup_type or "pullback",
                    "entry_price": "47000",
                    "outcomes": [{"horizon": "4h", "r_multiple": "1.2"}]
                    if include_outcomes
                    else [],
                }
            ],
        }

    async def _cfg() -> dict[str, Any]:
        return {
            "agent_config": {"enabled": True, "interval_seconds": 300},
            "api_key": "sk-secret-1234567890",
            "local_token": "tok_abc123",
        }

    deps = ChatToolDeps(
        exports_dir=tmp_path / "exp",
        datasets_dir=tmp_path / "ds",
        list_fills=_fills,
        get_strategy_history=_strat_hist,
        list_agent_decisions=_decisions,
        list_signals=_signals,
        get_agent_config_safe=_cfg,
        mask_amounts_provider=lambda: flag["mask"],
    )
    svc = ToolService(build_chat_tools(deps))

    chat_names = {s["name"] for s in svc.specs(consumer="chat")}
    auto_names = {s["name"] for s in svc.specs(consumer="auto")}
    expected = {
        "list_fills",
        "get_strategy_history",
        "list_agent_decisions",
        "list_signals",
        "get_agent_config_safe",
    }
    assert expected <= chat_names
    assert not (expected & auto_names)

    # 未开启金额脱敏：金额保持精确值，密钥仍强制脱敏
    res_raw = await svc.call("list_fills", {"symbol": "LINK-USDT"}, consumer="chat")
    assert res_raw["summary"]["total_fee"] == "0.12"
    assert res_raw["items"][0]["price"] == "47000"
    cfg_raw = await svc.call("get_agent_config_safe", {}, consumer="chat")
    assert cfg_raw["api_key"] == "[REDACTED]"
    assert cfg_raw["local_token"] == "[REDACTED]"

    # 开启全局金额脱敏：所有金额字段统一遮蔽为 ***，非金额统计字段保留
    flag["mask"] = True
    res_masked = await svc.call("list_fills", {"symbol": "LINK-USDT"}, consumer="chat")
    assert res_masked["summary"]["fill_count"] == 2
    assert res_masked["summary"]["win_rate"] == 0.5
    assert res_masked["summary"]["total_fee"] == "***"
    assert res_masked["summary"]["total_realized_pnl"] == "***"
    assert res_masked["summary"]["net_pnl"] == "***"
    assert res_masked["items"][0]["price"] == "***"

    sh_masked = await svc.call("get_strategy_history", {}, consumer="chat")
    assert sh_masked["quality"]["orphan_status_count"] == 1
    assert sh_masked["items"][0]["budget"] == "***"

    sig_res = await svc.call(
        "list_signals",
        {
            "symbol": "BTC-USDT",
            "status": "shadow",
            "include_outcomes": True,
            "since_ms": 1798024800000,
        },
        consumer="chat",
    )
    assert seen_since == [1798024800000]
    assert sig_res["summary"]["count"] == 1
    assert sig_res["items"][0]["status"] == "shadow"
    assert sig_res["items"][0]["outcomes"][0]["horizon"] == "4h"
