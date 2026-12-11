"""现代风格消息弹窗：无边框圆角卡片，替代原生 QMessageBox。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

# 语义图标字符：无第三方图标库，用文字字形即可保证对齐与配色。
_ICON_GLYPHS: dict[str, str] = {
    "error": "✕",
    "warning": "!",
    "info": "i",
    "success": "✓",
}


class MessageDialog(QDialog):
    """无边框圆角消息卡片。

    顶部左侧为柔和圆形语义图标，右侧为粗体标题与自动换行的中文正文；
    可选的「技术详情」默认收起，展开后是浅灰等宽文本框并附带复制按钮；
    底部按钮全部为中文。支持按住卡片拖拽移动。
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        title: str = "",
        message: str = "",
        note: str = "",
        tone: str = "info",
        detail: str = "",
    ) -> None:
        """创建消息弹窗。

        Args:
            parent: 父窗口。
            title: 粗体标题。
            message: 正文文案，自动换行。
            note: 正文下方的补充小字（灰色），例如受影响的服务名。
            tone: 语义色调，支持 ``error`` / ``warning`` / ``info`` / ``success``。
            detail: 技术详情；非空时显示折叠区域。
        """
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(440)
        self._drag_offset: QPoint | None = None
        self._detail = detail or ""
        self._toggle: QPushButton | None = None
        self._detail_box: QPlainTextEdit | None = None
        self._copy_button: QPushButton | None = None

        card = QFrame(self)
        card.setObjectName("MessageCard")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(36)
        shadow.setXOffset(0)
        shadow.setYOffset(10)
        shadow.setColor(QColor(15, 23, 42, 70))
        card.setGraphicsEffect(shadow)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 22)
        outer.addWidget(card)

        content = QVBoxLayout(card)
        content.setContentsMargins(22, 20, 22, 18)
        content.setSpacing(12)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(14)
        glyph = _ICON_GLYPHS.get(tone, _ICON_GLYPHS["info"])
        self._icon = QLabel(glyph, card)
        self._icon.setObjectName("MessageIcon")
        self._icon.setProperty("tone", tone)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon.setFixedSize(44, 44)
        top.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignVCenter)

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(6)
        self._title = QLabel(title, card)
        self._title.setObjectName("MessageTitle")
        self._title.setWordWrap(True)
        text_column.addWidget(self._title)
        if message:
            self._body = QLabel(message, card)
            self._body.setObjectName("MessageBody")
            self._body.setWordWrap(True)
            text_column.addWidget(self._body)
        if note:
            self._note = QLabel(note, card)
            self._note.setObjectName("MessageNote")
            # 小字保持单行；超宽时自适应加宽弹窗，而不是换行。
            self._note.setWordWrap(False)
            text_column.addWidget(self._note)
        text_column.addStretch(1)
        top.addLayout(text_column, 1)
        content.addLayout(top)

        has_detail = bool(self._detail) and self._detail != message
        if has_detail:
            self._toggle = QPushButton("查看技术详情 ⌄", card)
            self._toggle.setObjectName("CollapseToggle")
            self._toggle.setCursor(Qt.CursorShape.PointingHandCursor)
            self._toggle.setFlat(True)
            self._toggle.clicked.connect(self._on_toggle_detail)
            content.addWidget(self._toggle, 0, Qt.AlignmentFlag.AlignLeft)

            self._detail_box = QPlainTextEdit(self._detail, card)
            self._detail_box.setObjectName("MessageDetail")
            self._detail_box.setReadOnly(True)
            self._detail_box.setFixedHeight(150)
            self._detail_box.hide()
            content.addWidget(self._detail_box)

            copy_row = QHBoxLayout()
            copy_row.setContentsMargins(0, 0, 0, 0)
            copy_row.addStretch(1)
            self._copy_button = QPushButton("复制详情", card)
            self._copy_button.setObjectName("LinkButton")
            self._copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._copy_button.clicked.connect(self._on_copy_detail)
            copy_row.addWidget(self._copy_button)
            content.addLayout(copy_row)

        self._buttons = QHBoxLayout()
        self._buttons.setContentsMargins(0, 2, 0, 0)
        self._buttons.setSpacing(8)
        self._buttons.addStretch(1)
        content.addLayout(self._buttons)

        if note:
            # 小字单行展示：测量实际宽度，必要时加宽弹窗避免截断。
            note_width = self._note.fontMetrics().horizontalAdvance(note)
            available = 440 - 18 * 2 - 22 * 2 - 44 - 14  # 弹窗/卡片边距 + 图标占位
            needed = note_width + (440 - available) + 8
            if needed > 440:
                self.setFixedWidth(needed)

    # ------------------------------------------------------------------ 按钮
    def add_button(
        self,
        text: str,
        *,
        object_name: str = "",
        result: int | None = None,
        default: bool = False,
    ) -> QPushButton:
        """向底部按钮栏添加按钮。

        Args:
            text: 按钮文案。
            object_name: QSS 对象名，例如 ``Primary`` / ``Danger`` / ``Ghost``。
            result: 提供时点击按钮以该码结束对话框。
            default: 是否设为默认按钮。

        Returns:
            创建的按钮实例。
        """
        button = QPushButton(text, self)
        if object_name:
            button.setObjectName(object_name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setDefault(default)
        if result is not None:
            button.clicked.connect(lambda: self.done(result))
        self._buttons.addWidget(button)
        return button

    # ------------------------------------------------------------------ 静态
    @staticmethod
    def error(
        parent: QWidget | None,
        title: str,
        message: str,
        *,
        detail: str = "",
    ) -> None:
        """显示错误提示。"""
        _show(parent, title, message, "error", detail, "我知道了")

    @staticmethod
    def warning(
        parent: QWidget | None,
        title: str,
        message: str,
        *,
        detail: str = "",
    ) -> None:
        """显示警告提示。"""
        _show(parent, title, message, "warning", detail, "我知道了")

    @staticmethod
    def info(
        parent: QWidget | None,
        title: str,
        message: str,
        *,
        detail: str = "",
    ) -> None:
        """显示普通提示。"""
        _show(parent, title, message, "info", detail, "我知道了")

    @staticmethod
    def confirm(
        parent: QWidget | None,
        title: str,
        message: str,
        *,
        danger: bool = False,
        ok_text: str = "确认",
        note: str = "",
        detail: str = "",
    ) -> bool:
        """显示确认框；危险操作默认聚焦「取消」。

        Returns:
            用户点击确认按钮时返回 True。
        """
        dialog = MessageDialog(
            parent,
            title=title,
            message=message,
            note=note,
            tone="warning" if danger else "info",
            detail=detail,
        )
        dialog.add_button(
            "取消", object_name="Ghost", result=QDialog.DialogCode.Rejected, default=danger
        )
        dialog.add_button(
            ok_text,
            object_name="Danger" if danger else "Primary",
            result=QDialog.DialogCode.Accepted,
            default=not danger,
        )
        return dialog.exec() == QDialog.DialogCode.Accepted

    # ------------------------------------------------------------------ 内部
    def _on_toggle_detail(self) -> None:
        """展开或收起技术详情。"""
        if self._detail_box is None or self._toggle is None:
            return
        visible = self._detail_box.isHidden()
        self._detail_box.setVisible(visible)
        self._toggle.setText("收起技术详情 ⌃" if visible else "查看技术详情 ⌄")
        self.adjustSize()

    def _on_copy_detail(self) -> None:
        """复制技术详情并给出短暂反馈。"""
        if self._copy_button is None:
            return
        QApplication.clipboard().setText(self._detail)
        self._copy_button.setText("已复制")
        QTimer.singleShot(1500, lambda: self._copy_button.setText("复制详情"))

    # ------------------------------------------------------------------ 拖拽
    def mousePressEvent(self, event: Any) -> None:
        """记录拖拽起点。"""
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:
        """按住左键拖动窗口。"""
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:
        """结束拖拽。"""
        self._drag_offset = None
        super().mouseReleaseEvent(event)


def _show(
    parent: QWidget | None,
    title: str,
    message: str,
    tone: str,
    detail: str,
    ok_text: str,
) -> None:
    """构建并弹出单按钮提示。"""
    dialog = MessageDialog(parent, title=title, message=message, tone=tone, detail=detail)
    dialog.add_button(
        ok_text, object_name="Primary", result=QDialog.DialogCode.Accepted, default=True
    )
    dialog.exec()


__all__ = ["MessageDialog"]
