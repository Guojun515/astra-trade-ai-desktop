"""对话输入框组件：底部通栏圆角输入卡（顶部工具栏 + 自适应多行输入 + 右下角提示与发送）。"""

from __future__ import annotations

import re
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtGui import (
    QDragEnterEvent,
    QDropEvent,
    QFocusEvent,
    QImage,
    QInputMethodEvent,
    QKeyEvent,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.chat.cards import FlowLayout
from astra_trade.desktop.components.common.combo import ComboBox

_SLASH_SKILL_RE = re.compile(r"(?:^|\s)(/([^\s/]*))$")
_MAX_INPUT_HISTORY = 100
_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_ALLOWED_DROP_EXTS = _IMAGE_EXTS | {
    ".md",
    ".txt",
    ".csv",
    ".json",
    ".xlsx",
    ".docx",
    ".pdf",
}

_MODE_HINTS: dict[str, tuple[str, str]] = {
    "read_only": ("仅允许查询与分析", "neutral"),
    "ask": ("⚠ 写操作需人工确认", "warning"),
    "auto": ("⚠ 自动执行（受风控约束）", "danger"),
}

_REASONING_EFFORT_LABELS: dict[str, str] = {
    "none": "关闭",
    "minimal": "极低",
    "low": "低",
    "medium": "中",
    "high": "高",
    "xhigh": "极高",
}


class _PromptEdit(QPlainTextEdit):
    """处理 Enter/Shift+Enter/Esc、↑↓ 历史回填、/ Skill 补全、中文 IME 与拖放的输入框。"""

    submit_requested = Signal()
    cancel_requested = Signal()
    file_dropped = Signal(str)
    history_applied = Signal(object)

    _PLACEHOLDER = "向 AI 助手提问... (/ 指定 Skill, ↑↓ 历史, Ctrl+V 粘贴图片, Enter 发送)"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._has_preedit = False
        self._history: list[dict[str, Any]] = []
        self._history_index: int = -1
        self._history_draft: dict[str, Any] = {
            "text": "",
            "active_skills": [],
            "attachments": [],
        }
        self._navigating_history = False
        self._draft_provider: Callable[[], dict[str, Any]] | None = None
        self._popup_key_handler: Callable[[QKeyEvent], bool] | None = None
        self._blur_handler: Callable[[], None] | None = None
        self.setObjectName("ChatComposerEdit")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAcceptDrops(True)
        self.setPlaceholderText(self._PLACEHOLDER)
        self.setMinimumHeight(52)
        self.setMaximumHeight(140)
        self.setFixedHeight(60)
        self.document().contentsChanged.connect(self._adjust_height)
        self.textChanged.connect(self._on_text_changed)

    def _on_text_changed(self) -> None:
        self._sync_placeholder()
        if not self._navigating_history:
            self._history_index = -1

    @staticmethod
    def _normalize_entry(raw: str | dict[str, Any]) -> dict[str, Any] | None:
        if isinstance(raw, str):
            text = raw.strip()
            if not text:
                return None
            return {"text": text, "active_skills": [], "attachments": []}
        text = str(raw.get("text") or "").strip()
        skills = [str(s).strip() for s in (raw.get("active_skills") or []) if str(s).strip()]
        atts = [dict(a) for a in (raw.get("attachments") or []) if isinstance(a, dict)]
        if not text and not skills and not atts:
            return None
        return {"text": text, "active_skills": skills, "attachments": atts}

    @staticmethod
    def _entry_key(entry: dict[str, Any]) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
        return (
            str(entry.get("text") or ""),
            tuple(str(s) for s in (entry.get("active_skills") or [])),
            tuple(str(a.get("attachment_id") or "") for a in (entry.get("attachments") or [])),
        )

    def set_history(self, items: list[Any]) -> None:
        """重置当前会话的历史输入列表（含 text、Skill 与附件快照，最新在末尾）。"""
        cleaned: list[dict[str, Any]] = []
        for raw in items:
            entry = self._normalize_entry(raw)
            if entry is None:
                continue
            if not cleaned or self._entry_key(cleaned[-1]) != self._entry_key(entry):
                cleaned.append(entry)
        self._history = cleaned[-_MAX_INPUT_HISTORY:]
        self._history_index = -1
        self._history_draft = {"text": "", "active_skills": [], "attachments": []}

    def record_history(
        self,
        text: str,
        *,
        active_skills: list[str] | None = None,
        attachments: list[dict[str, str]] | None = None,
    ) -> None:
        """记录一条刚发送的用户输入（含当时的 Skill 与附件快照）。"""
        entry = self._normalize_entry(
            {
                "text": text,
                "active_skills": list(active_skills or []),
                "attachments": [dict(a) for a in (attachments or [])],
            }
        )
        if entry is None:
            return
        if not self._history or self._entry_key(self._history[-1]) != self._entry_key(entry):
            self._history.append(entry)
            if len(self._history) > _MAX_INPUT_HISTORY:
                self._history = self._history[-_MAX_INPUT_HISTORY:]
        self._history_index = -1
        self._history_draft = {"text": "", "active_skills": [], "attachments": []}

    def _replace_with_history(self, entry: dict[str, Any]) -> None:
        self._navigating_history = True
        try:
            self.setPlainText(str(entry.get("text") or ""))
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            self.setTextCursor(cursor)
            self.history_applied.emit(entry)
        finally:
            self._navigating_history = False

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
        """失焦时复位预编辑标记并通知外层关闭补全弹窗。"""
        if self._has_preedit:
            self._has_preedit = False
            self._sync_placeholder()
        if self._blur_handler is not None:
            self._blur_handler()
        super().focusOutEvent(event)

    def _adjust_height(self) -> None:
        doc_height = int(self.document().size().height()) + 16
        clamped = max(56, min(140, doc_height))
        if self.height() != clamped:
            self.setFixedHeight(clamped)

    def _is_on_first_visual_line(self, cursor: QTextCursor) -> bool:
        """判断光标是否位于第一条视觉行（同时兼容硬换行与长文本自动软换行）。"""
        if cursor.blockNumber() != 0:
            return False
        layout = cursor.block().layout()
        if layout is None or layout.lineCount() <= 0:
            return True
        line = layout.lineForTextPosition(cursor.positionInBlock())
        return (not line.isValid()) or line.lineNumber() == 0

    def _is_on_last_visual_line(self, cursor: QTextCursor) -> bool:
        """判断光标是否位于最后一条视觉行（同时兼容硬换行与长文本自动软换行）。"""
        last_block = max(0, self.document().blockCount() - 1)
        if cursor.blockNumber() < last_block:
            return False
        layout = cursor.block().layout()
        if layout is None or layout.lineCount() <= 0:
            return True
        line = layout.lineForTextPosition(cursor.positionInBlock())
        return (not line.isValid()) or line.lineNumber() >= layout.lineCount() - 1

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._popup_key_handler is not None and self._popup_key_handler(event):
            return
        key = event.key()
        mods = event.modifiers()
        if key == Qt.Key.Key_Up and mods == Qt.KeyboardModifier.NoModifier and self._history:
            cursor = self.textCursor()
            if not self.toPlainText() or self._is_on_first_visual_line(cursor):
                if self._history_index == -1:
                    self._history_draft = (
                        self._draft_provider()
                        if self._draft_provider is not None
                        else {
                            "text": self.toPlainText(),
                            "active_skills": [],
                            "attachments": [],
                        }
                    )
                    self._history_index = len(self._history) - 1
                elif self._history_index > 0:
                    self._history_index -= 1
                self._replace_with_history(self._history[self._history_index])
                event.accept()
                return
        if (
            key == Qt.Key.Key_Down
            and mods == Qt.KeyboardModifier.NoModifier
            and self._history_index != -1
        ):
            cursor = self.textCursor()
            if self._is_on_last_visual_line(cursor):
                if self._history_index < len(self._history) - 1:
                    self._history_index += 1
                    self._replace_with_history(self._history[self._history_index])
                else:
                    self._history_index = -1
                    self._replace_with_history(self._history_draft)
                event.accept()
                return
        if key == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
            event.accept()
            return
        if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            if mods & Qt.KeyboardModifier.ShiftModifier:
                super().keyPressEvent(event)
                return
            self.submit_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def canInsertFromMimeData(self, source: QMimeData) -> bool:
        if source.hasImage():
            return True
        if source.hasUrls():
            for url in source.urls():
                local = url.toLocalFile()
                if local and Path(local).suffix.lower() in _ALLOWED_DROP_EXTS:
                    return True
        return super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source: QMimeData) -> None:
        """支持 Ctrl+V 粘贴剪贴板图片或本地文件，保存为临时 PNG 后触发附件上传。"""
        if source.hasImage():
            img = source.imageData()
            if isinstance(img, QImage) and not img.isNull():
                tmp_path = Path(tempfile.gettempdir()) / f"astra_paste_{uuid.uuid4().hex[:10]}.png"
                if img.save(str(tmp_path), "PNG"):
                    self.file_dropped.emit(str(tmp_path))
                    return
        if source.hasUrls():
            handled = False
            for url in source.urls():
                local = url.toLocalFile()
                if local and Path(local).suffix.lower() in _ALLOWED_DROP_EXTS:
                    self.file_dropped.emit(local)
                    handled = True
            if handled:
                return
        super().insertFromMimeData(source)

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
    attachment_removed = Signal(str)
    attachments_changed = Signal(list)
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
        self._models_cache: list[dict[str, Any]] = []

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
        self.model_combo.setMinimumWidth(116)
        self.model_combo.setMaximumWidth(280)
        self.model_combo.setSizeAdjustPolicy(ComboBox.SizeAdjustPolicy.AdjustToContents)
        self.model_combo.setToolTip("切换当前会话使用的 AI 模型")
        self.model_combo.addItem("跟随默认模型", "")
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        top_bar.addWidget(self.model_combo)

        self.effort_combo = ComboBox(self)
        self.effort_combo.setObjectName("ComposerCombo")
        self.effort_combo.setFixedHeight(26)
        self.effort_combo.setMinimumWidth(88)
        self.effort_combo.setToolTip("切换当前对话的思考强度（自动任务始终使用模型默认）")
        self.effort_combo.addItem("思考: 默认", "")
        self.effort_combo.hide()
        top_bar.addWidget(self.effort_combo)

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
        self.editor.textChanged.connect(self._update_slash_popup)
        self.editor.cursorPositionChanged.connect(self._update_slash_popup)
        self.editor._popup_key_handler = self._handle_slash_popup_key
        self.editor._blur_handler = self._hide_slash_popup
        self.editor._draft_provider = self._snapshot_composer_state
        self.editor.history_applied.connect(self._restore_composer_state)
        layout.addWidget(self.editor)

        # / 指定 Skill 浮动自动补全列表（不抢占输入框焦点）
        self._slash_span: tuple[int, int] | None = None
        self._skill_popup = QListWidget(self)
        self._skill_popup.setObjectName("ChatSkillPopup")
        self._skill_popup.setWindowFlags(Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self._skill_popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._skill_popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._skill_popup.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._skill_popup.itemPressed.connect(self._apply_slash_skill_item)
        self._skill_popup.hide()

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
        self._models_cache = [dict(item) for item in models if isinstance(item, dict)]
        self._applying_model = True
        try:
            self.model_combo.clear()
            self.model_combo.addItem("跟随默认模型", "")
            self.model_combo.setItemData(
                0,
                "使用系统「模型配置」中的对话默认绑定模型",
                Qt.ItemDataRole.ToolTipRole,
            )
            seen_ids: set[str] = {""}
            disabled_ids: set[str] = set()
            for item in models:
                mid = str(item.get("model_id") or "").strip()
                if not item.get("enabled", True) or not item.get("provider_enabled", True):
                    if mid:
                        disabled_ids.add(mid)
                    continue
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
            if target_id and target_id not in seen_ids and target_id not in disabled_ids:
                self.model_combo.addItem(target_id, target_id)
            match_idx = self.model_combo.findData(target_id)
            self.model_combo.setCurrentIndex(match_idx if match_idx >= 0 else 0)
            self._selected_model_id = str(self.model_combo.currentData() or "")
            self._refresh_effort_combo()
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
            self._refresh_effort_combo()
        finally:
            self._applying_model = False

    def _active_model_item(self) -> dict[str, Any] | None:
        mid = str(self._selected_model_id or "")
        if mid:
            for item in self._models_cache:
                if str(item.get("model_id") or "") == mid:
                    return item
        for item in self._models_cache:
            if item.get("enabled", True) and item.get("is_default"):
                return item
        for item in self._models_cache:
            if item.get("enabled", True):
                return item
        return None

    def _refresh_effort_combo(self) -> None:
        prev = str(self.effort_combo.currentData() or "")
        model = self._active_model_item() or {}
        extra = model.get("extra") if isinstance(model.get("extra"), dict) else {}
        raw_efforts = model.get("reasoning_efforts")
        if raw_efforts is None:
            raw_efforts = extra.get("reasoning_efforts")
        efforts = [
            str(v).strip().lower()
            for v in (raw_efforts if isinstance(raw_efforts, (list, tuple)) else ())
            if str(v).strip().lower() in _REASONING_EFFORT_LABELS
        ]
        default_effort = (
            str(
                model.get("default_reasoning_effort") or extra.get("default_reasoning_effort") or ""
            )
            .strip()
            .lower()
        )

        self.effort_combo.blockSignals(True)
        try:
            self.effort_combo.clear()
            if not efforts:
                self.effort_combo.addItem("思考: 默认", "")
                self.effort_combo.hide()
                return
            default_label = (
                f"默认 ({_REASONING_EFFORT_LABELS.get(default_effort, default_effort)})"
                if default_effort
                else "默认"
            )
            self.effort_combo.addItem(f"思考: {default_label}", "")
            for code in efforts:
                self.effort_combo.addItem(f"思考: {_REASONING_EFFORT_LABELS.get(code, code)}", code)
            idx = self.effort_combo.findData(prev)
            self.effort_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.effort_combo.show()
        finally:
            self.effort_combo.blockSignals(False)

    def selected_reasoning_effort(self) -> str:
        """返回当前选中的思考强度（空串表示跟随模型默认）。"""
        if self.effort_combo.isHidden():
            return ""
        return str(self.effort_combo.currentData() or "")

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

    def active_skill_cards(self) -> list[dict[str, str]]:
        """返回当前激活 Skill 的展示标签卡片（用于随用户消息显示）。"""
        name_map: dict[str, str] = {}
        for s in self._available_skills:
            sid = str(s.get("skill_id") or "").strip()
            sname = str(s.get("name") or sid).strip()
            if sid:
                name_map[sid] = sname
            if sname:
                name_map[sname] = sname
        return [
            {"type": "skill", "skill_id": sid, "name": name_map.get(sid, sid)}
            for sid in self._active_skills
        ]

    def _sync_extension_buttons(self) -> None:
        active_cnt = len(self._active_skills)
        self.skill_btn.setText(f"Skill ({active_cnt}) ▾" if active_cnt else "Skill ▾")
        enabled_plugins = sum(1 for p in self._available_plugins if p.get("enabled"))
        self.plugin_btn.setText(f"插件 ({enabled_plugins}) ▾" if enabled_plugins else "插件 ▾")

    def _rebuild_pill_bar(self) -> None:
        while self._att_flow.count():
            item = self._att_flow.takeAt(0)
            if item and item.widget() is not None:
                w = item.widget()
                w.setParent(None)
                w.deleteLater()
        name_map: dict[str, str] = {}
        for s in self._available_skills:
            sid = str(s.get("skill_id") or "")
            sname = str(s.get("name") or sid)
            if sid:
                name_map[sid] = sname
            if sname:
                name_map[sname] = sname
        for sid in self._active_skills:
            sname = name_map.get(sid, sid)
            pill = QFrame(self._att_host)
            pill.setObjectName("ComposerSkillPill")
            p_layout = QHBoxLayout(pill)
            p_layout.setContentsMargins(8, 2, 4, 2)
            p_layout.setSpacing(4)
            lbl = QLabel(f"⚡ {sname}", pill)
            lbl.setObjectName("ComposerSkillPillText")
            rm_btn = QPushButton("×", pill)
            rm_btn.setObjectName("ComposerPillClose")
            rm_btn.setFixedSize(16, 16)
            rm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            rm_btn.setToolTip(f"移除 Skill：{sname}")
            rm_btn.clicked.connect(
                lambda _c=False, target=sid, alt=sname: self._toggle_skill(target, alt, False)
            )
            p_layout.addWidget(lbl)
            p_layout.addWidget(rm_btn)
            self._att_flow.addWidget(pill)
        for idx, att in enumerate(self._attachments):
            fname = str(att.get("filename") or "附件")
            att_id = str(att.get("attachment_id") or "")
            icon = "🖼️" if Path(fname).suffix.lower() in _IMAGE_EXTS else "📎"
            pill = QFrame(self._att_host)
            pill.setObjectName("ComposerSkillPill")
            p_layout = QHBoxLayout(pill)
            p_layout.setContentsMargins(8, 2, 4, 2)
            p_layout.setSpacing(4)
            lbl = QLabel(f"{icon} {fname}", pill)
            lbl.setObjectName("ComposerSkillPillText")
            rm_btn = QPushButton("×", pill)
            rm_btn.setObjectName("ComposerPillClose")
            rm_btn.setFixedSize(16, 16)
            rm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            rm_btn.setToolTip(f"移除附件：{fname}")
            rm_btn.clicked.connect(
                lambda _c=False, i=idx, aid=att_id: self._remove_attachment(i, aid)
            )
            p_layout.addWidget(lbl)
            p_layout.addWidget(rm_btn)
            self._att_flow.addWidget(pill)
        self._att_host.setVisible(bool(self._attachments or self._active_skills))

    def _remove_attachment(self, index: int, attachment_id: str) -> None:
        if 0 <= index < len(self._attachments):
            self._attachments.pop(index)
        self._rebuild_pill_bar()
        if attachment_id:
            self.attachment_removed.emit(attachment_id)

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
        self._refresh_effort_combo()
        self.model_changed.emit(model_id)

    def set_history(self, items: list[Any]) -> None:
        """同步当前会话的用户历史输入列表（供 ↑/↓ 连同 Skill 与附件一并回填）。"""
        self.editor.set_history(items)

    def _snapshot_composer_state(self) -> dict[str, Any]:
        return {
            "text": self.editor.toPlainText(),
            "active_skills": list(self._active_skills),
            "attachments": [dict(a) for a in self._attachments],
        }

    def _restore_composer_state(self, entry: object) -> None:
        if not isinstance(entry, dict):
            return
        raw_skills = entry.get("active_skills") or []
        skills = [str(s).strip() for s in raw_skills if str(s).strip()]
        raw_atts = entry.get("attachments") or []
        atts = [dict(a) for a in raw_atts if isinstance(a, dict)]
        skills_changed = skills != self._active_skills
        self._active_skills = skills
        self._attachments = atts
        self._sync_extension_buttons()
        self._rebuild_pill_bar()
        self.attachments_changed.emit([dict(a) for a in self._attachments])
        if skills_changed:
            self.active_skills_changed.emit(list(self._active_skills))

    def _hide_slash_popup(self) -> None:
        self._slash_span = None
        if self._skill_popup.isVisible():
            self._skill_popup.hide()

    def _update_slash_popup(self) -> None:
        if self.editor._navigating_history or self.editor._has_preedit:
            self._hide_slash_popup()
            return
        cursor = self.editor.textCursor()
        pos = cursor.position()
        before = self.editor.toPlainText()[:pos]
        match = _SLASH_SKILL_RE.search(before)
        if not match:
            self._hide_slash_popup()
            return
        token_text = match.group(1)
        query = (match.group(2) or "").strip().lower()
        start = pos - len(token_text)
        enabled_skills = [s for s in self._available_skills if s.get("enabled")]
        matched: list[dict[str, Any]] = []
        for item in enabled_skills:
            name = str(item.get("name") or item.get("skill_id") or "")
            desc = str(item.get("description") or "")
            if not query or query in name.lower() or query in desc.lower():
                matched.append(item)
        if not matched:
            self._hide_slash_popup()
            return
        self._slash_span = (start, pos)
        self._skill_popup.clear()
        for item in matched[:12]:
            sid = str(item.get("skill_id") or item.get("name") or "")
            name = str(item.get("name") or sid)
            desc = " ".join(str(item.get("description") or "").split())
            short_desc = desc if len(desc) <= 44 else f"{desc[:43]}…"
            active = sid in self._active_skills or name in self._active_skills
            mark = " ✓" if active else ""
            label = f"⚡ {name}{mark}" + (f"  — {short_desc}" if short_desc else "")
            lw_item = QListWidgetItem(label)
            lw_item.setData(Qt.ItemDataRole.UserRole, (sid, name))
            if desc:
                lw_item.setToolTip(desc)
            self._skill_popup.addItem(lw_item)
        self._skill_popup.setCurrentRow(0)
        row_h = 30
        popup_h = min(220, len(matched[:12]) * row_h + 10)
        popup_w = max(280, min(460, self.width() - 24))
        self._skill_popup.setFixedSize(popup_w, popup_h)
        anchor = self.mapToGlobal(self.rect().topLeft())
        self._skill_popup.move(anchor.x() + 12, anchor.y() - popup_h - 6)
        self._skill_popup.show()

    def _handle_slash_popup_key(self, event: QKeyEvent) -> bool:
        if not self._skill_popup.isVisible():
            return False
        key = event.key()
        count = self._skill_popup.count()
        if key == Qt.Key.Key_Escape:
            self._hide_slash_popup()
            event.accept()
            return True
        if key == Qt.Key.Key_Up and count > 0:
            row = (self._skill_popup.currentRow() - 1) % count
            self._skill_popup.setCurrentRow(row)
            event.accept()
            return True
        if key == Qt.Key.Key_Down and count > 0:
            row = (self._skill_popup.currentRow() + 1) % count
            self._skill_popup.setCurrentRow(row)
            event.accept()
            return True
        if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab} and count > 0:
            cur = self._skill_popup.currentItem()
            if cur is not None:
                self._apply_slash_skill_item(cur)
                event.accept()
                return True
        return False

    def _apply_slash_skill_item(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, tuple) or len(data) != 2:
            return
        sid, name = str(data[0]), str(data[1])
        span = self._slash_span
        self._hide_slash_popup()
        if span is not None:
            start, end = span
            cursor = self.editor.textCursor()
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
            self.editor.setTextCursor(cursor)
        self._toggle_skill(sid, name, True)
        self.editor.setFocus()

    def _on_submit(self) -> None:
        if self._generating:
            return
        self._hide_slash_popup()
        text = self.editor.toPlainText().strip()
        if not text:
            return
        self.editor.record_history(
            text,
            active_skills=self._active_skills,
            attachments=self._attachments,
        )
        self.editor.clear()
        self.send_requested.emit(text)

    def _on_escape(self) -> None:
        if self._generating:
            self.stop_requested.emit()

    def _pick_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择文档或图片附件",
            "",
            "支持的文件 (*.md *.txt *.csv *.json *.xlsx *.docx *.pdf *.png *.jpg *.jpeg *.webp);;"
            "图片 (*.png *.jpg *.jpeg *.webp);;"
            "文档 (*.md *.txt *.csv *.json *.xlsx *.docx *.pdf);;"
            "所有文件 (*.*)",
        )
        if file_path and Path(file_path).exists():
            self.upload_requested.emit(file_path)


__all__ = ["ChatInput"]
