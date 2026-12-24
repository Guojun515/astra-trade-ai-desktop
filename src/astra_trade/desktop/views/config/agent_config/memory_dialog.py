"""对话长期记忆新增/编辑弹窗。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.common.combo import ComboBox

MEMORY_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("output_format", "输出格式"),
    ("preference", "分析偏好"),
    ("trading_habit", "交易习惯"),
    ("constraint", "约束规则"),
)
MEMORY_CATEGORY_LABELS: dict[str, str] = dict(MEMORY_CATEGORIES)


class MemoryEditorDialog(QDialog):
    """新增或编辑单条用户长期记忆（全局或当前账户作用域）。"""

    def __init__(
        self,
        *,
        memory: dict[str, Any] | None = None,
        account_id: int = 0,
        account_label: str = "",
        parent: QWidget | None = None,
    ) -> None:
        """创建记忆编辑弹窗。"""
        super().__init__(parent)
        self._account_id = int(account_id or 0)
        self.setWindowTitle("编辑记忆" if memory else "新增记忆")
        self.setMinimumWidth(460)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        row_meta = QHBoxLayout()
        row_meta.setSpacing(10)

        cat_col = QVBoxLayout()
        cat_col.setSpacing(4)
        cat_col.addWidget(QLabel("分类", self))
        self.category_combo = ComboBox(self)
        for code, label in MEMORY_CATEGORIES:
            self.category_combo.addItem(label, code)
        cat_col.addWidget(self.category_combo)
        row_meta.addLayout(cat_col, 1)

        scope_col = QVBoxLayout()
        scope_col.setSpacing(4)
        scope_col.addWidget(QLabel("作用域", self))
        self.scope_combo = ComboBox(self)
        self.scope_combo.addItem("全局（所有对话生效）", "global")
        if self._account_id > 0:
            acc_text = account_label or f"账户 #{self._account_id}"
            self.scope_combo.addItem(f"当前账户（{acc_text}）", "account")
        scope_col.addWidget(self.scope_combo)
        row_meta.addLayout(scope_col, 1)
        root.addLayout(row_meta)

        root.addWidget(QLabel("记忆内容（将注入对话系统提示词，不能覆盖 L4 安全底线）", self))
        self.content_edit = QPlainTextEdit(self)
        self.content_edit.setPlaceholderText(
            "例如：优先使用表格汇总关键指标；汇报风险时先列最大回撤与止损距离…"
        )
        self.content_edit.setFixedHeight(108)
        root.addWidget(self.content_edit)

        self.enabled_cb = QCheckBox("启用此条记忆", self)
        self.enabled_cb.setChecked(True)
        root.addWidget(self.enabled_cb)

        self.error_label = QLabel("", self)
        self.error_label.setObjectName("DangerText")
        self.error_label.hide()
        root.addWidget(self.error_label)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addStretch(1)
        cancel_btn = QPushButton("取消", self)
        cancel_btn.setObjectName("Ghost")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存", self)
        save_btn.setObjectName("Primary")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._on_save)
        btns.addWidget(cancel_btn)
        btns.addWidget(save_btn)
        root.addLayout(btns)

        if isinstance(memory, dict):
            cat = str(memory.get("category") or "preference")
            idx = self.category_combo.findData(cat)
            if idx >= 0:
                self.category_combo.setCurrentIndex(idx)
            scope = str(memory.get("scope") or "global")
            sidx = self.scope_combo.findData(scope)
            if sidx >= 0:
                self.scope_combo.setCurrentIndex(sidx)
            self.content_edit.setPlainText(str(memory.get("content") or ""))
            self.enabled_cb.setChecked(bool(memory.get("enabled", True)))

    def _on_save(self) -> None:
        if not self.content_edit.toPlainText().strip():
            self.error_label.setText("记忆内容不能为空")
            self.error_label.show()
            return
        self.error_label.hide()
        self.accept()

    def payload(self) -> dict[str, Any]:
        """返回提交给 ``/api/chat/memories`` 的载荷。"""
        scope = str(self.scope_combo.currentData() or "global")
        return {
            "category": str(self.category_combo.currentData() or "preference"),
            "scope": scope,
            "account_id": self._account_id if scope == "account" else 0,
            "content": self.content_edit.toPlainText().strip(),
            "enabled": self.enabled_cb.isChecked(),
        }


__all__ = ["MEMORY_CATEGORIES", "MEMORY_CATEGORY_LABELS", "MemoryEditorDialog"]
