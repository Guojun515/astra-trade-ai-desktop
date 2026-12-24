"""关闭窗口选择对话框。"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.common.forms import dialog_header


@dataclass(frozen=True, slots=True)
class CloseDecision:
    """用户关闭选择。

    Attributes:
        action: ``background`` 或 ``exit``。
        remember: 是否不再提醒。
    """

    action: str
    remember: bool


class CloseDialog(QDialog):
    """关闭行为选择：最小化到托盘 / 退出 / 不再提醒。"""

    def __init__(
        self,
        parent: QWidget | None,
        *,
        can_background: bool,
        default_action: str = "background",
    ) -> None:
        """创建对话框。"""
        super().__init__(parent)
        self.setWindowTitle("关闭 AstraTrade AI")
        self.setModal(True)
        self.setFixedWidth(560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        dialog_header(
            layout,
            "关闭 AstraTrade AI",
            "关闭窗口不会中断后台交易；如需停止请使用全局停止或退出程序。",
            self,
        )

        self.background_radio = QRadioButton("最小化到托盘", self)
        self.background_radio.setObjectName("OptionCard")
        self.exit_radio = QRadioButton("退出", self)
        self.exit_radio.setObjectName("OptionCard")
        if can_background:
            layout.addWidget(self.background_radio)
        layout.addWidget(self.exit_radio)

        remember_row = QHBoxLayout()
        self.remember_checkbox = QCheckBox("不再提醒", self)
        remember_row.addWidget(self.remember_checkbox)
        remember_row.addStretch(1)
        layout.addSpacing(10)
        layout.addLayout(remember_row)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        cancel = QPushButton("取消", self)
        confirm = QPushButton("确认", self)
        confirm.setObjectName("Primary")
        cancel.clicked.connect(self.reject)
        confirm.clicked.connect(self.accept)
        button_row.addWidget(cancel)
        button_row.addWidget(confirm)
        layout.addLayout(button_row)

        if can_background and default_action == "background":
            self.background_radio.setChecked(True)
        elif can_background:
            self.exit_radio.setChecked(True)
        else:
            self.exit_radio.setChecked(True)

    def decision(self) -> CloseDecision:
        """返回当前选择。"""
        action = "exit" if self.exit_radio.isChecked() else "background"
        return CloseDecision(action=action, remember=self.remember_checkbox.isChecked())

    @classmethod
    def ask(
        cls,
        parent: QWidget | None,
        *,
        can_background: bool,
        default_action: str,
    ) -> CloseDecision | None:
        """显示对话框；取消时返回 None。

        Note:
            不要设置 ``WA_DeleteOnClose``：它会让对话框和子控件在
            ``exec()`` 返回前就被销毁，随后读单选项会抛
            ``Internal C++ object already deleted``。改由 finally 延迟释放。
        """
        dialog = cls(
            parent,
            can_background=can_background,
            default_action=default_action,
        )
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return None
            return dialog.decision()
        finally:
            dialog.deleteLater()


__all__ = ["CloseDecision", "CloseDialog"]
