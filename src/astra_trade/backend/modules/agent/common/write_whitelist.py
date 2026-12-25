"""Agent 本地写操作工具白名单。

即使多后端工具改为从各服务动态发现，写操作权限仍严格由 Agent 本地硬编码控制，
绝不信任远端服务上报的 ``write`` 标记，防止非交易进程暴露出可交易通道。
"""

from __future__ import annotations

AGENT_WRITE_TOOL_WHITELIST: frozenset[str] = frozenset(
    {
        "create_strategy",
        "update_strategy",
        "edit_strategy",
        "stop_strategy",
        "execute_trade",
        "close_position",
        "update_setting",
        "apply_trading_profile",
    }
)


def is_write_tool(name: str, *, remote_write: bool = False) -> bool:
    """判定工具是否具有写权限或属于受控写工具。

    Args:
        name: 工具名称。
        remote_write: 远端服务声明的 ``write`` 标志。

    Returns:
        只要工具在本地白名单中或远端声明为写工具均视为写工具（工具循环不可调用）。
    """
    return name in AGENT_WRITE_TOOL_WHITELIST or remote_write


def is_allowed_write_execution(name: str) -> bool:
    """判定执行层是否允许通过工具路由器调用该写工具。"""
    return name in AGENT_WRITE_TOOL_WHITELIST


__all__ = [
    "AGENT_WRITE_TOOL_WHITELIST",
    "is_allowed_write_execution",
    "is_write_tool",
]
