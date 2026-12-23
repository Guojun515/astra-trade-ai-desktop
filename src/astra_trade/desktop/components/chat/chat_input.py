"""对话输入框组件：底部通栏圆角输入卡（顶部工具栏 + 自适应多行输入 + 右下角提示与发送）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import (
    QDragEnterEvent,
    QDropEvent,
    QFocusEvent,
    QInputMethodEvent,
    QKeyEvent,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.chat.cards import FlowLayout
from astra_trade.desktop.components.common.combo import ComboBox

_MODE_HINTS: dict[str, tuple[str, str]] = {
    "read_only": ("仅允许查询与分析", "neutral"),
    "ask": ("⚠ 写操作需人工确认", "warning"),
    "auto": ("⚠ 自动执行（受风控约束）", "danger"),
}


class _PromptEdit(QPlainTextEdit):
    """处理 Enter/Shift+Enter/Esc、中文输入法预编辑防重叠与文件拖放的多行输入框。"""

    submit_requested = Signal()
    cancel_requested = Signal()
    file_dropped = Signal(str)

    _PLACEHOLDER = "向 AI 助手提问... (Enter 发送, Shift+Enter 换行, Esc 停止, 支持拖入文件)"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._has_preedit = False
        self.setObjectName("ChatComposerEdit")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAcceptDrops(True)
        self.setPlaceholderText(self._PLACEHOLDER)
        self.setMinimumHeight(52)
        self.setMaximumHeight(140)
        self.setFixedHeight(60)
        self.document().contentsChanged.connect(self._adjust_height)
        self.textChanged.connect(self._sync_placeholder)

    def _sync_placeholder(self) -> None:
        wanted = "" if self._has_preedit else self._PLACEHOLDER
        if self.placeholderText() != wanted:
            self.setPlaceholderText(wanted)

    def inputMethodEvent(self, event: QInputMethodEvent) -> None:
        """中文等 IME 组合预编辑期间临时隐藏占位提示，避免与拼音文字重叠。"""
        has_preedit = bool(event.preeditString())
        if has_preedit != self._has_preedit:
            self._has_preedit = has_preedit
            self._sync_placeholder()
        super().inputMethodEvent(event)
        vp = self.viewport()
        if vp is not None:
            vp.update()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        """失焦时复位预编辑标记并恢复占位文案。"""
        if self._has_preedit:
            self._has_preedit = False
            self._sync_placeholder()
        super().focusOutEvent(event)

    def _adjust_height(self) -> None:
        doc_height = int(self.document().size().height()) + 16
        clamped = max(56, min(140, doc_height))
        if self.height() != clamped:
            self.setFixedHeight(clamped)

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
    """底部通栏输入卡：顶部附件/模式/模型工具栏、自适应输入区、右下角安全提示与发送按钮。"""

    send_requested = Signal(str)
    stop_requested = Signal()
    upload_requested = Signal(str)
    permission_mode_changed = Signal(str)
    model_changed = Signal(str)
    active_skills_changed = Signal(list)
    manage_extensions_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """创建底部通栏对话输入卡。"""
        super().__init__(parent)
        self.setObjectName("ChatComposer")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._generating = False
        self._applying_mode = False
        self._applying_model = False
        self._attachments: list[dict[str, str]] = []
        self._available_skills: list[dict[str, Any]] = []
        self._available_plugins: list[dict[str, Any]] = []
        self._active_skills: list[str] = []
        self._selected_model_id = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 10)
        layout.setSpacing(6)

        # 上方工具栏：左对齐 + 附件 / 模式下拉 / 模型下拉
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 2)
        top_bar.setSpacing(8)

        self.attach_btn = QPushButton("+ 附件", self)
        self.attach_btn.setObjectName("ComposerToolBtn")
        self.attach_btn.setFixedHeight(26)
        self.attach_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.attach_btn.setToolTip("上传文档附件（md / txt / csv / json / xlsx / docx / pdf）")
        self.attach_btn.clicked.connect(self._pick_file)
        top_bar.addWidget(self.attach_btn)

        self.mode_combo = ComboBox(self)
        self.mode_combo.setObjectName("ComposerCombo")
        self.mode_combo.setFixedHeight(26)
        self.mode_combo.setMinimumWidth(76)
        self.mode_combo.setToolTip("对话权限档位：只读 / 询问（默认） / 自动")
        self.mode_combo.addItem("只读", "read_only")
        self.mode_combo.addItem("询问", "ask")
        self.mode_combo.addItem("自动", "auto")
        self.mode_combo.setCurrentIndex(1)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        top_bar.addWidget(self.mode_combo)

        self.model_combo = ComboBox(self)
        self.model_combo.setObjectName("ComposerCombo")
        self.model_combo.setFixedHeight(26)
        self.model_combo.setMinimumWidth(148)
        self.model_combo.setMaximumWidth(300)
        self.model_combo.setToolTip("切换当前会话使用的 AI 模型")
        self.model_combo.addItem("跟随默认模型", "")
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        top_bar.addWidget(self.model_combo)

        self.skill_btn = QPushButton("Skill ▾", self)
        self.skill_btn.setObjectName("ComposerToolBtn")
        self.skill_btn.setFixedHeight(26)
        self.skill_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.skill_btn.setToolTip("为当前会话指定已启用的 Skill（提示词与流程模板）")
        self.skill_btn.clicked.connect(self._open_skill_menu)
        top_bar.addWidget(self.skill_btn)

        self.plugin_btn = QPushButton("插件 ▾", self)
        self.plugin_btn.setObjectName("ComposerToolBtn")
        self.plugin_btn.setFixedHeight(26)
        self.plugin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.plugin_btn.setToolTip("查看已配置的 MCP 外部工具源或跳转 Agent 配置管理")
        self.plugin_btn.clicked.connect(self._open_plugin_menu)
        top_bar.addWidget(self.plugin_btn)

        top_bar.addStretch(1)
        layout.addLayout(top_bar)

        # 附件胶囊条（仅存在附件时展示）
        self._att_host = QWidget(self)
        self._att_flow = FlowLayout(self._att_host, h_spacing=6, v_spacing=4)
        self._att_host.hide()
        layout.addWidget(self._att_host)

        # 中间自适应多行输入区
        self.editor = _PromptEdit(self)
        self.editor.submit_requested.connect(self._on_submit)
        self.editor.cancel_requested.connect(self._on_escape)
        self.editor.file_dropped.connect(self.upload_requested.emit)
        layout.addWidget(self.editor)

        # 右下角：浅黄色警告提示标签 + 蓝色主发送按钮
        bottom_bar = QHBoxLayout()
        bottom_bar.setContentsMargins(0, 2, 0, 0)
        bottom_bar.setSpacing(8)
        bottom_bar.addStretch(1)

        text, tone = _MODE_HINTS["ask"]
        self.hint_label = QLabel(text, self)
        self.hint_label.setObjectName("ComposerWarningPill")
        self.hint_label.setProperty("tone", tone)
        bottom_bar.addWidget(self.hint_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.stop_btn = QPushButton("停止", self)
        self.stop_btn.setObjectName("Danger")
        self.stop_btn.setProperty("compact", "true")
        self.stop_btn.setFixedHeight(30)
        self.stop_btn.setMinimumWidth(68)
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        self.stop_btn.hide()
        bottom_bar.addWidget(self.stop_btn)

        self.send_btn = QPushButton("发送", self)
        self.send_btn.setObjectName("Primary")
        self.send_btn.setProperty("compact", "true")
        self.send_btn.setFixedHeight(30)
        self.send_btn.setMinimumWidth(72)
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.clicked.connect(self._on_submit)
        bottom_bar.addWidget(self.send_btn)
        layout.addLayout(bottom_bar)

    def set_generating(self, generating: bool) -> None:
        """切换发送/停止按钮状态。"""
        self._generating = bool(generating)
        self.send_btn.setVisible(not self._generating)
        self.stop_btn.setVisible(self._generating)

    def set_mode_hint(self, mode: str) -> None:
        """按权限档位更新右下角安全提示标签与色调。"""
        text, tone = _MODE_HINTS.get(mode, _MODE_HINTS["ask"])
        self.hint_label.setText(text)
        self.hint_label.setProperty("tone", tone)
        style = self.hint_label.style()
        if style is not None:
            style.unpolish(self.hint_label)
            style.polish(self.hint_label)

    def set_permission_mode(self, mode: str) -> None:
        """静默同步权限档位下拉与底部提示。"""
        normalized = mode if mode in {"read_only", "ask", "auto"} else "ask"
        self._applying_mode = True
        try:
            idx = self.mode_combo.findData(normalized)
            if idx >= 0:
                self.mode_combo.setCurrentIndex(idx)
            self.set_mode_hint(normalized)
        finally:
            self._applying_mode = False

    def set_models(self, models: list[dict[str, Any]], *, selected_id: str | None = None) -> None:
        """填充可用模型列表，并保留当前选中项。"""
        target_id = self._selected_model_id if selected_id is None else str(selected_id or "")
        self._applying_model = True
        try:
            self.model_combo.clear()
            self.model_combo.addItem("跟随默认模型", "")
            self.model_combo.setItemData(
                0,
                "使用系统「AI 模型配置」中的对话默认绑定模型",
                Qt.ItemDataRole.ToolTipRole,
            )
            seen_ids: set[str] = {""}
            for item in models:
                if not item.get("enabled", True):
                    continue
                mid = str(item.get("model_id") or "").strip()
                if not mid or mid in seen_ids:
                    continue
                seen_ids.add(mid)
                display = str(
                    item.get("label") or item.get("display_name") or item.get("model_name") or mid
                ).strip()
                if item.get("is_default"):
                    display = f"{display} · 默认"
                provider = str(item.get("provider_name") or "").strip()
                model_name = str(item.get("model_name") or "").strip()
                tip = (
                    f"{provider} / {model_name}" if provider and model_name else (model_name or mid)
                )
                idx = self.model_combo.count()
                self.model_combo.addItem(display, mid)
                self.model_combo.setItemData(idx, tip, Qt.ItemDataRole.ToolTipRole)
            if target_id and target_id not in seen_ids:
                self.model_combo.addItem(target_id, target_id)
            match_idx = self.model_combo.findData(target_id)
            self.model_combo.setCurrentIndex(match_idx if match_idx >= 0 else 0)
            self._selected_model_id = str(self.model_combo.currentData() or "")
        finally:
            self._applying_model = False

    def set_selected_model(self, model_id: str) -> None:
        """静默切换当前模型下拉项。"""
        target = str(model_id or "")
        self._applying_model = True
        try:
            idx = self.model_combo.findData(target)
            if idx < 0 and target:
                self.model_combo.addItem(target, target)
                idx = self.model_combo.findData(target)
            self.model_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self._selected_model_id = str(self.model_combo.currentData() or "")
        finally:
            self._applying_model = False

    def selected_model_id(self) -> str:
        """返回当前选中的 ``model_id``（空串表示跟随默认模型）。"""
        return str(self.model_combo.currentData() or "")

    def set_attachments(self, items: list[dict[str, str]]) -> None:
        """刷新已关联附件与激活 Skill 标签栏。"""
        self._attachments = list(items)
        self._rebuild_pill_bar()

    def set_available_extensions(
        self,
        skills: list[dict[str, Any]],
        plugins: list[dict[str, Any]] | None = None,
    ) -> None:
        """同步可用 Skill 与 MCP 插件清单。"""
        self._available_skills = [dict(s) for s in skills if isinstance(s, dict)]
        if plugins is not None:
            self._available_plugins = [dict(p) for p in plugins if isinstance(p, dict)]
        self._sync_extension_buttons()
        self._rebuild_pill_bar()

    def set_active_skills(self, skill_ids: list[str]) -> None:
        """静默设置当前会话选中的 Skill 标识列表。"""
        self._active_skills = [str(s).strip() for s in skill_ids if str(s).strip()]
        self._sync_extension_buttons()
        self._rebuild_pill_bar()

    def active_skills(self) -> list[str]:
        """返回当前会话激活的 Skill 列表副本。"""
        return list(self._active_skills)

    def _sync_extension_buttons(self) -> None:
        active_cnt = len(self._active_skills)
        self.skill_btn.setText(f"Skill ({active_cnt}) ▾" if active_cnt else "Skill ▾")
        enabled_plugins = sum(1 for p in self._available_plugins if p.get("enabled"))
        self.plugin_btn.setText(f"插件 ({enabled_plugins}) ▾" if enabled_plugins else "插件 ▾")

    def _rebuild_pill_bar(self) -> None:
        while self._att_flow.count():
            item = self._att_flow.takeAt(0)
            if item and item.widget() is not None:
                item.widget().deleteLater()
        name_map: dict[str, str] = {}
        for s in self._available_skills:
            sid = str(s.get("skill_id") or "")
            sname = str(s.get("name") or sid)
            if sid:
                name_map[sid] = sname
            if sname:
                name_map[sname] = sname
        for sid in self._active_skills:
            lbl = QLabel(f"⚡ {name_map.get(sid, sid)}", self._att_host)
            lbl.setObjectName("MetaPill")
            self._att_flow.addWidget(lbl)
        for att in self._attachments:
            lbl = QLabel(f"📎 {att.get('filename') or '附件'}", self._att_host)
            lbl.setObjectName("MetaPill")
            self._att_flow.addWidget(lbl)
        self._att_host.setVisible(bool(self._attachments or self._active_skills))

    def _open_skill_menu(self) -> None:
        menu = QMenu(self)
        enabled_skills = [s for s in self._available_skills if s.get("enabled")]
        if not enabled_skills:
            empty_act = menu.addAction("暂无已启用的 Skill")
            empty_act.setEnabled(False)
        else:
            for item in enabled_skills:
                sid = str(item.get("skill_id") or item.get("name") or "")
                name = str(item.get("name") or sid)
                act = menu.addAction(name)
                act.setCheckable(True)
                act.setChecked(sid in self._active_skills or name in self._active_skills)
                desc = str(item.get("description") or "").strip()
                if desc:
                    act.setToolTip(desc)
                act.toggled.connect(
                    lambda checked, target=sid, alt=name: self._toggle_skill(target, alt, checked)
                )
        menu.addSeparator()
        manage = menu.addAction("前往 Agent 配置管理 Skill…")
        manage.triggered.connect(self.manage_extensions_requested.emit)
        menu.exec(self.skill_btn.mapToGlobal(self.skill_btn.rect().bottomLeft()))

    def _open_plugin_menu(self) -> None:
        menu = QMenu(self)
        if not self._available_plugins:
            empty_act = menu.addAction("暂无已配置的 MCP 插件")
            empty_act.setEnabled(False)
        else:
            for item in self._available_plugins:
                name = str(item.get("name") or item.get("source_id") or "MCP")
                status = "已启用" if item.get("enabled") else "已停用"
                transport = str(item.get("transport") or "stdio")
                act = menu.addAction(f"{name} · {status} ({transport})")
                act.setEnabled(False)
        menu.addSeparator()
        manage = menu.addAction("前往 Agent 配置管理插件…")
        manage.triggered.connect(self.manage_extensions_requested.emit)
        menu.exec(self.plugin_btn.mapToGlobal(self.plugin_btn.rect().bottomLeft()))

    def _toggle_skill(self, skill_id: str, skill_name: str, checked: bool) -> None:
        next_list = [s for s in self._active_skills if s not in {skill_id, skill_name}]
        if checked and skill_id:
            next_list.append(skill_id)
        self._active_skills = next_list
        self._sync_extension_buttons()
        self._rebuild_pill_bar()
        self.active_skills_changed.emit(list(self._active_skills))

    def _on_mode_changed(self, index: int) -> None:
        if self._applying_mode:
            return
        mode = str(self.mode_combo.itemData(index) or "ask")
        self.set_mode_hint(mode)
        self.permission_mode_changed.emit(mode)

    def _on_model_changed(self, index: int) -> None:
        if self._applying_model:
            return
        model_id = str(self.model_combo.itemData(index) or "")
        self._selected_model_id = model_id
        self.model_changed.emit(model_id)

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
