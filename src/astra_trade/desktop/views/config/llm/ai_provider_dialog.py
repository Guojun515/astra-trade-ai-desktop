"""模型供应商配置对话框。"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.common.forms import (
    dialog_buttons,
    dialog_header,
    form_row,
    style_form,
)


class AIProviderDialog(QDialog):
    """新增模型供应商。

    只维护连接信息与凭证；具体模型在「模型列表」中维护。
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        provider: dict[str, Any] | None = None,
    ) -> None:
        """创建对话框。"""
        super().__init__(parent)
        self._provider = provider or {}
        self.setWindowTitle("编辑模型供应商" if provider else "新增模型供应商")
        self.setMinimumWidth(500)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        dialog_header(
            layout,
            "编辑模型供应商" if provider else "新增模型供应商",
            "当前版本仅支持 OpenAI 兼容协议；模型在供应商配置完成后单独添加。",
            self,
        )
        form = QFormLayout()

        self.name = QLineEdit(self)
        self.name.setPlaceholderText("例如：DeepSeek / OpenAI 兼容服务")
        self.base_url = QLineEdit(self)
        self.base_url.setPlaceholderText("https://api.deepseek.com")
        self.api_key = QLineEdit(self)
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText(
            "留空表示保持现有 Key"
            if provider and provider.get("has_api_key")
            else "API Key / 本地服务可留空"
        )
        self.timeout = QDoubleSpinBox(self)
        self.timeout.setRange(1, 600)
        self.timeout.setValue(float(self._provider.get("timeout_seconds", 30)))
        self.enabled = QCheckBox("启用", self)
        self.enabled.setChecked(bool(self._provider.get("enabled", True)))

        self.name_label = form_row(form, "名称", self.name, required=True)
        self.base_url_label = form_row(form, "Base URL", self.base_url, required=True)
        # 本地服务可以不填 Key，因此不打星号。
        form.addRow("API Key", self.api_key)
        form.addRow("超时秒数", self.timeout)
        form.addRow("", self.enabled)
        style_form(form)
        layout.addLayout(form)

        dialog_buttons(
            layout,
            accept_text="保存",
            on_accept=self.accept,
            on_reject=self.reject,
            parent=self,
        )

        if provider:
            self.name.setText(str(provider.get("name", "")))
            self.base_url.setText(str(provider.get("base_url", "")))

    def payload(self) -> dict[str, Any]:
        """生成 API 请求体。"""
        extra = self._provider.get("extra")
        payload: dict[str, Any] = {
            "name": self.name.text().strip() or "Custom Provider",
            # 协议类型由系统固定为 OpenAI 兼容，不再由表单选择。
            "provider_type": "openai_compatible",
            "base_url": self.base_url.text().strip(),
            "timeout_seconds": self.timeout.value(),
            "enabled": self.enabled.isChecked(),
            "extra": dict(extra) if isinstance(extra, dict) else {},
        }
        if self._provider.get("provider_id"):
            payload["provider_id"] = self._provider["provider_id"]
        key = self.api_key.text().strip()
        if key:
            payload["api_key"] = key
        return payload


__all__ = ["AIProviderDialog"]
