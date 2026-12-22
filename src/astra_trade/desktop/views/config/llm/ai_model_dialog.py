"""模型配置对话框。"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.common.forms import (
    dialog_buttons,
    dialog_header,
    form_row,
    style_form,
)


class AIModelDialog(QDialog):
    """新增或编辑供应商下的一个模型。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        provider_id: str,
        provider_name: str = "",
        model: dict[str, Any] | None = None,
    ) -> None:
        """创建对话框。

        Args:
            parent: 父控件。
            provider_id: 模型所属供应商。
            provider_name: 供应商展示名称，仅用于标题提示。
            model: 编辑态的模型数据；``None`` 表示新增。
        """
        super().__init__(parent)
        self._provider_id = provider_id
        self._model = model or {}
        title = "编辑模型" if model else "新增模型"
        self.setWindowTitle(title)
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        dialog_header(
            layout,
            title,
            f"所属供应商：{provider_name or provider_id}",
            self,
        )
        form = QFormLayout()

        self.model_name = QLineEdit(self)
        self.model_name.setPlaceholderText("deepseek-chat")
        self.display_name = QLineEdit(self)
        self.display_name.setPlaceholderText("留空则使用模型名称")
        self.max_tokens = QSpinBox(self)
        self.max_tokens.setRange(16, 1_000_000)
        self.max_tokens.setValue(int(self._model.get("max_tokens", 4096)))
        self.temperature = QDoubleSpinBox(self)
        self.temperature.setRange(0, 2)
        self.temperature.setSingleStep(0.1)
        self.temperature.setValue(float(self._model.get("temperature", 0.2)))
        self.enabled = QCheckBox("启用", self)
        self.enabled.setChecked(bool(self._model.get("enabled", True)))
        self.is_default = QCheckBox("设为默认模型", self)
        self.is_default.setChecked(bool(self._model.get("is_default", False)))

        self.model_name_label = form_row(form, "模型名称", self.model_name, required=True)
        form.addRow("展示名称", self.display_name)
        form.addRow("最大 Tokens", self.max_tokens)
        form.addRow("Temperature", self.temperature)
        form.addRow("", self.enabled)
        form.addRow("", self.is_default)
        style_form(form)
        layout.addLayout(form)

        dialog_buttons(
            layout,
            accept_text="保存",
            on_accept=self.accept,
            on_reject=self.reject,
            parent=self,
        )

        if model:
            self.model_name.setText(str(model.get("model_name", "")))
            self.display_name.setText(str(model.get("display_name", "")))

    def payload(self) -> dict[str, Any]:
        """生成 API 请求体。"""
        extra = self._model.get("extra")
        payload: dict[str, Any] = {
            "provider_id": self._provider_id,
            "model_name": self.model_name.text().strip(),
            "display_name": self.display_name.text().strip(),
            "max_tokens": self.max_tokens.value(),
            "temperature": self.temperature.value(),
            "enabled": self.enabled.isChecked(),
            "is_default": self.is_default.isChecked(),
            "extra": dict(extra) if isinstance(extra, dict) else {},
        }
        if self._model.get("model_id"):
            payload["model_id"] = self._model["model_id"]
        return payload


__all__ = ["AIModelDialog"]
