"""对话工作台右侧视图组件（全宽自适应 + 顶部操作组 + 流式消息 + 底部通栏输入卡）。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QPoint, QPointF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.chat.chat_input import ChatInput
from astra_trade.desktop.components.chat.message_bubble import MessageBubble
from astra_trade.desktop.styles.tokens import ThemeTokens


class _MessagesHost(QWidget):
    """锁定横向最小提示宽度为 0，杜绝超长无空格文本撑宽滚动区导致右侧内容被裁剪。"""

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(0, hint.height())


_HISTORY_PAGE_SIZE = 6
# 对话内容最大阅读宽度（居中留白，避免宽屏下长行横跨整个窗口，接近 ChatGPT 版式）。
_CONTENT_MAX_WIDTH = 820
_SIDE_GUTTER = 18
# 划选文本拖至滚动视口上下边缘时自动滚动的触发区与步长参数。
_DRAG_SCROLL_EDGE_PX = 28
_DRAG_SCROLL_MIN_STEP = 4
_DRAG_SCROLL_MAX_STEP = 28
_DRAG_SCROLL_INTERVAL_MS = 16


def _compute_drag_scroll_step(vp_local_y: int, vp_height: int) -> int:
    """根据光标在滚动视口内的 Y 坐标计算自动滚动步长（正数向下、负数向上）。"""
    if vp_height <= 0:
        return 0
    bottom_overflow = vp_local_y - (vp_height - _DRAG_SCROLL_EDGE_PX)
    if bottom_overflow > 0:
        return min(_DRAG_SCROLL_MAX_STEP, max(_DRAG_SCROLL_MIN_STEP, int(bottom_overflow * 0.35)))
    top_overflow = _DRAG_SCROLL_EDGE_PX - vp_local_y
    if top_overflow > 0:
        return -min(_DRAG_SCROLL_MAX_STEP, max(_DRAG_SCROLL_MIN_STEP, int(top_overflow * 0.35)))
    return 0


class ChatView(QWidget):
    """右侧全宽自适应 AI 助手对话工作台。"""

    send_requested = Signal(str)
    stop_requested = Signal()
    upload_requested = Signal(str)
    rename_requested = Signal(str)
    export_requested = Signal(str)
    clear_history_requested = Signal(str)
    permission_mode_changed = Signal(str)
    model_changed = Signal(str)
    active_skills_changed = Signal(list)
    manage_extensions_requested = Signal()
    report_action_requested = Signal(str, dict)
    action_confirm_requested = Signal(str, str, str, bool)
    action_reject_requested = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        """创建对话视图。"""
        super().__init__(parent)
        self._session_id = ""
        self._trade_env = "demo"
        self._messages_cache: list[dict[str, Any]] = []
        self._rendered_start_idx = 0
        self._loading_older = False
        self._load_older_btn: QPushButton | None = None
        self._streaming_bubble: MessageBubble | None = None
        self._pending_content = ""
        self._pending_reasoning = ""
        self._flushed_content_len = 0
        self._flushed_reasoning_len = 0
        self._stream_tools: list[dict[str, Any]] = []
        self._dirty_stream = False
        self._stick_to_bottom = True
        self._programmatic_scroll = False
        self._tokens: ThemeTokens | None = None
        self._drag_label: QLabel | None = None
        self._drag_scroll: QScrollArea | None = None
        self._drag_global_pos: QPoint | None = None
        self._replaying_drag_move = False

        # 划选文本拖近视口上下边缘时的自动滚动定时器（~60fps，仅拖动时启动）
        self._drag_scroll_timer = QTimer(self)
        self._drag_scroll_timer.setInterval(_DRAG_SCROLL_INTERVAL_MS)
        self._drag_scroll_timer.timeout.connect(self._tick_drag_auto_scroll)

        # 流式 delta 节流定时器（约 18 fps，避免高频重排抖动）
        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(55)
        self._flush_timer.timeout.connect(self._flush_streaming)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # 顶部标题栏（全宽铺满，左右 18px 内边距）
        header = QHBoxLayout()
        header.setContentsMargins(2, 0, 2, 2)
        header.setSpacing(8)
        self.title_label = QLabel("AI 对话助手", self)
        self.title_label.setObjectName("ChatHeaderTitle")
        self.status_pill = QLabel("• 实时监控中", self)
        self.status_pill.setObjectName("ChatStatusPill")
        self.status_pill.setProperty("tone", "ok")
        self.live_auto_badge = QLabel("⚠ 实盘自动", self)
        self.live_auto_badge.setObjectName("DangerPill")
        self.live_auto_badge.hide()
        header.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.status_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.live_auto_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addStretch(1)

        self.export_btn = QPushButton("导出报告", self)
        self.export_btn.setObjectName("HeaderActionBtn")
        self.export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_btn.clicked.connect(lambda: self.export_requested.emit(self._session_id))

        self.rename_btn = QPushButton("重命名", self)
        self.rename_btn.setObjectName("HeaderActionBtn")
        self.rename_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rename_btn.clicked.connect(lambda: self.rename_requested.emit(self._session_id))

        self.clear_btn = QPushButton("清除历史", self)
        self.clear_btn.setObjectName("HeaderActionBtn")
        self.clear_btn.setProperty("tone", "danger")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.clicked.connect(lambda: self.clear_history_requested.emit(self._session_id))

        header.addWidget(self.export_btn)
        header.addWidget(self.rename_btn)
        header.addWidget(self.clear_btn)
        root.addLayout(header)

        divider = QFrame(self)
        divider.setObjectName("HLine")
        divider.setFixedHeight(1)
        root.addWidget(divider)

        # 全宽消息滚动区（取消居中窄列限制，禁用横向滚动条）
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._messages_host = _MessagesHost(self.scroll)
        self._messages_host.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self._messages_layout = QVBoxLayout(self._messages_host)
        self._messages_layout.setContentsMargins(_SIDE_GUTTER, 14, _SIDE_GUTTER, 20)
        self._messages_layout.setSpacing(20)
        self._messages_layout.addStretch(1)
        self.scroll.setObjectName("ChatMessagesScroll")
        self.scroll.setWidget(self._messages_host)
        vp = self.scroll.viewport()
        if vp is not None:
            vp.installEventFilter(self)
        vbar = self.scroll.verticalScrollBar()
        if vbar is not None:
            vbar.valueChanged.connect(self._on_scroll_value_changed)
            vbar.rangeChanged.connect(self._on_scroll_range_changed)
        root.addWidget(self.scroll, 1)

        # 底部输入卡：与上方消息阅读列同宽居中，窄窗口自动铺满。
        self.input_bar = ChatInput(self)
        self.input_bar.send_requested.connect(self.send_requested.emit)
        self.input_bar.stop_requested.connect(self.stop_requested.emit)
        self.input_bar.upload_requested.connect(self.upload_requested.emit)
        self.input_bar.permission_mode_changed.connect(self._on_mode_changed)
        self.input_bar.model_changed.connect(self.model_changed.emit)
        self.input_bar.active_skills_changed.connect(self.active_skills_changed.emit)
        self.input_bar.manage_extensions_requested.connect(self.manage_extensions_requested.emit)
        self.input_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.composer_host = QWidget(self)
        self._composer_layout = QHBoxLayout(self.composer_host)
        self._composer_layout.setContentsMargins(_SIDE_GUTTER, 4, _SIDE_GUTTER, 16)
        self._composer_layout.setSpacing(0)
        self._composer_layout.addWidget(self.input_bar)
        root.addWidget(self.composer_host)

        # 保持直连引用，方便外部与测试访问
        self.mode_combo = self.input_bar.mode_combo
        self.model_combo = self.input_bar.model_combo
        self.effort_combo = self.input_bar.effort_combo

    @staticmethod
    def _column_side_margin(available_width: int) -> int:
        """计算居中阅读列的左右留白，宽屏时锁定最大宽度。"""
        if available_width <= 0:
            return _SIDE_GUTTER
        return max(_SIDE_GUTTER, (available_width - _CONTENT_MAX_WIDTH) // 2)

    def _sync_messages_host_width(self) -> None:
        """强制消息容器宽度贴合可视视口，并计算居中阅读列留白。"""
        vp = self.scroll.viewport()
        if vp is None:
            return
        vp_w = vp.width()
        if vp_w > 0 and self._messages_host.maximumWidth() != vp_w:
            self._messages_host.setMaximumWidth(vp_w)
            self._messages_host.setMinimumWidth(0)
        if vp_w > 0:
            side = self._column_side_margin(vp_w)
            margins = self._messages_layout.contentsMargins()
            if margins.left() != side or margins.right() != side:
                self._messages_layout.setContentsMargins(side, 14, side, 20)
        hbar = self.scroll.horizontalScrollBar()
        if hbar is not None and hbar.value() != 0:
            hbar.setValue(0)

    def resizeEvent(self, event: Any) -> None:
        """窗口宽度变化时同步消息列与输入卡居中对齐。"""
        super().resizeEvent(event)
        side = self._column_side_margin(self.width())
        margins = self._composer_layout.contentsMargins()
        if margins.left() != side or margins.right() != side:
            self._composer_layout.setContentsMargins(side, 4, side, 16)
        self._sync_messages_host_width()

    def _enclosing_scroll_area(self, widget: QWidget) -> QScrollArea:
        """查找控件所属的最近滚动区（如思考框内滚动区或外层消息滚动区）。"""
        cur = widget.parentWidget()
        while cur is not None:
            if isinstance(cur, QScrollArea):
                return cur
            cur = cur.parentWidget()
        return self.scroll

    def _watch_selectable_labels(self, bubble: MessageBubble) -> None:
        """为气泡内可划选文本标签安装拖动边缘自动滚动监听。"""
        flag = Qt.TextInteractionFlag.TextSelectableByMouse
        for lbl in bubble.findChildren(QLabel):
            if lbl.textInteractionFlags() & flag:
                lbl.installEventFilter(self)

    def _stop_drag_auto_scroll(self) -> None:
        """停止划选自动滚动并清理当前拖动目标引用。"""
        self._drag_scroll_timer.stop()
        self._drag_label = None
        self._drag_scroll = None
        self._drag_global_pos = None

    def _tick_drag_auto_scroll(self) -> None:
        """拖动选择接近或超出视口上下边缘时滚动内容，并同步扩展选区。"""
        label = self._drag_label
        scroll = self._drag_scroll
        global_pos = self._drag_global_pos
        if (
            label is None
            or scroll is None
            or global_pos is None
            or not (QApplication.mouseButtons() & Qt.MouseButton.LeftButton)
        ):
            self._stop_drag_auto_scroll()
            return
        vp = scroll.viewport()
        bar = scroll.verticalScrollBar()
        if vp is None or bar is None:
            self._stop_drag_auto_scroll()
            return
        vp_pos = vp.mapFromGlobal(global_pos)
        step = _compute_drag_scroll_step(vp_pos.y(), vp.height())
        if step == 0:
            self._drag_scroll_timer.stop()
            return
        target = max(bar.minimum(), min(bar.maximum(), bar.value() + step))
        if target == bar.value():
            return
        bar.setValue(target)
        # 滚动后向 QLabel 合成 MouseMove，将选区顺滑延伸到新露出的文本行。
        clamped_vp_y = max(0, min(max(0, vp.height() - 1), vp_pos.y()))
        clamped_global = vp.mapToGlobal(QPoint(vp_pos.x(), clamped_vp_y))
        local_pos = QPointF(label.mapFromGlobal(clamped_global))
        move_event = QMouseEvent(
            QEvent.Type.MouseMove,
            local_pos,
            QPointF(clamped_global),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            QApplication.keyboardModifiers(),
        )
        self._replaying_drag_move = True
        try:
            QApplication.sendEvent(label, move_event)
        finally:
            self._replaying_drag_move = False

    def hideEvent(self, event: Any) -> None:
        """页面隐藏时停止自动滚动，避免残留定时器。"""
        self._stop_drag_auto_scroll()
        super().hideEvent(event)

    def eventFilter(self, watched: Any, event: QEvent) -> bool:
        """监听视口尺寸变化及气泡文本划选拖动边缘自动滚动。"""
        if watched is self.scroll.viewport() and event.type() == QEvent.Type.Resize:
            self._sync_messages_host_width()
            return super().eventFilter(watched, event)
        if not self._replaying_drag_move and isinstance(watched, QLabel):
            ev_type = event.type()
            if ev_type == QEvent.Type.MouseButtonPress and isinstance(event, QMouseEvent):
                if event.button() == Qt.MouseButton.LeftButton:
                    self._drag_label = watched
                    self._drag_scroll = self._enclosing_scroll_area(watched)
                    self._drag_global_pos = event.globalPosition().toPoint()
            elif ev_type == QEvent.Type.MouseMove and isinstance(event, QMouseEvent):
                if watched is self._drag_label and (event.buttons() & Qt.MouseButton.LeftButton):
                    self._drag_global_pos = event.globalPosition().toPoint()
                    scroll = self._drag_scroll
                    vp = scroll.viewport() if scroll is not None else None
                    if vp is not None:
                        vp_y = vp.mapFromGlobal(self._drag_global_pos).y()
                        if _compute_drag_scroll_step(vp_y, vp.height()) != 0:
                            if not self._drag_scroll_timer.isActive():
                                self._drag_scroll_timer.start()
                        elif self._drag_scroll_timer.isActive():
                            self._drag_scroll_timer.stop()
            elif (
                ev_type == QEvent.Type.MouseButtonRelease
                and isinstance(event, QMouseEvent)
                and event.button() == Qt.MouseButton.LeftButton
                and watched is self._drag_label
            ):
                self._stop_drag_auto_scroll()
        return super().eventFilter(watched, event)

    def load_session(self, detail: dict[str, Any]) -> None:
        """载入并渲染完整会话详情。"""
        self._session_id = str(detail.get("session_id") or "")
        self._trade_env = str(detail.get("trade_env") or "demo")
        self.title_label.setText(str(detail.get("title") or "新对话"))
        self.input_bar.set_selected_model(str(detail.get("model_id") or ""))
        raw_skills = detail.get("active_skills") or []
        self.input_bar.set_active_skills(
            [str(s) for s in raw_skills] if isinstance(raw_skills, list) else []
        )
        self.set_permission_mode(
            str(detail.get("permission_mode") or "ask"), trade_env=self._trade_env
        )
        self._set_status_pill("• 实时监控中", "ok")
        self._messages_cache = [
            dict(m) for m in (detail.get("messages") or []) if isinstance(m, dict)
        ]
        self._rendered_start_idx = max(0, len(self._messages_cache) - _HISTORY_PAGE_SIZE)
        self._streaming_bubble = None
        user_history: list[dict[str, Any]] = []
        for msg in self._messages_cache:
            if str(msg.get("role") or "") == "user":
                user_text = str(msg.get("content") or "").strip()
                cards = [c for c in (msg.get("cards") or []) if isinstance(c, dict)]
                hist_skills = [
                    str(c.get("skill_id") or c.get("name") or "").strip()
                    for c in cards
                    if str(c.get("type") or "") == "skill"
                    and str(c.get("skill_id") or c.get("name") or "").strip()
                ]
                hist_atts = [
                    {
                        "attachment_id": str(c.get("attachment_id") or ""),
                        "filename": str(c.get("filename") or ""),
                        "file_ext": str(c.get("file_ext") or ""),
                    }
                    for c in cards
                    if str(c.get("type") or "") == "attachment"
                    and str(c.get("attachment_id") or "")
                ]
                if user_text or hist_skills or hist_atts:
                    user_history.append(
                        {
                            "text": user_text,
                            "active_skills": hist_skills,
                            "attachments": hist_atts,
                        }
                    )
        # 仅首屏渲染最近 _HISTORY_PAGE_SIZE 条，其余向上滚动按需加载；显式刷新视口防白屏。
        self._clear_messages()
        self._sync_load_older_button()
        for msg in self._messages_cache[self._rendered_start_idx :]:
            self.append_message(msg, cache=False, activate_layout=False)
        self._messages_layout.activate()
        self._stick_to_bottom = True
        self._scroll_to_bottom()
        vp = self.scroll.viewport()
        if vp is not None:
            vp.update()
        self.scroll.update()
        self.input_bar.set_history(user_history)
        self.input_bar.set_attachments([])
        self.input_bar.set_generating(False)

    def _sync_load_older_button(self) -> None:
        if self._rendered_start_idx > 0:
            if self._load_older_btn is None:
                btn = QPushButton("", self._messages_host)
                btn.setObjectName("Ghost")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(self.load_older_messages)
                self._load_older_btn = btn
                self._messages_layout.insertWidget(0, btn, 0, Qt.AlignmentFlag.AlignHCenter)
            self._load_older_btn.setText(f"↑ 加载更早消息（还有 {self._rendered_start_idx} 条）")
            self._load_older_btn.show()
        elif self._load_older_btn is not None:
            btn = self._load_older_btn
            self._load_older_btn = None
            self._messages_layout.removeWidget(btn)
            btn.hide()
            btn.setParent(None)
            btn.deleteLater()

    def load_older_messages(self, count: int = _HISTORY_PAGE_SIZE) -> int:
        """向上滚动到顶部附近时按批前插更早历史消息，并保持当前阅读位置不跳动。"""
        if self._loading_older or self._rendered_start_idx <= 0:
            return 0
        self._loading_older = True
        bar = self.scroll.verticalScrollBar()
        old_max = bar.maximum() if bar is not None else 0
        old_val = bar.value() if bar is not None else 0
        new_start = max(0, self._rendered_start_idx - max(1, int(count)))
        batch = self._messages_cache[new_start : self._rendered_start_idx]
        self._rendered_start_idx = new_start
        self._stick_to_bottom = False
        try:
            self._sync_load_older_button()
            insert_at = 1 if self._load_older_btn is not None else 0
            for offset, msg in enumerate(batch):
                self.append_message(
                    msg,
                    cache=False,
                    activate_layout=False,
                    insert_index=insert_at + offset,
                )
            self._messages_layout.activate()
            if bar is not None:
                delta = max(0, bar.maximum() - old_max)
                self._programmatic_scroll = True
                try:
                    bar.setValue(old_val + delta)
                finally:
                    self._programmatic_scroll = False
            vp = self.scroll.viewport()
            if vp is not None:
                vp.update()
            self.scroll.update()
        finally:
            self._loading_older = False
        return len(batch)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后刷新对话消息气泡的 Markdown 配色（含历史消息）。"""
        self._tokens = tokens
        for idx in range(self._messages_layout.count()):
            item = self._messages_layout.itemAt(idx)
            widget = item.widget() if item is not None else None
            if isinstance(widget, MessageBubble):
                widget.apply_theme(tokens)

    def session_messages(self) -> list[dict[str, Any]]:
        """返回当前会话已载入的消息列表副本（用于导出报告）。"""
        return [dict(m) for m in self._messages_cache]

    def _set_status_pill(self, text: str, tone: str) -> None:
        self.status_pill.setText(text)
        self.status_pill.setProperty("tone", tone)
        style = self.status_pill.style()
        if style is not None:
            style.unpolish(self.status_pill)
            style.polish(self.status_pill)

    def set_models(self, models: list[dict[str, Any]], *, selected_id: str | None = None) -> None:
        """同步可用模型列表到底部模型切换器。"""
        self.input_bar.set_models(models, selected_id=selected_id)

    def set_selected_model(self, model_id: str) -> None:
        """静默设置当前选中模型。"""
        self.input_bar.set_selected_model(model_id)

    def set_available_extensions(
        self,
        skills: list[dict[str, Any]],
        plugins: list[dict[str, Any]] | None = None,
    ) -> None:
        """同步可用 Skill 与 MCP 插件清单到底部输入卡。"""
        self.input_bar.set_available_extensions(skills, plugins)

    def set_active_skills(self, skill_ids: list[str]) -> None:
        """静默同步当前会话已激活 Skill 列表。"""
        self.input_bar.set_active_skills(skill_ids)

    def active_skill_cards(self) -> list[dict[str, str]]:
        """返回当前激活 Skill 的展示卡片（用于发送时立即挂在用户消息下方）。"""
        return self.input_bar.active_skill_cards()

    def selected_model_id(self) -> str:
        """读取当前选中的 ``model_id``。"""
        return self.input_bar.selected_model_id()

    def selected_reasoning_effort(self) -> str:
        """读取当前选中的思考强度（空串表示跟随模型默认）。"""
        return self.input_bar.selected_reasoning_effort()

    def set_permission_mode(self, mode: str, *, trade_env: str | None = None) -> None:
        """同步底部权限下拉、提示文案与顶栏实盘自动警示徽章。"""
        if trade_env is not None:
            self._trade_env = trade_env
        normalized = mode if mode in {"read_only", "ask", "auto"} else "ask"
        self.input_bar.set_permission_mode(normalized)
        self.live_auto_badge.setVisible(self._trade_env == "live" and normalized == "auto")

    def _on_mode_changed(self, mode: str) -> None:
        self.live_auto_badge.setVisible(self._trade_env == "live" and mode == "auto")
        self.permission_mode_changed.emit(mode)

    def update_action_status(self, action_id: str, status: str, detail: str = "") -> None:
        """同步更新视图内所有匹配提案卡与消息缓存状态。"""
        for msg in self._messages_cache:
            for card in msg.get("cards") or []:
                if (
                    isinstance(card, dict)
                    and str(card.get("type") or "") == "action"
                    and str(card.get("action_id") or "") == action_id
                ):
                    card["status"] = status
                    if detail:
                        card["error"] = detail
        for idx in range(self._messages_layout.count()):
            item = self._messages_layout.itemAt(idx)
            widget = item.widget() if item is not None else None
            if isinstance(widget, MessageBubble):
                widget.set_action_status(action_id, status, detail)

    def _clear_messages(self) -> None:
        self._stop_drag_auto_scroll()
        self._load_older_btn = None
        while self._messages_layout.count() > 1:
            item = self._messages_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _available_bubble_width(self) -> int:
        vp = self.scroll.viewport()
        margins = self._messages_layout.contentsMargins()
        host_w = vp.width() if vp is not None and vp.width() > 0 else self._messages_host.width()
        return max(0, host_w - margins.left() - margins.right())

    def append_message(
        self,
        msg: dict[str, Any],
        *,
        cache: bool = True,
        activate_layout: bool = True,
        insert_index: int | None = None,
    ) -> MessageBubble:
        """追加一条已持久化消息气泡（首帧即锁定宽度，消除发送瞬间的变形闪烁）。"""
        if cache:
            self._messages_cache.append(dict(msg))
        bubble = MessageBubble(
            role=str(msg.get("role") or "assistant"),
            content=str(msg.get("content") or ""),
            reasoning=str(msg.get("reasoning") or ""),
            tool_calls=list(msg.get("tool_calls") or []),
            cards=list(msg.get("cards") or []),
            model=str(msg.get("model") or ""),
            prompt_tokens=int(msg.get("prompt_tokens") or 0),
            completion_tokens=int(msg.get("completion_tokens") or 0),
            latency_ms=int(msg.get("latency_ms") or 0),
            created_at_ms=msg.get("created_at_ms"),
            status=str(msg.get("status") or "done"),
            error=str(msg.get("error") or ""),
            initial_width=self._available_bubble_width(),
            tokens=self._tokens,
            parent=self._messages_host,
        )
        bubble.report_action_requested.connect(self.report_action_requested.emit)
        bubble.action_confirm_requested.connect(self.action_confirm_requested.emit)
        bubble.action_reject_requested.connect(self.action_reject_requested.emit)
        self._watch_selectable_labels(bubble)
        idx = (
            insert_index if insert_index is not None else max(0, self._messages_layout.count() - 1)
        )
        self._messages_layout.insertWidget(idx, bubble)
        if activate_layout:
            self._messages_layout.activate()
            self._scroll_to_bottom()
        return bubble

    def begin_streaming(self) -> None:
        """创建流式助手占位气泡并启动节流刷新定时器。"""
        self._pending_content = ""
        self._pending_reasoning = ""
        self._flushed_content_len = 0
        self._flushed_reasoning_len = 0
        self._stream_tools = []
        self._dirty_stream = False
        self._stick_to_bottom = True
        self._set_status_pill("• 分析生成中", "accent")
        self._streaming_bubble = self.append_message(
            {"role": "assistant", "status": "streaming"},
            cache=False,
        )
        self.input_bar.set_generating(True)
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def handle_stream_event(self, event: dict[str, Any]) -> None:
        """处理 ``WS /ws/chat`` 推送的单条事件。"""
        ev_type = str(event.get("type") or "")
        if ev_type == "reasoning":
            self._pending_reasoning += str(event.get("text") or "")
            self._dirty_stream = True
        elif ev_type == "delta":
            self._pending_content += str(event.get("text") or "")
            self._dirty_stream = True
        elif ev_type == "tool_start":
            self._stream_tools.append(
                {
                    "call_id": str(event.get("call_id") or ""),
                    "name": str(event.get("name") or ""),
                    "status": "running",
                }
            )
            if self._streaming_bubble is not None:
                self._streaming_bubble.set_tool_calls(self._stream_tools)
        elif ev_type == "tool_end":
            cid = str(event.get("call_id") or "")
            for rec in self._stream_tools:
                if rec.get("call_id") == cid:
                    rec["status"] = str(event.get("status") or "ok")
                    rec["latency_ms"] = event.get("latency_ms")
                    rec["error"] = str(event.get("error") or "")
                    break
            if self._streaming_bubble is not None:
                self._streaming_bubble.set_tool_calls(self._stream_tools)
        elif ev_type == "message_done":
            self._flush_timer.stop()
            msg = event.get("message") or {}
            if self._streaming_bubble is not None and isinstance(msg, dict):
                self._messages_cache.append(dict(msg))
                self._streaming_bubble.finalize_message(
                    content=str(msg.get("content") or ""),
                    reasoning=str(msg.get("reasoning") or ""),
                    tool_calls=list(msg.get("tool_calls") or []),
                    cards=list(msg.get("cards") or []),
                    model=str(msg.get("model") or ""),
                    prompt_tokens=int(msg.get("prompt_tokens") or 0),
                    completion_tokens=int(msg.get("completion_tokens") or 0),
                    latency_ms=int(msg.get("latency_ms") or 0),
                    status=str(msg.get("status") or "done"),
                )
            self._streaming_bubble = None
            self._dirty_stream = False
            self.input_bar.set_generating(False)
            self._set_status_pill("• 实时监控中", "ok")
            if self._stick_to_bottom:
                self._scroll_to_bottom()
        elif ev_type == "error":
            self._flush_timer.stop()
            if self._streaming_bubble is not None:
                self._streaming_bubble.set_error(str(event.get("error") or "生成失败"))
                self._streaming_bubble.update_meta(status="error")
            self._streaming_bubble = None
            self._dirty_stream = False
            self.input_bar.set_generating(False)
            self._set_status_pill("• 调用异常", "danger")

    def _flush_streaming(self) -> None:
        if not self._dirty_stream or self._streaming_bubble is None:
            return
        self._dirty_stream = False
        if len(self._pending_reasoning) != self._flushed_reasoning_len:
            self._flushed_reasoning_len = len(self._pending_reasoning)
            self._streaming_bubble.set_reasoning(self._pending_reasoning)
        if len(self._pending_content) != self._flushed_content_len:
            self._flushed_content_len = len(self._pending_content)
            self._streaming_bubble.update_streaming_text(self._pending_content)

    def _on_scroll_value_changed(self, value: int) -> None:
        if self._programmatic_scroll:
            return
        bar = self.scroll.verticalScrollBar()
        if bar is None:
            return
        self._stick_to_bottom = bar.maximum() - value <= 72
        if value <= 80 and self._rendered_start_idx > 0 and not self._loading_older:
            self.load_older_messages()

    def _on_scroll_range_changed(self, _min_val: int, max_val: int) -> None:
        """仅在布局真实计算完新高度后贴底，消除同步滚动产生的回弹抖动。"""
        if not self._stick_to_bottom:
            return
        bar = self.scroll.verticalScrollBar()
        if bar is None:
            return
        self._programmatic_scroll = True
        try:
            bar.setValue(max_val)
        finally:
            self._programmatic_scroll = False

    def _scroll_to_bottom(self) -> None:
        bar = self.scroll.verticalScrollBar()
        if bar is None:
            return
        self._programmatic_scroll = True
        try:
            bar.setValue(bar.maximum())
        finally:
            self._programmatic_scroll = False


__all__ = ["ChatView"]
