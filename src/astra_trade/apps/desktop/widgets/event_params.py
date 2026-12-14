"""事件「参数」按钮与参数查看弹窗。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QWidget

from astra_trade.apps.desktop.viewmodels.event_format import (
    event_params_lines,
    event_raw_json,
)
from astra_trade.apps.desktop.viewmodels.labels import EVENT_TYPE, code_label
from astra_trade.apps.desktop.widgets.message_dialog import MessageDialog


def event_params_button(table: QWidget, page: QWidget, event: dict[str, Any]) -> QPushButton:
    """创建「参数」链接按钮；没有附加参数时禁用。

    Args:
        table: 按钮所在的表格，作为按钮父控件。
        page: 参数弹窗的父页面。
        event: 事件数据。
    """
    button = QPushButton("参数", table)
    button.setObjectName("LinkButton")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setEnabled(bool(event.get("payload")))
    button.clicked.connect(lambda _checked, event=event: show_event_params(page, event))
    return button


def show_event_params(parent: QWidget, event: dict[str, Any]) -> None:
    """弹窗展示事件参数；技术详情区为原始 JSON，可复制。"""
    label = code_label(EVENT_TYPE, event.get("event_type"))
    lines = event_params_lines(event)
    if len(lines) == 1:
        lines.append("该事件没有附加参数")
    MessageDialog.info(
        parent,
        f"事件参数 · {label}",
        "\n".join(lines),
        detail=event_raw_json(event),
    )


__all__ = ["event_params_button", "show_event_params"]
