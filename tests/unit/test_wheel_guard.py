"""未聚焦输入控件滚轮防护单元测试。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.utils.wheel_guard import install_wheel_guard


def _send_wheel(target: QWidget, angle_y: int = -120) -> None:
    pos = QPointF(target.width() / 2, target.height() / 2)
    gpos = QPointF(target.mapToGlobal(QPoint(int(pos.x()), int(pos.y()))))
    ev = QWheelEvent(
        pos,
        gpos,
        QPoint(0, 0),
        QPoint(0, angle_y),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(target, ev)


def test_unfocused_spinbox_and_combo_forward_wheel_to_scroll_area() -> None:
    """未聚焦的 QSpinBox / QComboBox 悬停滚轮时不应改变值，并应透传滚动外层页面。"""
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    guard = install_wheel_guard(app)

    scroll = QScrollArea()
    scroll.resize(400, 200)
    host = QWidget()
    host.resize(380, 900)
    lay = QVBoxLayout(host)
    other = QLineEdit(host)
    spin = QSpinBox(host)
    spin.setRange(0, 100)
    spin.setValue(12)
    combo = QComboBox(host)
    combo.addItems(["A", "B", "C"])
    combo.setCurrentIndex(1)
    spacer = QWidget(host)
    spacer.setMinimumHeight(800)
    lay.addWidget(other)
    lay.addWidget(spin)
    lay.addWidget(combo)
    lay.addWidget(spacer)
    scroll.setWidget(host)
    scroll.show()
    app.processEvents()

    other.setFocus()
    app.processEvents()
    before_scroll = scroll.verticalScrollBar().value()

    # 未聚焦 QSpinBox（含内部 QLineEdit）：值不变，外层滚动条下移
    _send_wheel(spin, angle_y=-240)
    inner_le = spin.findChild(QLineEdit)
    assert inner_le is not None
    _send_wheel(inner_le, angle_y=-240)
    assert spin.value() == 12
    assert scroll.verticalScrollBar().value() > before_scroll

    # 未聚焦 QComboBox：选项不变
    _send_wheel(combo, angle_y=-120)
    assert combo.currentIndex() == 1

    # 即使被程序自动聚焦（但用户未点击），仍不应被滚轮改值，继续透传滚动外层页面
    spin.setFocus()
    app.processEvents()
    _send_wheel(spin, angle_y=120)
    assert spin.value() == 12

    # 显式鼠标点击 QSpinBox 后，滚轮正常修改数值
    from PySide6.QtTest import QTest

    QTest.mouseClick(spin, Qt.MouseButton.LeftButton)
    app.processEvents()
    _send_wheel(spin, angle_y=120)
    assert spin.value() == 13

    # 点击页面空白区域后立即解除激活，滚轮重新回到滚动页面
    QTest.mouseClick(spacer, Qt.MouseButton.LeftButton)
    app.processEvents()
    _send_wheel(spin, angle_y=120)
    assert spin.value() == 13

    app.removeEventFilter(guard)
    if getattr(app, "_astra_wheel_guard", None) is guard:
        delattr(app, "_astra_wheel_guard")
    scroll.close()
    scroll.deleteLater()
