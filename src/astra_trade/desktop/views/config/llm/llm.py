"""模型配置页面：左侧供应商列表 + 右侧模型列表 / 供应商配置双页签。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.components.common.alert_banner import AlertBanner
from astra_trade.desktop.components.common.confirm_dialog import confirm, error
from astra_trade.desktop.components.common.data_table import Column, DataTable
from astra_trade.desktop.components.common.forms import Field, FieldGrid
from astra_trade.desktop.components.common.inline_actions import InlineAction, InlineActionsCell
from astra_trade.desktop.components.common.loading import LoadingButton, LoadingOverlay
from astra_trade.desktop.components.common.master_list import MasterListItem
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.components.common.underline_tabs import UnderlineTabs
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.views.base import BasePage
from astra_trade.desktop.views.config.llm.ai_model_dialog import AIModelDialog
from astra_trade.desktop.views.config.llm.ai_provider_dialog import AIProviderDialog


class LlmPage(BasePage):
    """纯大模型基础设施管理：供应商连接与可用模型池。"""

    account_scoped = False

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建模型配置页面。"""
        super().__init__(
            "模型配置",
            "管理大模型供应商连接与可用模型池；任务绑定已移至「Agent 配置」。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._providers: list[dict[str, Any]] = []
        self._models: list[dict[str, Any]] = []
        self._selected_provider_id = ""
        self._config_dirty = False
        self._applying = False
        self._busy_count = 0

        refresh = LoadingButton("刷新", self, color=tokens.muted)
        refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh.setIcon(make_icon("refresh", tokens.muted, size=15))
        refresh.setIconSize(QSize(15, 15))
        refresh.clicked.connect(self._refresh_with_loading)
        self.register_refresh_button(refresh)
        self.add_header_action(refresh)

        add_provider_btn = QPushButton("+ 新增供应商", self)
        add_provider_btn.setObjectName("Primary")
        add_provider_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_provider_btn.clicked.connect(self.add_provider)
        self.add_header_action(add_provider_btn)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)

        # 左侧：模型供应商主列表（260px）-----------------------------------
        self.list_panel = Panel("模型供应商", "点击切换供应商", self)
        self.list_panel.setFixedWidth(260)
        self.search_input = QLineEdit(self.list_panel)
        self.search_input.setPlaceholderText("搜索供应商…")
        self.search_input.textChanged.connect(lambda _: self._render_providers())
        self.list_panel.add_widget(self.search_input)
        self._provider_list_layout = QVBoxLayout()
        self._provider_list_layout.setContentsMargins(0, 4, 0, 0)
        self._provider_list_layout.setSpacing(6)
        self.list_panel.add_layout(self._provider_list_layout)
        self.list_panel.add_stretch(1)
        body.addWidget(self.list_panel)

        # 右侧：模型列表 / 供应商配置（仅 2 个一级下划线页签）---------------
        right_panel = Panel("", "", self)
        self.tabs = UnderlineTabs(["模型列表", "供应商配置"], right_panel)
        self.tabs.changed.connect(self._switch_tab)

        self.test_conn_btn = LoadingButton("测试连通", right_panel, color=tokens.accent)
        self.test_conn_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_conn_btn.clicked.connect(self.test_provider)
        self.add_model_btn = QPushButton("+ 新增模型", right_panel)
        self.add_model_btn.setObjectName("Primary")
        self.add_model_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_model_btn.clicked.connect(self.add_model)
        self.tabs.add_trailing_widget(self.test_conn_btn)
        self.tabs.add_trailing_widget(self.add_model_btn)
        right_panel.add_widget(self.tabs)

        self.stack = QStackedWidget(right_panel)
        right_panel.add_widget(self.stack, 1)

        # 页签 1：模型列表
        self.models_table = DataTable(
            [
                Column("模型名称"),
                Column("模型标识", resize=QHeaderView.ResizeMode.Fixed, width=180),
                Column("默认", resize=QHeaderView.ResizeMode.Fixed, width=72),
                Column("状态", resize=QHeaderView.ResizeMode.Fixed, width=84),
                Column("操作", resize=QHeaderView.ResizeMode.Fixed, width=210),
            ],
            self.stack,
            sortable=False,
            compact=True,
        )
        self.models_table.set_empty_state("暂无模型", "点击右上角「+ 新增模型」添加该供应商的模型")
        self.stack.addWidget(self.models_table)

        # 页签 2：供应商配置
        config_tab = QWidget(self.stack)
        cfg_layout = QVBoxLayout(config_tab)
        cfg_layout.setContentsMargins(0, 12, 0, 0)
        cfg_layout.setSpacing(12)

        self.missing_key_banner = AlertBanner(
            "该供应商尚未配置 API Key，请补全连接信息后保存。",
            "warning",
            config_tab,
        )
        self.missing_key_banner.hide()
        cfg_layout.addWidget(self.missing_key_banner)

        grid = FieldGrid(columns=2, parent=config_tab)
        self.provider_name = QLineEdit(config_tab)
        self.base_url = QLineEdit(config_tab)
        self.base_url.setPlaceholderText("https://api.deepseek.com")
        self.api_key = QLineEdit(config_tab)
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText("留空保持已保存密钥不变")
        self.timeout_seconds = QSpinBox(config_tab)
        self.timeout_seconds.setRange(5, 300)
        self.timeout_seconds.setValue(30)
        self.timeout_seconds.setSuffix(" 秒")

        key_wrap = QWidget(config_tab)
        key_row = QHBoxLayout(key_wrap)
        key_row.setContentsMargins(0, 0, 0, 0)
        key_row.setSpacing(6)
        key_row.addWidget(self.api_key, 1)
        copy_btn = QPushButton("复制", key_wrap)
        copy_btn.setObjectName("Ghost")
        copy_btn.clicked.connect(self._copy_api_key)
        self.toggle_key_btn = QPushButton("显示", key_wrap)
        self.toggle_key_btn.setObjectName("Ghost")
        self.toggle_key_btn.clicked.connect(self._toggle_key_visible)
        key_row.addWidget(copy_btn)
        key_row.addWidget(self.toggle_key_btn)

        grid.add(Field("供应商名称", self.provider_name, width=0, parent=config_tab))
        grid.add(Field("Base URL", self.base_url, width=0, parent=config_tab))
        grid.add(Field("API Key", key_wrap, width=0, parent=config_tab))
        grid.add(Field("超时秒数", self.timeout_seconds, width=0, parent=config_tab))
        cfg_layout.addWidget(grid)

        self.enabled_check = QCheckBox("启用该供应商", config_tab)
        cfg_layout.addWidget(self.enabled_check)
        cfg_layout.addStretch(1)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        self.config_hint = QLabel("修改后点击保存生效", config_tab)
        self.config_hint.setObjectName("Muted")
        footer.addWidget(self.config_hint, 1)
        delete_btn = QPushButton("删除供应商", config_tab)
        delete_btn.setObjectName("Ghost")
        delete_btn.setProperty("tone", "danger")
        delete_btn.clicked.connect(self.delete_provider)
        self.save_config_btn = LoadingButton("保存配置", config_tab, color=tokens.on_accent)
        self.save_config_btn.setObjectName("Primary")
        self.save_config_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_config_btn.clicked.connect(self.save_config)
        footer.addWidget(delete_btn)
        footer.addWidget(self.save_config_btn)
        cfg_layout.addLayout(footer)
        self.stack.addWidget(config_tab)
        self.overlay = LoadingOverlay(right_panel, text="正在处理…", color=tokens.accent)

        body.addWidget(right_panel, 1)
        self.content.addLayout(body, 1)

        for widget in (self.provider_name, self.base_url, self.api_key):
            widget.textChanged.connect(self._mark_dirty)
        self.timeout_seconds.valueChanged.connect(self._mark_dirty)
        self.enabled_check.toggled.connect(self._mark_dirty)

    def _begin_busy(self, text: str) -> None:
        """显示耗时操作遮罩，支持并发计数避免相互覆盖提前关闭。"""
        self._busy_count += 1
        self.overlay.show_overlay(text)

    def _end_busy(self) -> None:
        """结束一次耗时操作，计数归零后隐藏遮罩。"""
        self._busy_count = max(0, self._busy_count - 1)
        if self._busy_count == 0:
            self.overlay.hide_overlay()

    def _switch_tab(self, name: str) -> None:
        """切换模型列表 / 供应商配置页签。"""
        self.stack.setCurrentIndex(0 if name == "模型列表" else 1)

    def _mark_dirty(self, *_args: Any) -> None:
        """标记供应商配置表单存在未保存修改。"""
        if self._applying:
            return
        self._config_dirty = True
        self.config_hint.setText("有未保存的修改，请点击「保存配置」")

    def fetch_data(self, client: BackendApiClient) -> dict[str, Any]:
        """后台读取模型供应商与模型列表。"""
        return {
            "providers": client.ai_providers(),
            "models": client.ai_models(),
        }

    def apply_data(self, data: Any) -> None:
        """刷新左侧供应商列表与右侧视图。"""
        if not isinstance(data, dict):
            return
        self._providers = [item for item in (data.get("providers") or []) if isinstance(item, dict)]
        self._models = [item for item in (data.get("models") or []) if isinstance(item, dict)]
        if not any(p.get("provider_id") == self._selected_provider_id for p in self._providers):
            self._selected_provider_id = (
                str(self._providers[0].get("provider_id") or "") if self._providers else ""
            )
        self._render_providers()
        self._render_models()
        if not self._config_dirty:
            self._render_config()

    def _selected_provider(self) -> dict[str, Any] | None:
        """返回当前选中的供应商记录。"""
        for item in self._providers:
            if item.get("provider_id") == self._selected_provider_id:
                return item
        return None

    def _select_provider(self, provider_id: str) -> None:
        """切换选中供应商。"""
        self._selected_provider_id = provider_id
        self._config_dirty = False
        self._render_providers()
        self._render_models()
        self._render_config()

    def _render_providers(self) -> None:
        """重绘左侧供应商卡片列表。"""
        while self._provider_list_layout.count():
            child = self._provider_list_layout.takeAt(0)
            widget = child.widget() if child is not None else None
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        keyword = self.search_input.text().strip().lower()
        for item in self._providers:
            name = str(item.get("name") or item.get("provider_id") or "")
            if keyword and keyword not in name.lower():
                continue
            pid = str(item.get("provider_id") or "")
            count = sum(1 for m in self._models if m.get("provider_id") == pid)
            configured = bool(
                item.get("has_api_key") or item.get("api_key_hint") or item.get("api_key_masked")
            )
            badge_text = "已配置" if configured else "未配置"
            badge_tone = "success" if configured else "neutral"
            row = MasterListItem(pid, name, self.list_panel)
            row.set_status(badge_text, badge_tone)
            row.set_chips([f"{count} 个模型"])
            row.set_selected(pid == self._selected_provider_id)
            row.clicked.connect(self._select_provider)
            self._provider_list_layout.addWidget(row)

    def _render_models(self) -> None:
        """渲染当前供应商下的模型列表。"""
        models = [m for m in self._models if m.get("provider_id") == self._selected_provider_id]
        rows = [
            [
                str(m.get("label") or m.get("model_name") or "--"),
                str(m.get("model_name") or "--"),
                "",
                "",
                "",
            ]
            for m in models
        ]
        self.models_table.set_rows(rows)
        for idx, item in enumerate(models):
            if item.get("is_default"):
                self.models_table.setCellWidget(
                    idx, 2, StatusBadge("默认", "info", self.models_table)
                )
            else:
                self.models_table.setCellWidget(idx, 2, QLabel("—", self.models_table))
            enabled = bool(item.get("enabled", True))
            self.models_table.setCellWidget(
                idx,
                3,
                StatusBadge(
                    "已启用" if enabled else "已停用",
                    "success" if enabled else "neutral",
                    self.models_table,
                ),
            )
            provider = self._selected_provider()
            provider_enabled = bool(provider.get("enabled", True)) if provider else False
            actions = [
                InlineAction("编辑", key="edit"),
                InlineAction("测试", key="test"),
            ]
            if not item.get("is_default") and provider_enabled:
                actions.append(InlineAction("设为默认", key="default"))
            actions.append(InlineAction("删除", key="delete", tone="danger"))
            cell = InlineActionsCell(actions, self.models_table)
            mid = str(item.get("model_id") or "")
            cell.action_triggered.connect(
                lambda action, target=mid: self._on_model_action(action, target)
            )
            self.models_table.setCellWidget(idx, 4, cell)

    def _render_config(self) -> None:
        """把当前选中供应商的配置写入表单。"""
        provider = self._selected_provider()
        self._applying = True
        if provider is None:
            self.provider_name.setText("")
            self.base_url.setText("")
            self.api_key.setText("")
            self.timeout_seconds.setValue(30)
            self.enabled_check.setChecked(False)
            self.missing_key_banner.hide()
        else:
            self.provider_name.setText(str(provider.get("name") or ""))
            self.base_url.setText(str(provider.get("base_url") or ""))
            self.api_key.setText("")
            masked = str(provider.get("api_key_hint") or provider.get("api_key_masked") or "")
            self.api_key.setPlaceholderText(
                f"已配置（{masked}），留空保持不变" if masked else "请输入 API Key"
            )
            self.timeout_seconds.setValue(int(provider.get("timeout_seconds") or 30))
            self.enabled_check.setChecked(bool(provider.get("enabled", True)))
            self.missing_key_banner.setVisible(not bool(provider.get("has_api_key") or masked))
        self.config_hint.setText("修改后点击保存生效")
        self._applying = False

    def _upsert_provider_local(self, provider: dict[str, Any]) -> None:
        """写操作成功后立即把供应商合并进本地列表并重绘。"""
        pid = str(provider.get("provider_id") or "")
        if not pid:
            return
        updated: list[dict[str, Any]] = []
        replaced = False
        for item in self._providers:
            if str(item.get("provider_id") or "") == pid:
                updated.append(provider)
                replaced = True
            else:
                updated.append(item)
        if not replaced:
            updated.append(provider)
        self._providers = updated
        if not any(p.get("provider_id") == self._selected_provider_id for p in self._providers):
            self._selected_provider_id = pid
        self._render_providers()
        self._render_models()
        if not self._config_dirty:
            self._render_config()

    def _upsert_model_local(self, model: dict[str, Any]) -> None:
        """写操作成功后立即把模型合并进本地列表并重绘，不等待异步刷新。"""
        mid = str(model.get("model_id") or "")
        if not mid:
            return
        is_default = bool(model.get("is_default"))
        updated: list[dict[str, Any]] = []
        replaced = False
        for item in self._models:
            if str(item.get("model_id") or "") == mid:
                updated.append(model)
                replaced = True
            elif is_default:
                updated.append({**item, "is_default": False})
            else:
                updated.append(item)
        if not replaced:
            updated.append(model)
        self._models = updated
        self._render_providers()
        self._render_models()

    def add_provider(self) -> None:
        """弹窗新增模型供应商。"""
        dialog = AIProviderDialog(self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        payload = dialog.payload()
        self._begin_busy("正在保存供应商并重载配置…")

        def done(result: Any) -> None:
            self._end_busy()
            if not isinstance(result, dict):
                error(self, "新增供应商失败", "后台未返回有效供应商数据")
                return
            self._selected_provider_id = str(result.get("provider_id") or "")
            self._config_dirty = False
            self._upsert_provider_local(result)
            show_toast(self, "供应商已新增", self.context.theme.tokens, level="success")
            self.refresh(force=True)

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "新增供应商失败", message or "请求失败")

        self.context.fetch_async(lambda client: client.save_ai_provider(payload), done, failed)

    def delete_provider(self) -> None:
        """删除当前供应商（二次确认）。"""
        provider = self._selected_provider()
        if provider is None:
            return
        pid = str(provider.get("provider_id") or "")
        name = str(provider.get("name") or pid)
        if not confirm(
            self,
            "删除供应商",
            f"确定删除「{name}」及其下属全部模型？绑定到该供应商模型的任务将回退默认模型。",
            danger=True,
        ):
            return
        self._begin_busy(f"正在删除供应商「{name}」…")

        def done(result: Any) -> None:
            self._end_busy()
            if result is None:
                error(self, "删除失败", "后台未返回有效结果")
                return
            self._providers = [p for p in self._providers if str(p.get("provider_id") or "") != pid]
            self._models = [m for m in self._models if str(m.get("provider_id") or "") != pid]
            self._selected_provider_id = (
                str(self._providers[0].get("provider_id") or "") if self._providers else ""
            )
            self._config_dirty = False
            self._render_providers()
            self._render_models()
            self._render_config()
            show_toast(self, "供应商已删除", self.context.theme.tokens, level="success")
            self.refresh(force=True)

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "删除失败", message or "请求失败")

        self.context.fetch_async(lambda client: client.delete_ai_provider(pid), done, failed)

    def save_config(self) -> None:
        """保存当前供应商配置。"""
        provider = self._selected_provider()
        if provider is None:
            return
        pid = str(provider.get("provider_id") or "")
        payload: dict[str, Any] = {
            "name": self.provider_name.text().strip(),
            "base_url": self.base_url.text().strip(),
            "timeout_seconds": self.timeout_seconds.value(),
            "enabled": self.enabled_check.isChecked(),
        }
        raw_key = self.api_key.text().strip()
        if raw_key:
            payload["api_key"] = raw_key
        self.save_config_btn.set_loading(True, "保存中...")
        self._begin_busy("正在保存供应商配置…")

        def done(result: Any) -> None:
            self.save_config_btn.set_loading(False)
            self._end_busy()
            if not isinstance(result, dict):
                error(self, "保存失败", "后台未返回有效配置数据")
                return
            self._config_dirty = False
            self.api_key.clear()
            self._upsert_provider_local(result)
            show_toast(self, "供应商配置已保存", self.context.theme.tokens, level="success")
            self.refresh(force=True)

        def failed(message: str) -> None:
            self.save_config_btn.set_loading(False)
            self._end_busy()
            error(self, "保存失败", message or "请求失败")

        self.context.fetch_async(
            lambda client: client.update_ai_provider(pid, payload), done, failed
        )

    def test_provider(self) -> None:
        """测试当前供应商连通性。"""
        provider = self._selected_provider()
        if provider is None:
            return
        pid = str(provider.get("provider_id") or "")
        name = str(provider.get("name") or pid)
        self.test_conn_btn.set_loading(True, "测试中...")
        self._begin_busy(f"正在测试供应商「{name}」下的模型…")

        def _run(client: BackendApiClient) -> Any:
            return client.test_ai_provider(pid)

        def _done(result: Any) -> None:
            self.test_conn_btn.set_loading(False)
            self._end_busy()
            payload = result if isinstance(result, dict) else {}
            ok = bool(payload.get("ok", True))
            fallback = "连通正常" if ok else "连通失败"
            msg = str(payload.get("message") or fallback)
            show_toast(
                self,
                f"{name}：{msg}",
                self.context.theme.tokens,
                level="success" if ok else "error",
            )

        def _fail(message: str) -> None:
            self.test_conn_btn.set_loading(False)
            self._end_busy()
            show_toast(
                self,
                f"{name}：{message or '测试失败'}",
                self.context.theme.tokens,
                level="error",
            )

        self.context.fetch_async(_run, _done, _fail)

    def add_model(self) -> None:
        """为当前供应商新增模型。"""
        provider = self._selected_provider()
        if provider is None:
            show_toast(self, "请先选择或新增供应商", self.context.theme.tokens, level="warning")
            return
        dialog = AIModelDialog(
            self,
            provider_id=str(provider.get("provider_id") or ""),
            provider_name=str(provider.get("name") or ""),
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        payload = dialog.payload()
        self._begin_busy("正在保存模型并重载 Agent…")

        def done(result: Any) -> None:
            self._end_busy()
            if not isinstance(result, dict):
                error(self, "新增模型失败", "后台未返回有效模型数据")
                return
            self._upsert_model_local(result)
            if self.tabs.current != "模型列表":
                self.tabs.set_current("模型列表", emit=True)
            show_toast(self, "模型已新增", self.context.theme.tokens, level="success")
            self.refresh(force=True)

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "新增模型失败", message or "请求失败")

        self.context.fetch_async(lambda client: client.save_ai_model(payload), done, failed)

    def _on_model_action(self, action: str, model_id: str) -> None:
        """处理模型行内操作。"""
        target = next((m for m in self._models if m.get("model_id") == model_id), None)
        if target is None:
            return
        name = str(target.get("label") or target.get("model_name") or model_id)
        if action == "edit":
            provider = self._selected_provider()
            dialog = AIModelDialog(
                self,
                provider_id=str(target.get("provider_id") or self._selected_provider_id),
                provider_name=str(provider.get("name") or "") if provider else "",
                model=target,
            )
            if dialog.exec() != dialog.DialogCode.Accepted:
                return
            payload = dialog.payload()
            self._begin_busy(f"正在更新模型「{name}」…")

            def done_edit(result: Any) -> None:
                self._end_busy()
                if not isinstance(result, dict):
                    error(self, "更新失败", "后台未返回有效模型数据")
                    return
                self._upsert_model_local(result)
                show_toast(self, "模型已更新", self.context.theme.tokens, level="success")
                self.refresh(force=True)

            def failed_edit(message: str) -> None:
                self._end_busy()
                error(self, "更新失败", message or "请求失败")

            self.context.fetch_async(
                lambda client: client.update_ai_model(model_id, payload),
                done_edit,
                failed_edit,
            )
        elif action == "default":
            self._begin_busy(f"正在将「{name}」设为默认模型…")

            def done_default(result: Any) -> None:
                self._end_busy()
                if result is None:
                    error(self, "设置失败", "后台未返回有效结果")
                    return
                if isinstance(result, dict) and result.get("model_id"):
                    self._upsert_model_local(result)
                else:
                    self._models = [
                        {**m, "is_default": m.get("model_id") == model_id} for m in self._models
                    ]
                    self._render_providers()
                    self._render_models()
                show_toast(self, "已设为默认模型", self.context.theme.tokens, level="success")
                self.refresh(force=True)

            def failed_default(message: str) -> None:
                self._end_busy()
                error(self, "设置失败", message or "请求失败")

            self.context.fetch_async(
                lambda client: client.set_default_ai_model(model_id),
                done_default,
                failed_default,
            )
        elif action == "test":
            self._begin_busy(f"正在测试模型「{name}」…")

            def done_test(result: Any) -> None:
                self._end_busy()
                payload = result if isinstance(result, dict) else {}
                ok = bool(payload.get("ok"))
                msg = str(payload.get("message") or ("模型测试通过" if ok else "模型测试失败"))
                show_toast(
                    self,
                    f"{name}：{msg}",
                    self.context.theme.tokens,
                    level="success" if ok else "error",
                )

            def failed_test(message: str) -> None:
                self._end_busy()
                show_toast(
                    self,
                    f"{name}：{message or '模型测试失败'}",
                    self.context.theme.tokens,
                    level="error",
                )

            self.context.fetch_async(
                lambda client: client.test_ai_model(model_id),
                done_test,
                failed_test,
            )
        elif action == "delete":
            if not confirm(self, "删除模型", f"确认删除模型「{name}」？", danger=True):
                return
            self._begin_busy(f"正在删除模型「{name}」…")

            def done_delete(result: Any) -> None:
                self._end_busy()
                if result is None:
                    error(self, "删除失败", "后台未返回有效结果")
                    return
                self._models = [m for m in self._models if m.get("model_id") != model_id]
                self._render_providers()
                self._render_models()
                show_toast(self, "模型已删除", self.context.theme.tokens, level="success")
                self.refresh(force=True)

            def failed_delete(message: str) -> None:
                self._end_busy()
                error(self, "删除失败", message or "请求失败")

            self.context.fetch_async(
                lambda client: client.delete_ai_model(model_id),
                done_delete,
                failed_delete,
            )

    def _copy_api_key(self) -> None:
        """复制当前输入框中的 API Key。"""
        text = self.api_key.text().strip()
        clipboard = QApplication.clipboard()
        if text and clipboard is not None:
            clipboard.setText(text)
            show_toast(self, "已复制 API Key", self.context.theme.tokens, level="success")

    def _toggle_key_visible(self) -> None:
        """切换 API Key 明文/掩码显示。"""
        hidden = self.api_key.echoMode() == QLineEdit.EchoMode.Password
        self.api_key.setEchoMode(
            QLineEdit.EchoMode.Normal if hidden else QLineEdit.EchoMode.Password
        )
        self.toggle_key_btn.setText("隐藏" if hidden else "显示")


__all__ = ["LlmPage"]
