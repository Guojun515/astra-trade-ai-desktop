"""对话工作台右侧视图组件（流式节流刷新 + 历史消息回放 + 输入栏）。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.chat.chat_input import ChatInput
from astra_trade.desktop.components.chat.message_bubble import MessageBubble


class ChatView(QWidget):
    """右侧 AI 助手对话工作台。"""

    send_requested = Signal(str)
    stop_requested = Signal()
    upload_requested = Signal(str)
    rename_requested = Signal(str)
    permission_mode_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        """创建对话视图。"""
        super().__init__(parent)
        self._session_id = ""
        self._trade_env = "demo"
        self._applying_mode = False
        self._streaming_bubble: MessageBubble | None = None
        self._pending_content = ""
        self._pending_reasoning = ""
        self._stream_tools: list[dict[str, Any]] = []
        self._dirty_stream = False

        # 流式 delta 节流定时器（约 25 fps，避免高频 setText 抖动 UI）
        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(40)
        self._flush_timer.timeout.connect(self._flush_streaming)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.title_label = QLabel("AI 对话助手", self)
        self.title_label.setObjectName("SectionTitle")
        self.mode_combo = QComboBox(self)
        self.mode_combo.setToolTip("对话权限档位：只读 / 询问（默认） / 自动")
        self.mode_combo.addItem("只读", "read_only")
        self.mode_combo.addItem("询问", "ask")
        self.mode_combo.addItem("自动", "auto")
        self.mode_combo.setCurrentIndex(1)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.mode_pill = QLabel("询问模式", self)
        self.mode_pill.setObjectName("MetaPill")
        self.live_auto_badge = QLabel("⚠ 实盘自动", self)
        self.live_auto_badge.setObjectName("DangerPill")
        self.live_auto_badge.hide()
        self.model_pill = QLabel("默认模型", self)
        self.model_pill.setObjectName("MetaPillMono")
        header.addWidget(self.title_label)
        header.addWidget(self.mode_combo)
        header.addWidget(self.mode_pill)
        header.addWidget(self.live_auto_badge)
        header.addWidget(self.model_pill)
        header.addStretch(1)
        self.rename_btn = QPushButton("重命名", self)
        self.rename_btn.setObjectName("Ghost")
        self.rename_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rename_btn.clicked.connect(lambda: self.rename_requested.emit(self._session_id))
        header.addWidget(self.rename_btn)
        root.addLayout(header)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._messages_host = QWidget(self.scroll)
        self._messages_layout = QVBoxLayout(self._messages_host)
        self._messages_layout.setContentsMargins(2, 4, 4, 4)
        self._messages_layout.setSpacing(10)
        self._messages_layout.addStretch(1)
        self.scroll.setWidget(self._messages_host)
        root.addWidget(self.scroll, 1)

        self.input_bar = ChatInput(self)
        self.input_bar.send_requested.connect(self.send_requested.emit)
        self.input_bar.stop_requested.connect(self.stop_requested.emit)
        self.input_bar.upload_requested.connect(self.upload_requested.emit)
        root.addWidget(self.input_bar)

    def load_session(self, detail: dict[str, Any]) -> None:
        """载入并渲染完整会话详情。"""
        self._session_id = str(detail.get("session_id") or "")
        self._trade_env = str(detail.get("trade_env") or "demo")
        self.title_label.setText(str(detail.get("title") or "新对话"))
        self.model_pill.setText(str(detail.get("model_id") or "默认模型"))
        self.set_permission_mode(
            str(detail.get("permission_mode") or "ask"), trade_env=self._trade_env
        )
        self._clear_messages()
        self._streaming_bubble = None
        for msg in detail.get("messages") or []:
            self.append_message(msg)
        atts = [
            {"filename": str(a.get("filename") or "")}
            for a in (detail.get("attachments") or [])
            if isinstance(a, dict)
        ]
        self.input_bar.set_attachments(atts)
        self.input_bar.set_generating(False)
        self._scroll_to_bottom()

    def set_permission_mode(self, mode: str, *, trade_env: str | None = None) -> None:
        """同步顶栏三档权限下拉与实盘自动警示徽章。"""
        if trade_env is not None:
            self._trade_env = trade_env
        normalized = mode if mode in {"read_only", "ask", "auto"} else "ask"
        labels = {"read_only": "只读模式", "ask": "询问模式", "auto": "自动模式"}
        self._applying_mode = True
        try:
            idx = self.mode_combo.findData(normalized)
            if idx >= 0:
                self.mode_combo.setCurrentIndex(idx)
            self.mode_pill.setText(labels[normalized])
            self.live_auto_badge.setVisible(self._trade_env == "live" and normalized == "auto")
        finally:
            self._applying_mode = False

    def _on_mode_changed(self, index: int) -> None:
        if self._applying_mode:
            return
        mode = str(self.mode_combo.itemData(index) or "ask")
        labels = {"read_only": "只读模式", "ask": "询问模式", "auto": "自动模式"}
        self.mode_pill.setText(labels.get(mode, "询问模式"))
        self.live_auto_badge.setVisible(self._trade_env == "live" and mode == "auto")
        self.permission_mode_changed.emit(mode)

    def _clear_messages(self) -> None:
        while self._messages_layout.count() > 1:
            item = self._messages_layout.takeAt(0)
            if item and item.widget() is not None:
                item.widget().deleteLater()

    def append_message(self, msg: dict[str, Any]) -> MessageBubble:
        """追加一条已持久化消息气泡。"""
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
            status=str(msg.get("status") or "done"),
            error=str(msg.get("error") or ""),
            parent=self._messages_host,
        )
        idx = max(0, self._messages_layout.count() - 1)
        self._messages_layout.insertWidget(idx, bubble)
        self._scroll_to_bottom()
        return bubble

    def begin_streaming(self) -> None:
        """创建流式助手占位气泡并启动节流刷新定时器。"""
        self._pending_content = ""
        self._pending_reasoning = ""
        self._stream_tools = []
        self._dirty_stream = False
        self._streaming_bubble = self.append_message({"role": "assistant", "status": "streaming"})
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
            self._flush_streaming()
            self._flush_timer.stop()
            msg = event.get("message") or {}
            if self._streaming_bubble is not None and isinstance(msg, dict):
                self._streaming_bubble.set_content(str(msg.get("content") or ""))
                self._streaming_bubble.set_reasoning(str(msg.get("reasoning") or ""))
                self._streaming_bubble.set_tool_calls(list(msg.get("tool_calls") or []))
                self._streaming_bubble.set_cards(list(msg.get("cards") or []))
                self._streaming_bubble.update_meta(
                    model=str(msg.get("model") or ""),
                    prompt_tokens=int(msg.get("prompt_tokens") or 0),
                    completion_tokens=int(msg.get("completion_tokens") or 0),
                    latency_ms=int(msg.get("latency_ms") or 0),
                    status=str(msg.get("status") or "done"),
                )
            self._streaming_bubble = None
            self.input_bar.set_generating(False)
            self._scroll_to_bottom()
        elif ev_type == "error":
            self._flush_timer.stop()
            if self._streaming_bubble is not None:
                self._streaming_bubble.set_error(str(event.get("error") or "生成失败"))
                self._streaming_bubble.update_meta(status="error")
            self._streaming_bubble = None
            self.input_bar.set_generating(False)

    def _flush_streaming(self) -> None:
        if not self._dirty_stream or self._streaming_bubble is None:
            return
        self._dirty_stream = False
        if self._pending_reasoning:
            self._streaming_bubble.set_reasoning(self._pending_reasoning)
        if self._pending_content:
            self._streaming_bubble.set_content(self._pending_content)
        self._scroll_to_bottom()

    def _scroll_to_bottom(self) -> None:
        bar = self.scroll.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.maximum())


__all__ = ["ChatView"]
