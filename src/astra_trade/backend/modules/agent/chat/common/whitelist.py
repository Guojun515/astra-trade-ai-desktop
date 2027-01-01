"""对话模式独立写操作白名单（与自动研判链路隔离，外部工具永不入白名单）。"""

from __future__ import annotations

CHAT_ACTION_WHITELIST: frozenset[str] = frozenset(
    {
        "propose_strategy",
        "propose_strategy_change",
        "propose_close_position",
        "propose_cancel_order",
        "propose_kill_switch",
        "propose_setting_change",
    }
)

L4_BLOCKED_ACTIONS: frozenset[str] = frozenset(
    {
        "disable_stop_loss",
        "export_api_credentials",
        "modify_api_credentials",
        "withdraw",
        "delete_account",
        "bypass_risk",
    }
)

L4_BLOCKED_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "risk.stop_loss_enabled",
        "risk.global_stop",
        "risk.max_leverage",
        "risk.enable_trading",
        "risk.api_key",
        "risk.api_secret",
        "risk.passphrase",
        "setup.fee_rate",
        "security.api_credentials",
    }
)

ASK_ONLY_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "setup.risk_per_trade_pct",
    }
)


def is_setting_change_blocked(config_key: str) -> bool:
    """判断配置键是否命中硬红线（任何权限档位均禁止修改）。"""
    key = (config_key or "").strip()
    if key in L4_BLOCKED_SETTING_KEYS:
        return True
    leaf = key.split(".")[-1]
    return leaf in {"fee_rate", "api_key", "api_secret", "passphrase", "stop_loss_enabled"}


def is_chat_action_allowed(action_type: str, *, trust: str = "builtin") -> bool:
    """判断写动作是否允许进入对话提案管线（外部工具永远禁止）。"""
    if trust != "builtin":
        return False
    normalized = (action_type or "").strip()
    if normalized in L4_BLOCKED_ACTIONS:
        return False
    return normalized in CHAT_ACTION_WHITELIST


__all__ = [
    "ASK_ONLY_SETTING_KEYS",
    "CHAT_ACTION_WHITELIST",
    "L4_BLOCKED_ACTIONS",
    "L4_BLOCKED_SETTING_KEYS",
    "is_chat_action_allowed",
    "is_setting_change_blocked",
]
