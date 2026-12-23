"""对话输入框组件：支持拖拽上传、Enter 发送 / Shift+Enter 换行 / Esc 停止生成。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QKeyEvent
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class _PromptEdit(QPlainTextEdit):
    """处理 Enter/Shift+Enter/Esc 与文件拖放的输入文本框。"""

    submit_requested = Signal()
    cancel_requested = Signal()
    file_dropped = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setPlaceholderText("输入问题…（Enter 发送，Shift+Enter 换行，Esc 停止，支持拖入文件）")
        self.setFixedHeight(76)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
            event.accept()
            return
        if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                super().keyPressEvent(event)
                return
            self.submit_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        mime = event.mimeData()
        if mime is not None and mime.hasUrls():
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        mime = event.mimeData()
        if mime is not None and mime.hasUrls():
            for url in mime.urls():
                local = url.toLocalFile()
                if local:
                    self.file_dropped.emit(local)
            event.acceptProposedAction()
            return
        super().dropEvent(event)


class ChatInput(QFrame):
    """底部输入区：附件栏、多行输入、上传与发送/停止按钮。"""

    send_requested = Signal(str)
    stop_requested = Signal()
    upload_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        """创建对话输入栏。"""
        super().__init__(parent)
        self.setObjectName("SubCard")
        self._generating = False
        self._attachments: list[dict[str, str]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        self._att_row = QHBoxLayout()
        self._att_row.setContentsMargins(0, 0, 0, 0)
        self._att_row.setSpacing(6)
        layout.addLayout(self._att_row)

        self.editor = _PromptEdit(self)
        self.editor.submit_requested.connect(self._on_submit)
        self.editor.cancel_requested.connect(self._on_escape)
        self.editor.file_dropped.connect(self.upload_requested.emit)
        layout.addWidget(self.editor)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(8)
        self.attach_btn = QPushButton("上传附件", self)
        self.attach_btn.setObjectName("Ghost")
        self.attach_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.attach_btn.clicked.connect(self._pick_file)
        bar.addWidget(self.attach_btn)

        self.hint_label = QLabel("只读模式 · 写操作与改参数将在后续阶段启用", self)
        self.hint_label.setObjectName("Muted")
        bar.addWidget(self.hint_label, 1)

        self.stop_btn = QPushButton("停止生成", self)
        self.stop_btn.setObjectName("Danger")
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        self.stop_btn.hide()
        bar.addWidget(self.stop_btn)

        self.send_btn = QPushButton("发送", self)
        self.send_btn.setObjectName("Primary")
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.clicked.connect(self._on_submit)
        bar.addWidget(self.send_btn)
        layout.addLayout(bar)

    def set_generating(self, generating: bool) -> None:
        """切换发送/停止按钮状态。"""
        self._generating = bool(generating)
        self.send_btn.setVisible(not self._generating)
        self.stop_btn.setVisible(self._generating)

    def set_attachments(self, items: list[dict[str, str]]) -> None:
        """刷新已关联附件标签。"""
        self._attachments = list(items)
        while self._att_row.count():
            item = self._att_row.takeAt(0)
            if item and item.widget() is not None:
                item.widget().deleteLater()
        for att in self._attachments:
            lbl = QLabel(f"📎 {att.get('filename') or '附件'}", self)
            lbl.setObjectName("MetaPill")
            self._att_row.addWidget(lbl)
        if self._attachments:
            self._att_row.addStretch(1)

    def _on_submit(self) -> None:
        if self._generating:
            return
        text = self.editor.toPlainText().strip()
        if not text:
            return
        self.editor.clear()
        self.send_requested.emit(text)

    def _on_escape(self) -> None:
        if self._generating:
            self.stop_requested.emit()

    def _pick_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择要上传的文档",
            "",
            "文档 (*.md *.txt *.csv *.json *.xlsx *.docx *.pdf)",
        )
        if file_path and Path(file_path).exists():
            self.upload_requested.emit(file_path)


__all__ = ["ChatInput"]
