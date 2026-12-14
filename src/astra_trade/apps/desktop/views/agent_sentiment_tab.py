"""Agent 配置页签 4：舆情与免费数据源管理子组件。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from astra_trade.apps.desktop.services.api_task import run_api_task
from astra_trade.apps.desktop.utils.error_formatter import format_api_error
from astra_trade.apps.desktop.viewmodels.context import DesktopContext
from astra_trade.apps.desktop.widgets.forms import Field, FieldGrid
from astra_trade.apps.desktop.widgets.loading import LoadingButton
from astra_trade.apps.desktop.widgets.master_list import MasterListItem
from astra_trade.apps.desktop.widgets.panel import Panel
from astra_trade.apps.desktop.widgets.toast import show_toast


class AgentSentimentTab(QWidget):
    """集中管理免费舆情数据源开关、采集周期、免费 Key、预算与保留天数。"""

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """初始化舆情与数据源配置页签。"""
        super().__init__(parent)
        self.context = context
        self._sources: dict[str, dict[str, Any]] = {}
        self._source_items: dict[str, MasterListItem] = {}
        self._current_id: str = ""

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 8, 0, 0)
        root.setSpacing(14)

        self.list_panel = Panel("免费数据源", "点击左侧条目配置周期、预算或 Key", self)
        self.list_panel.setFixedWidth(260)
        self._list_layout = QVBoxLayout()
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(6)
        self.list_panel.add_layout(self._list_layout)
        self.list_panel.add_stretch(1)
        root.addWidget(self.list_panel)

        self.form_panel = Panel("数据源参数", "API Key 采用本地 Fernet 加密存储", self)
        self.enabled_check = QCheckBox("启用该数据源", self.form_panel)
        self.interval_spin = QSpinBox(self.form_panel)
        self.interval_spin.setRange(0, 86400)
        self.interval_spin.setSuffix(" 秒")
        self.interval_spin.setFixedHeight(34)

        self.monthly_budget_spin = QSpinBox(self.form_panel)
        self.monthly_budget_spin.setRange(0, 100_000)
        self.monthly_budget_spin.setSuffix(" 次/月")
        self.monthly_budget_spin.setFixedHeight(34)

        self.retention_raw_spin = QSpinBox(self.form_panel)
        self.retention_raw_spin.setRange(1, 30)
        self.retention_raw_spin.setValue(3)
        self.retention_raw_spin.setSuffix(" 天")
        self.retention_raw_spin.setFixedHeight(34)

        self.retention_summary_spin = QSpinBox(self.form_panel)
        self.retention_summary_spin.setRange(1, 365)
        self.retention_summary_spin.setValue(30)
        self.retention_summary_spin.setSuffix(" 天")
        self.retention_summary_spin.setFixedHeight(34)

        self.api_key_input = QLineEdit(self.form_panel)
        self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_input.setPlaceholderText("免 Key 源留空；已有密钥时留空表示保持不变")
        self.api_key_input.setFixedHeight(34)

        self.feeds_edit = QPlainTextEdit(self.form_panel)
        self.feeds_edit.setPlaceholderText("RSS 订阅源地址（每行一个，仅 RSS 类型有效）")
        self.feeds_edit.setMaximumHeight(96)

        grid = FieldGrid(columns=2, parent=self.form_panel)
        grid.add(Field("状态", self.enabled_check, width=0, parent=self.form_panel))
        grid.add(Field("采集周期", self.interval_spin, width=0, parent=self.form_panel))
        grid.add(Field("月度预算上限", self.monthly_budget_spin, width=0, parent=self.form_panel))
        grid.add(Field("完整正文保留", self.retention_raw_spin, width=0, parent=self.form_panel))
        grid.add(
            Field("摘要/快照保留", self.retention_summary_spin, width=0, parent=self.form_panel)
        )
        self.form_panel.add_widget(grid)
        self.form_panel.add_widget(
            Field("API Key", self.api_key_input, width=0, parent=self.form_panel)
        )
        self.form_panel.add_widget(
            Field("RSS 订阅地址", self.feeds_edit, width=0, parent=self.form_panel)
        )

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 6, 0, 0)
        self.hint_label = QLabel(
            "完整新闻正文默认保留 3 天，摘要与态势简报默认保留 30 天", self.form_panel
        )
        self.hint_label.setObjectName("Muted")
        footer.addWidget(self.hint_label, 1)
        self.save_btn = LoadingButton(
            "保存数据源", self.form_panel, color=self.context.theme.tokens.on_accent
        )
        self.save_btn.setObjectName("Primary")
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.clicked.connect(self._save_current)
        footer.addWidget(self.save_btn)
        self.form_panel.add_layout(footer)
        self.form_panel.add_stretch(1)
        root.addWidget(self.form_panel, 1)

    def load_sources(self) -> None:
        """从 Supervisor 异步加载免费舆情数据源配置。"""
        run_api_task(
            self,
            self.context.api_client.intel_sources,
            on_success=self._apply_sources,
            on_error=lambda _exc: None,
        )

    def _apply_sources(self, items: list[dict[str, Any]]) -> None:
        """填充数据源列表并选中第一项。"""
        while self._list_layout.count():
            child = self._list_layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.deleteLater()
        self._sources.clear()
        self._source_items.clear()

        for item in items:
            sid = str(item.get("source_id") or "")
            if not sid:
                continue
            self._sources[sid] = item
            row = MasterListItem(sid, f"{sid} ({item.get('kind', '')})", self.list_panel)
            enabled = bool(item.get("enabled", True))
            row.set_status("已启用" if enabled else "未启用", "success" if enabled else "neutral")
            row.clicked.connect(self._select_source)
            self._list_layout.addWidget(row)
            self._source_items[sid] = row

        if self._current_id in self._sources:
            self._select_source(self._current_id)
        elif items:
            self._select_source(str(items[0]["source_id"]))

    def _select_source(self, source_id: str) -> None:
        """切换右侧表单到指定数据源。"""
        item = self._sources.get(source_id)
        if item is None:
            return
        self._current_id = source_id
        for sid, widget in self._source_items.items():
            widget.set_selected(sid == source_id)
        self.form_panel.title_label.setText(f"数据源：{source_id}")
        self.enabled_check.setChecked(bool(item.get("enabled", True)))
        self.interval_spin.setValue(int(item.get("interval_seconds") or 0))
        self.monthly_budget_spin.setValue(int(item.get("monthly_budget") or 0))
        self.retention_raw_spin.setValue(int(item.get("retention_raw_days") or 3))
        self.retention_summary_spin.setValue(int(item.get("retention_summary_days") or 30))
        hint = str(item.get("api_key_hint") or "")
        self.api_key_input.clear()
        self.api_key_input.setPlaceholderText(
            f"已配置 ({hint})，留空保持不变" if hint else "免 Key 源留空；填写后加密保存"
        )
        options = item.get("options") or {}
        feeds = options.get("feeds") or []
        self.feeds_edit.setPlainText("\n".join(str(f) for f in feeds))

    def _save_current(self) -> None:
        """保存当前选中的数据源配置。"""
        if not self._current_id:
            return
        current = self._sources[self._current_id]
        options = dict(current.get("options") or {})
        if current.get("provider") == "rss":
            options["feeds"] = [
                line.strip() for line in self.feeds_edit.toPlainText().splitlines() if line.strip()
            ]
        payload: dict[str, Any] = {
            "provider": current.get("provider", "rss"),
            "kind": current.get("kind", "news"),
            "enabled": self.enabled_check.isChecked(),
            "interval_seconds": self.interval_spin.value(),
            "monthly_budget": self.monthly_budget_spin.value(),
            "retention_raw_days": self.retention_raw_spin.value(),
            "retention_summary_days": self.retention_summary_spin.value(),
            "options": options,
        }
        key_val = self.api_key_input.text().strip()
        if key_val:
            payload["api_key"] = key_val

        self.save_btn.set_loading(True)

        def on_ok(updated: dict[str, Any]) -> None:
            self.save_btn.set_loading(False)
            self._sources[self._current_id] = updated
            self._apply_sources(list(self._sources.values()))
            show_toast(self, "数据源配置已保存", self.context.theme.tokens, level="success")

        def on_err(exc: Exception) -> None:
            self.save_btn.set_loading(False)
            show_toast(self, format_api_error(exc), self.context.theme.tokens, level="error")

        run_api_task(
            self,
            lambda: self.context.api_client.save_intel_source(self._current_id, payload),
            on_success=on_ok,
            on_error=on_err,
        )


__all__ = ["AgentSentimentTab"]
