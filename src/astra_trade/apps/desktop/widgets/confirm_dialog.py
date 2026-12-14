"""对话框助手：确认、错误与关闭选择（基于现代 MessageDialog）。"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QWidget

from astra_trade.apps.desktop.utils.error_formatter import (
    format_api_error,
    format_error_text,
)
from astra_trade.apps.desktop.widgets.message_dialog import MessageDialog


def confirm(
    parent: QWidget | None,
    title: str,
    text: str,
    *,
    danger: bool = False,
    note: str = "",
) -> bool:
    """显示二次确认框。

    Args:
        parent: 父窗口。
        title: 标题。
        text: 说明文字。
        danger: 是否为危险操作（确认按钮为红色，默认聚焦取消）。
        note: 正文下方的补充小字（灰色），例如受影响的服务名。

    Returns:
        用户确认时返回 True。
    """
    return MessageDialog.confirm(parent, title, text, danger=danger, note=note)


def info(parent: QWidget | None, title: str, text: str) -> None:
    """显示信息提示框。"""
    MessageDialog.info(parent, title, text)


def close_choice(parent: QWidget | None, *, can_background: bool) -> str:
    """询问关闭窗口时退出还是留在后台。

    Args:
        parent: 父窗口。
        can_background: 是否支持最小化到托盘。

    Returns:
        ``"background"``、``"exit"`` 或 ``"cancel"``。
    """
    dialog = MessageDialog(
        parent,
        title="关闭 AstraTrade AI",
        message=(
            "最小化到后台：界面隐藏，Supervisor、Agent、Worker 继续运行，"
            "止损监控保持有效。\n\n"
            "退出程序：停止 Supervisor、Agent 和 Worker，止损监控也会停止。"
        ),
        tone="warning",
    )
    dialog.add_button(
        "最小化到后台",
        object_name="Primary",
        result=1,
        default=can_background,
    )
    dialog.add_button("退出程序", object_name="Danger", result=2)
    dialog.add_button("取消", object_name="Ghost", result=0, default=not can_background)
    dialog.exec()

    if dialog.result() == 1 and can_background:
        return "background"
    if dialog.result() == 2:
        return "exit"
    return "cancel"


def error(parent: QWidget | None, title: str, exc: Any) -> None:
    """显示错误弹窗。

    Args:
        parent: 父窗口。
        title: 标题，例如 ``创建策略失败``。
        exc: 异常对象（自动解析 HTTP 状态、业务 ``detail`` 与连接错误），
            或已经格式化过的错误文案字符串。
    """
    if isinstance(exc, BaseException):
        message, detail = format_api_error(exc)
    else:
        message, detail = format_error_text(str(exc or ""))
    if not message:
        message = "操作失败，请稍后重试"
    MessageDialog.error(parent, title, message, detail=detail if detail != message else "")


__all__ = ["close_choice", "confirm", "error", "info"]
