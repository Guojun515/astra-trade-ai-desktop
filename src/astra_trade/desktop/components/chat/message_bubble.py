"""对话消息气泡组件：流式文本更新、思考折叠、工具标签、结构化卡片与 Token 尾注。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.chat.cards import FileCard, TableCard, ToolCallChips


class MessageBubble(QFrame):
    """单条用户或助手消息气泡。"""

    def __init__(
        self,
        role: str,
        content: str = "",
        *,
        reasoning: str = "",
        tool_calls: list[dict[str, Any]] | None = None,
        cards: list[dict[str, Any]] | None = None,
        model: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
        status: str = "done",
        error: str = "",
        parent: QWidget | None = None,
    ) -> None:
        """创建消息气泡。"""
        super().__init__(parent)
        self.role = role
        self._reasoning_text = reasoning
        self._tool_calls: list[dict[str, Any]] = list(tool_calls or [])
        self._cards: list[dict[str, Any]] = list(cards or [])
        self.setObjectName("ChatUserBubble" if role == "user" else "ChatAssistantBubble")

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 8)
        root.setSpacing(6)

        role_lbl = QLabel("我" if role == "user" else "AI 助手", self)
        role_lbl.setObjectName("Muted")
        root.addWidget(role_lbl)

        # 思考过程折叠区（仅助手消息）
        self.reasoning_toggle = QPushButton("▸ 思考过程", self)
        self.reasoning_toggle.setObjectName("Ghost")
        self.reasoning_toggle.setCheckable(True)
        self.reasoning_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reasoning_toggle.toggled.connect(self._toggle_reasoning)
        self.reasoning_label = QLabel(reasoning, self)
        self.reasoning_label.setObjectName("Muted")
        self.reasoning_label.setWordWrap(True)
        self.reasoning_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.reasoning_label.hide()
        if not reasoning:
            self.reasoning_toggle.hide()
        root.addWidget(self.reasoning_toggle)
        root.addWidget(self.reasoning_label)

        # 工具调用标签容器
        self._tools_box = QVBoxLayout()
        self._tools_box.setContentsMargins(0, 0, 0, 0)
        self._tools_box.setSpacing(4)
        root.addLayout(self._tools_box)
        if self._tool_calls:
            self._rebuild_tools()

        # 正文
        self.body_label = QLabel(content or ("…" if status == "streaming" else ""), self)
        self.body_label.setWordWrap(True)
        self.body_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.body_label)

        # 结构化卡片容器（Table / File）
        self._cards_box = QVBoxLayout()
        self._cards_box.setContentsMargins(0, 0, 0, 0)
        self._cards_box.setSpacing(6)
        root.addLayout(self._cards_box)
        if self._cards:
            self._rebuild_cards()

        # 错误提示
        self.error_label = QLabel(error, self)
        self.error_label.setWordWrap(True)
        self.error_label.setObjectName("DangerText")
        if not error:
            self.error_label.hide()
        root.addWidget(self.error_label)

        # 尾注（模型、Token、耗时）
        self.footer_row = QHBoxLayout()
        self.footer_row.setContentsMargins(0, 2, 0, 0)
        self.meta_label = QLabel(self)
        self.meta_label.setObjectName("Muted")
        self.footer_row.addWidget(self.meta_label)
        self.footer_row.addStretch(1)
        root.addLayout(self.footer_row)
        self.update_meta(
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency_ms,
            status=status,
        )

    def _toggle_reasoning(self, checked: bool) -> None:
        self.reasoning_toggle.setText("▾ 思考过程" if checked else "▸ 思考过程")
        self.reasoning_label.setVisible(checked)

    def _rebuild_tools(self) -> None:
        while self._tools_box.count():
            item = self._tools_box.takeAt(0)
            if item and item.widget() is not None:
                item.widget().deleteLater()
        if self._tool_calls:
            self._tools_box.addWidget(ToolCallChips(self._tool_calls, self))

    def _rebuild_cards(self) -> None:
        while self._cards_box.count():
            item = self._cards_box.takeAt(0)
            if item and item.widget() is not None:
                item.widget().deleteLater()
        for card in self._cards:
            ctype = str(card.get("type") or "")
            if ctype == "file":
                self._cards_box.addWidget(FileCard(card, self))
            elif ctype == "table" and isinstance(card.get("rows"), list):
                self._cards_box.addWidget(
                    TableCard(str(card.get("title") or "数据表格"), card["rows"], self)
                )

    def set_content(self, text: str) -> None:
        """更新气泡正文（用于流式节流刷新）。"""
        self.body_label.setText(text)

    def set_reasoning(self, text: str) -> None:
        """更新思考过程文本并显示折叠按钮。"""
        self._reasoning_text = text
        self.reasoning_label.setText(text)
        self.reasoning_toggle.setVisible(bool(text))

    def set_tool_calls(self, tool_calls: list[dict[str, Any]]) -> None:
        """更新工具调用标签。"""
        self._tool_calls = list(tool_calls)
        self._rebuild_tools()

    def set_cards(self, cards: list[dict[str, Any]]) -> None:
        """更新结构化卡片。"""
        self._cards = list(cards)
        self._rebuild_cards()

    def set_error(self, error: str) -> None:
        """显示错误文本。"""
        self.error_label.setText(error)
        self.error_label.setVisible(bool(error))

    def update_meta(
        self,
        *,
        model: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
        status: str = "done",
    ) -> None:
        """刷新底部 Token/模型/耗时摘要。"""
        if self.role != "assistant":
            self.meta_label.hide()
            return
        parts: list[str] = []
        if model:
            parts.append(model)
        total = int(prompt_tokens or 0) + int(completion_tokens or 0)
        if total:
            parts.append(f"{total} tokens")
        if latency_ms:
            parts.append(f"{latency_ms / 1000.0:.2f}s")
        if status == "streaming":
            parts.append("生成中…")
        elif status == "cancelled":
            parts.append("已停止")
        elif status == "error":
            parts.append("失败")
        text = " · ".join(parts)
        self.meta_label.setText(text)
        self.meta_label.setVisible(bool(text))


__all__ = ["MessageBubble"]
