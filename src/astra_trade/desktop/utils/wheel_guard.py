"""全局未聚焦输入控件滚轮防护：悬停未点击时滚轮直接透传给页面滚动区，避免误改数值/选项。"""

from __future__ import annotations

import weakref
from typing import cast

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLineEdit,
    QScrollBar,
    QWidget,
)


def _target_control(watched: QObject) -> QWidget | None:
    """解析可能受滚轮误改的输入控件（含 ``QSpinBox`` 内部 ``QLineEdit``）。"""
    if not isinstance(watched, QWidget):
        return None
    if isinstance(watched, QScrollBar):
        return None
    if isinstance(watched, (QAbstractSpinBox, QComboBox, QAbstractSlider)):
        return watched
    if isinstance(watched, QLineEdit):
        parent = watched.parentWidget()
        if isinstance(parent, (QAbstractSpinBox, QComboBox)):
            return parent
    return None


def _is_popup_open(ctrl: QWidget) -> bool:
    """判断下拉框当前是否处于展开状态。"""
    if isinstance(ctrl, QComboBox):
        view = ctrl.view()
        if view is not None and view.isVisible():
            return True
    return False


def _nearest_scroll_area(widget: QWidget) -> QAbstractScrollArea | None:
    """向上查找最近的页面滚动容器。"""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QAbstractScrollArea):
            return parent
        parent = parent.parentWidget()
    return None


class UnfocusedWheelGuard(QObject):
    """仅允许用户显式点击激活的输入控件响应滚轮；其余滚轮事件透传给外层滚动区。"""

    def __init__(self, parent: QObject | None = None) -> None:
        """创建全局滚轮防护过滤器。"""
        super().__init__(parent)
        self._forwarding = False
        self._clicked_ctrl: weakref.ReferenceType[QWidget] | None = None

    def _active_clicked(self) -> QWidget | None:
        return self._clicked_ctrl() if self._clicked_ctrl is not None else None

    def _is_allowed_wheel_target(self, ctrl: QWidget) -> bool:
        if _is_popup_open(ctrl):
            return True
        active = self._active_clicked()
        if active is not ctrl:
            return False
        if ctrl.hasFocus():
            return True
        if isinstance(ctrl, QAbstractSpinBox):
            le = ctrl.findChild(QLineEdit)
            if le is not None and le.hasFocus():
                return True
        return False

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """记录显式鼠标点击激活目标，并拦截未点击控件上的滚轮事件透传给外层滚动区。"""
        if self._forwarding:
            return False
        etype = event.type()
        if etype == QEvent.Type.MouseButtonPress:
            if not isinstance(watched, QWidget):
                return False
            clicked = _target_control(watched)
            if clicked is not None:
                self._clicked_ctrl = weakref.ref(clicked)
            else:
                active = self._active_clicked()
                if active is not None:
                    mouse = cast(QMouseEvent, event)
                    inside_active = active.isVisible() and active.rect().contains(
                        active.mapFromGlobal(mouse.globalPosition().toPoint())
                    )
                    if not (watched.isAncestorOf(active) and inside_active):
                        self._clicked_ctrl = None
            return False
        if etype == QEvent.Type.FocusOut:
            ctrl = _target_control(watched)
            if ctrl is not None and ctrl is self._active_clicked():
                if isinstance(ctrl, QAbstractSpinBox):
                    le = ctrl.findChild(QLineEdit)
                    if le is not None and le.hasFocus():
                        return False
                if ctrl.hasFocus():
                    return False
                self._clicked_ctrl = None
            return False
        if etype != QEvent.Type.Wheel:
            return False
        ctrl = _target_control(watched)
        if ctrl is None or self._is_allowed_wheel_target(ctrl):
            return False
        area = _nearest_scroll_area(ctrl)
        if area is not None:
            viewport = area.viewport()
            if viewport is not None:
                wheel = cast(QWheelEvent, event)
                local_pos = viewport.mapFromGlobal(wheel.globalPosition().toPoint())
                forwarded = QWheelEvent(
                    local_pos,
                    wheel.globalPosition(),
                    wheel.pixelDelta(),
                    wheel.angleDelta(),
                    wheel.buttons(),
                    wheel.modifiers(),
                    wheel.phase(),
                    wheel.inverted(),
                    wheel.source(),
                )
                self._forwarding = True
                try:
                    QApplication.sendEvent(viewport, forwarded)
                finally:
                    self._forwarding = False
        event.accept()
        return True


def install_wheel_guard(app: QApplication) -> UnfocusedWheelGuard:
    """在 ``QApplication`` 上幂等安装全局滚轮防护过滤器。"""
    existing = getattr(app, "_astra_wheel_guard", None)
    if isinstance(existing, UnfocusedWheelGuard):
        return existing
    guard = UnfocusedWheelGuard(app)
    app.installEventFilter(guard)
    app._astra_wheel_guard = guard  # type: ignore[attr-defined]
    return guard


__all__ = ["UnfocusedWheelGuard", "install_wheel_guard"]
