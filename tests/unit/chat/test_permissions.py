"""T9 三档权限求值器（read_only / ask / auto）与优先级单元测试。"""

from __future__ import annotations

from astra_trade.backend.modules.agent.chat.service.permission_service import (
    evaluate_permission,
    on_account_switch_permission,
)


def test_permission_priority_order() -> None:
    """校验 L4 > 外部工具写禁 > read_only > 外部内容降级 > 规则覆写 > 会话授权 > 默认档位。"""
    # L4 永不可解锁
    assert (
        evaluate_permission(
            mode="auto",
            risk_level="L4",
            action_type="disable_stop_loss",
            tool_overrides={"disable_stop_loss": "allow"},
        ).outcome
        == "deny"
    )

    # 外部工具永不可执行写操作
    assert (
        evaluate_permission(
            mode="auto",
            risk_level="L2",
            action_type="propose_close_position",
            trust="mcp",
        ).outcome
        == "deny"
    )

    # read_only 仅放行 L0
    assert (
        evaluate_permission(mode="read_only", risk_level="L0", action_type="get_ticker").outcome
        == "allow"
    )
    assert (
        evaluate_permission(mode="read_only", risk_level="L1", action_type="export_table").outcome
        == "deny"
    )

    # 外部内容污染强制降级 ask（即使 auto 模式 + 规则 allow）
    downgraded = evaluate_permission(
        mode="auto",
        risk_level="L3",
        action_type="propose_strategy",
        tool_overrides={"propose_strategy": "allow"},
        has_external_content=True,
        trade_env="live",
    )
    assert downgraded.outcome == "ask"
    assert downgraded.downgraded_by_external is True
    assert downgraded.requires_live_phrase is True

    # ask 模式默认：L1 自动，L2/L3 确认
    assert (
        evaluate_permission(mode="ask", risk_level="L1", action_type="export_table").outcome
        == "allow"
    )
    assert (
        evaluate_permission(mode="ask", risk_level="L2", action_type="propose_cancel_order").outcome
        == "ask"
    )
    assert (
        evaluate_permission(mode="ask", risk_level="L3", action_type="propose_strategy").outcome
        == "ask"
    )

    # 会话级临时授权仅对 L1/L2 生效
    assert (
        evaluate_permission(
            mode="ask",
            risk_level="L2",
            action_type="propose_cancel_order",
            session_grants={"propose_cancel_order"},
        ).outcome
        == "allow"
    )
    assert (
        evaluate_permission(
            mode="ask",
            risk_level="L3",
            action_type="propose_strategy",
            session_grants={"propose_strategy"},
        ).outcome
        == "ask"
    )

    # auto 模式自动允许 L0-L3
    assert (
        evaluate_permission(mode="auto", risk_level="L3", action_type="propose_strategy").outcome
        == "allow"
    )


def test_account_switch_downgrades_live_auto_to_ask() -> None:
    """切入实盘账户时 auto 自动回落为 ask，防止模拟盘高权限串档。"""
    mode, downgraded = on_account_switch_permission(
        "auto",
        previous_account_id=1,
        new_account_id=2,
        new_trade_env="live",
    )
    assert mode == "ask"
    assert downgraded is True

    same_mode, downgraded_same = on_account_switch_permission(
        "auto",
        previous_account_id=1,
        new_account_id=2,
        new_trade_env="demo",
    )
    assert same_mode == "auto"
    assert downgraded_same is False
