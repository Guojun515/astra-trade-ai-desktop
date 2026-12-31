"""对话消息气泡组件：右对齐浅蓝用户气泡 + 左对齐全宽 AI 回复与折叠式思考/工具面板。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QResizeEvent
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.chat.action_card import ActionCard
from astra_trade.desktop.components.chat.cards import (
    FileCard,
    MarketReportCard,
    TableCard,
    ToolCallChips,
    extract_market_report_data,
)
from astra_trade.desktop.components.chat.markdown_renderer import (
    render_markdown_html,
)
from astra_trade.desktop.styles.theme_manager import current_theme_tokens
from astra_trade.desktop.styles.tokens import ThemeTokens


def _format_msg_time(ts_ms: Any) -> str:
    """将毫秒时间戳格式化为简洁时间文本。"""
    if ts_ms in (None, "", 0):
        return ""
    try:
        dt = datetime.fromtimestamp(float(ts_ms) / 1000.0)
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    if dt.date() == datetime.now().date():
        return dt.strftime("%H:%M")
    return dt.strftime("%m-%d %H:%M")


class MarkdownCopyDialog(QDialog):
    """展示完整 Markdown 原文的弹窗：支持默认复制全部与自由划选局部复制。"""

    def __init__(self, markdown_text: str, parent: QWidget | None = None) -> None:
        """初始化 Markdown 原文复制弹窗。"""
        super().__init__(parent)
        self._markdown_text = markdown_text
        self.setWindowTitle("Markdown 原文")
        self.resize(640, 460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        hint = QLabel("已默认复制全部 Markdown 内容；也可在下方自由划选后点复制。", self)
        hint.setObjectName("ChatMetaLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.editor = QPlainTextEdit(self)
        self.editor.setReadOnly(True)
        self.editor.setPlainText(markdown_text)
        font = QFont("JetBrains Mono")
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPointSize(10)
        self.editor.setFont(font)
        layout.addWidget(self.editor, 1)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(8)
        btn_row.addStretch(1)

        self.copy_action_btn = QPushButton("复制（无选区则复制全部）", self)
        self.copy_action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_action_btn.clicked.connect(self.copy_current_or_all)

        self.close_btn = QPushButton("关闭", self)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.accept)

        btn_row.addWidget(self.copy_action_btn)
        btn_row.addWidget(self.close_btn)
        layout.addLayout(btn_row)

    def copy_current_or_all(self) -> str:
        """若存在文本选区则复制选中内容，否则复制全部 Markdown。"""
        cursor = self.editor.textCursor()
        selected = cursor.selectedText().replace("\u2029", "\n") if cursor.hasSelection() else ""
        text = selected if selected else self._markdown_text
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        self.copy_action_btn.setText("已复制所选" if selected else "已复制全部")
        return text


class MessageBubble(QWidget):
    """单条用户或助手消息单元。"""

    report_action_requested = Signal(str, dict)
    action_confirm_requested = Signal(str, str, str, bool)
    action_reject_requested = Signal(str, str)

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
        created_at_ms: Any = None,
        status: str = "done",
        error: str = "",
        initial_width: int = 0,
        tokens: ThemeTokens | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """创建消息气泡。"""
        super().__init__(parent)
        self.role = role
        self._is_user = role == "user"
        self._content_text = content
        # 主题令牌用于 Markdown 富文本着色；未显式传入时按已发布主题解析，
        # 不能依赖 widget.palette()（局部 QSS 会把调色板重置为默认浅色）。
        self._tokens = tokens
        self._markdown_rendered = False
        self._reasoning_text = reasoning
        self._tool_calls: list[dict[str, Any]] = list(tool_calls or [])
        self._cards: list[dict[str, Any]] = list(cards or [])
        self._model = model
        self._prompt_tokens = int(prompt_tokens or 0)
        self._completion_tokens = int(completion_tokens or 0)
        self._latency_ms = int(latency_ms or 0)
        self._created_at_ms = created_at_ms
        self._status = status
        # 历史已完成消息默认折叠思考/工具面板并延迟填充超长文本，避免打开会话时渲染数十 KB 推理卡死。
        self._trace_expanded = status == "streaming"
        self._reasoning_populated = bool(self._trace_expanded and reasoning)
        self._tools_populated = bool(self._trace_expanded and self._tool_calls)
        self._tool_chips_widget: ToolCallChips | None = None
        self._action_cards: dict[str, ActionCard] = {}
        self._report_cards: list[MarketReportCard] = []
        self._last_trace_visible: bool | None = None
        self._last_reasoning_visible: bool | None = None

        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        if self._is_user:
            user_col = QVBoxLayout()
            user_col.setContentsMargins(0, 0, 0, 0)
            user_col.setSpacing(4)

            bubble_row = QHBoxLayout()
            bubble_row.setContentsMargins(0, 0, 0, 0)
            bubble_row.addStretch(1)
            self.surface = QFrame(self)
            self.surface.setObjectName("ChatUserBubble")
            self.surface.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            root = QVBoxLayout(self.surface)
            root.setContentsMargins(16, 12, 16, 12)
            root.setSpacing(4)
            bubble_row.addWidget(self.surface, 0, Qt.AlignmentFlag.AlignRight)
            user_col.addLayout(bubble_row)

            ts_text = _format_msg_time(created_at_ms)
            skill_cards = [
                c
                for c in self._cards
                if isinstance(c, dict) and str(c.get("type") or "") == "skill"
            ]
            att_cards = [
                c
                for c in self._cards
                if isinstance(c, dict) and str(c.get("type") or "") == "attachment"
            ]
            self.meta_label = QLabel(ts_text, self)
            self.meta_label.setObjectName("ChatMetaLabel")
            self.meta_label.setAlignment(Qt.AlignmentFlag.AlignRight)
            if skill_cards or att_cards:
                sub_row = QHBoxLayout()
                sub_row.setContentsMargins(0, 0, 0, 0)
                sub_row.setSpacing(6)
                sub_row.addStretch(1)
                for card in att_cards:
                    fname = str(card.get("filename") or "").strip()
                    if not fname:
                        continue
                    ext = str(card.get("file_ext") or "").strip().lower().lstrip(".")
                    icon = "🖼️" if ext in {"png", "jpg", "jpeg", "webp"} else "📎"
                    pill = QLabel(f"{icon} {fname}", self)
                    pill.setObjectName("MetaPill")
                    sub_row.addWidget(pill, 0, Qt.AlignmentFlag.AlignVCenter)
                for card in skill_cards:
                    sname = str(card.get("name") or card.get("skill_id") or "").strip()
                    if not sname:
                        continue
                    pill = QLabel(f"⚡ {sname}", self)
                    pill.setObjectName("MetaPill")
                    sub_row.addWidget(pill, 0, Qt.AlignmentFlag.AlignVCenter)
                if ts_text:
                    sub_row.addWidget(self.meta_label, 0, Qt.AlignmentFlag.AlignVCenter)
                else:
                    self.meta_label.hide()
                user_col.addLayout(sub_row)
            else:
                self.meta_label.setVisible(bool(ts_text))
                user_col.addWidget(self.meta_label)
            outer.addLayout(user_col, 1)

            self.body_label = QLabel(content, self.surface)
            self.body_label.setObjectName("ChatUserBody")
            self.body_label.setWordWrap(True)
            self.body_label.setTextFormat(Qt.TextFormat.PlainText)
            self.body_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            root.addWidget(self.body_label)
            self._sync_user_bubble_width(
                avail_override=initial_width if initial_width > 0 else None
            )

            # 占位引用，保持外部接口统一
            self.trace_card = QFrame(self.surface)
            self.trace_card.hide()
            self.reasoning_toggle = QPushButton(self.surface)
            self.reasoning_toggle.hide()
            self.trace_meta_label = QLabel(self.surface)
            self.trace_meta_label.hide()
            self.reasoning_block = QFrame(self.surface)
            self.reasoning_block.hide()
            self.reasoning_label = QLabel(self.surface)
            self.reasoning_label.hide()
            self.model_badge = QLabel(self.surface)
            self.model_badge.hide()
            self.error_label = QLabel(self.surface)
            self.error_label.hide()
            self.copy_btn = QPushButton("复制 MD", self.surface)
            self.copy_btn.hide()
            self._tools_box = QVBoxLayout()
            self._cards_box = QVBoxLayout()
            return

        # ---------------- AI 回复：左对齐全宽布局 ----------------
        self.surface = QFrame(self)
        self.surface.setObjectName("ChatAssistantBubble")
        self.surface.setMinimumWidth(0)
        self.surface.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        outer.addWidget(self.surface, 1)

        root = QVBoxLayout(self.surface)
        root.setContentsMargins(0, 4, 0, 6)
        root.setSpacing(10)

        # 头部：Agent 头像 + 名称 + 当前模型标识 + 时间戳
        id_row = QHBoxLayout()
        id_row.setContentsMargins(0, 0, 0, 0)
        id_row.setSpacing(8)
        avatar = QLabel("AI", self.surface)
        avatar.setObjectName("ChatAgentAvatar")
        avatar.setFixedSize(26, 26)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_lbl = QLabel("AI 助手", self.surface)
        name_lbl.setObjectName("ChatAgentName")
        self.model_badge = QLabel(model, self.surface)
        self.model_badge.setObjectName("ChatModelBadge")
        self.model_badge.setVisible(bool(model))
        id_row.addWidget(avatar, 0, Qt.AlignmentFlag.AlignVCenter)
        id_row.addWidget(name_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        id_row.addWidget(self.model_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        id_row.addStretch(1)
        ts_lbl = QLabel(_format_msg_time(created_at_ms), self.surface)
        ts_lbl.setObjectName("ChatMetaLabel")
        ts_lbl.setVisible(bool(ts_lbl.text()))
        id_row.addWidget(ts_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(id_row)

        # 折叠式「思考与工具调用」独立面板
        self.trace_card = QFrame(self.surface)
        self.trace_card.setObjectName("ChatTraceCard")
        self.trace_card.setMinimumWidth(0)
        trace_layout = QVBoxLayout(self.trace_card)
        trace_layout.setContentsMargins(12, 8, 12, 10)
        trace_layout.setSpacing(8)

        trace_hdr = QHBoxLayout()
        trace_hdr.setContentsMargins(0, 0, 0, 0)
        trace_hdr.setSpacing(8)
        self.reasoning_toggle = QPushButton(self._trace_title_text(), self.trace_card)
        self.reasoning_toggle.setObjectName("ChatReasoningToggle")
        self.reasoning_toggle.setCheckable(True)
        self.reasoning_toggle.setChecked(self._trace_expanded)
        self.reasoning_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reasoning_toggle.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.reasoning_toggle.toggled.connect(self._toggle_trace)

        self.trace_meta_label = QLabel("", self.trace_card)
        self.trace_meta_label.setObjectName("ChatMetaLabel")
        trace_hdr.addWidget(self.reasoning_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        trace_hdr.addStretch(1)
        trace_hdr.addWidget(self.trace_meta_label, 0, Qt.AlignmentFlag.AlignRight)
        trace_layout.addLayout(trace_hdr)

        self._trace_body = QWidget(self.trace_card)
        tb_layout = QVBoxLayout(self._trace_body)
        tb_layout.setContentsMargins(0, 0, 0, 0)
        tb_layout.setSpacing(8)

        self.reasoning_block = QFrame(self._trace_body)
        self.reasoning_block.setObjectName("ChatReasoningBlock")
        self.reasoning_block.setMinimumWidth(0)
        rb_layout = QVBoxLayout(self.reasoning_block)
        rb_layout.setContentsMargins(10, 6, 6, 6)
        rb_layout.setSpacing(0)
        self._reasoning_scroll = QScrollArea(self.reasoning_block)
        self._reasoning_scroll.setObjectName("ChatReasoningScroll")
        self._reasoning_scroll.setMinimumWidth(0)
        self._reasoning_scroll.setWidgetResizable(True)
        self._reasoning_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._reasoning_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._reasoning_scroll.setMaximumHeight(136)
        vp = self._reasoning_scroll.viewport()
        if vp is not None:
            vp.setAutoFillBackground(False)
        self.reasoning_label = QLabel(
            reasoning if self._reasoning_populated else "", self._reasoning_scroll
        )
        self.reasoning_label.setObjectName("ChatReasoningText")
        self.reasoning_label.setMinimumWidth(0)
        self.reasoning_label.setWordWrap(True)
        self.reasoning_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.reasoning_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._reasoning_scroll.setWidget(self.reasoning_label)
        rb_layout.addWidget(self._reasoning_scroll)
        self.reasoning_block.setVisible(bool(reasoning) and self._trace_expanded)
        tb_layout.addWidget(self.reasoning_block)

        self._tools_box = QVBoxLayout()
        self._tools_box.setContentsMargins(0, 0, 0, 0)
        self._tools_box.setSpacing(6)
        tb_layout.addLayout(self._tools_box)
        self._trace_body.setVisible(self._trace_expanded)
        trace_layout.addWidget(self._trace_body)

        root.addWidget(self.trace_card)
        if self._tools_populated:
            self._rebuild_tools()
        self._sync_trace_visibility()

        # 正文与结构化报告/卡片容器
        self.body_label = QLabel(self.surface)
        self.body_label.setObjectName("ChatBody")
        self.body_label.setMinimumWidth(0)
        self.body_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.body_label.setWordWrap(True)
        self.body_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        self.body_label.setOpenExternalLinks(True)
        root.addWidget(self.body_label)

        self._cards_box = QVBoxLayout()
        self._cards_box.setContentsMargins(0, 0, 0, 0)
        self._cards_box.setSpacing(8)
        root.addLayout(self._cards_box)

        # 错误提示
        self.error_label = QLabel(error, self.surface)
        self.error_label.setWordWrap(True)
        self.error_label.setObjectName("DangerText")
        self.error_label.setVisible(bool(error))
        root.addWidget(self.error_label)

        # 底部状态/元信息行（仅在无 TraceCard 时补充显示）+ 复制 MD 按钮
        self.footer_row = QHBoxLayout()
        self.footer_row.setContentsMargins(0, 0, 0, 0)
        self.meta_label = QLabel(self.surface)
        self.meta_label.setObjectName("ChatMetaLabel")
        self.copy_btn = QPushButton("复制 MD", self.surface)
        self.copy_btn.setObjectName("ChatCopyButton")
        self.copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_btn.clicked.connect(lambda: self.copy_markdown(show_dialog=True))
        self.footer_row.addWidget(self.meta_label)
        self.footer_row.addStretch(1)
        self.footer_row.addWidget(self.copy_btn)
        root.addLayout(self.footer_row)

        self._render_body_and_cards(markdown=(status != "streaming"))
        self.update_meta(
            model=model,
            prompt_tokens=self._prompt_tokens,
            completion_tokens=self._completion_tokens,
            latency_ms=self._latency_ms,
            status=status,
        )

    def _trace_title_text(self) -> str:
        arrow = "▾" if self._trace_expanded else "▸"
        n = len(self._tool_calls)
        if n > 0:
            return f"{arrow} 思考与工具调用 ({n})"
        return f"{arrow} 思考过程"

    def _toggle_trace(self, checked: bool) -> None:
        self._trace_expanded = bool(checked)
        if self._trace_expanded:
            if self._reasoning_text and not self._reasoning_populated:
                self.reasoning_label.setText(self._reasoning_text)
                self._reasoning_populated = True
                self.reasoning_block.setVisible(True)
            if self._tool_calls and not self._tools_populated:
                self._rebuild_tools()
                self._tools_populated = True
        self._trace_body.setVisible(self._trace_expanded)
        self.reasoning_toggle.setText(self._trace_title_text())

    def _sync_trace_visibility(self) -> None:
        has_trace = bool(self._reasoning_text or self._tool_calls)
        has_reasoning = bool(self._reasoning_text) and self._trace_expanded
        if self._last_trace_visible != has_trace:
            self._last_trace_visible = has_trace
            self.trace_card.setVisible(has_trace)
        if self._last_reasoning_visible != has_reasoning:
            self._last_reasoning_visible = has_reasoning
            self.reasoning_block.setVisible(has_reasoning)
        title = self._trace_title_text()
        if self.reasoning_toggle.text() != title:
            self.reasoning_toggle.setText(title)
        if self._trace_body.isVisible() != self._trace_expanded and has_trace:
            self._trace_body.setVisible(self._trace_expanded)

    def _rebuild_tools(self) -> None:
        if (
            self._tool_calls
            and self._tool_chips_widget is not None
            and self._tool_chips_widget.can_update_in_place(self._tool_calls)
        ):
            self._tool_chips_widget.update_records(self._tool_calls)
            return
        while self._tools_box.count():
            item = self._tools_box.takeAt(0)
            if item and item.widget() is not None:
                item.widget().deleteLater()
        self._tool_chips_widget = None
        if self._tool_calls:
            self._tool_chips_widget = ToolCallChips(self._tool_calls, self._trace_body)
            self._tools_box.addWidget(self._tool_chips_widget)

    def _render_body_and_cards(self, *, markdown: bool = False) -> None:
        self._action_cards.clear()
        self._report_cards.clear()
        while self._cards_box.count():
            item = self._cards_box.takeAt(0)
            if item and item.widget() is not None:
                item.widget().deleteLater()

        has_explicit_report = any(str(c.get("type") or "") == "report" for c in self._cards)
        auto_report = (
            extract_market_report_data(
                self._content_text,
                self._tool_calls,
                updated_at=_format_msg_time(self._created_at_ms),
            )
            if (markdown and not has_explicit_report and self._content_text)
            else None
        )

        if auto_report is not None or has_explicit_report:
            self.body_label.hide()
            self._markdown_rendered = False
        else:
            initial_text = self._content_text or ("思考中…" if self._status == "streaming" else "")
            if markdown and self._content_text:
                self._apply_markdown_body()
            else:
                self.body_label.setTextFormat(Qt.TextFormat.PlainText)
                self.body_label.setText(initial_text)
                self._markdown_rendered = False
            self.body_label.setVisible(bool(initial_text))

        if auto_report is not None:
            rc = MarketReportCard(auto_report, self.surface, tokens=self._resolve_tokens())
            rc.action_requested.connect(self.report_action_requested.emit)
            self._report_cards.append(rc)
            self._cards_box.addWidget(rc)

        for card in self._cards:
            ctype = str(card.get("type") or "")
            if ctype == "report":
                rc = MarketReportCard(card, self.surface, tokens=self._resolve_tokens())
                rc.action_requested.connect(self.report_action_requested.emit)
                self._report_cards.append(rc)
                self._cards_box.addWidget(rc)
            elif ctype == "file":
                self._cards_box.addWidget(FileCard(card, self.surface))
            elif ctype == "table" and isinstance(card.get("rows"), list):
                self._cards_box.addWidget(
                    TableCard(str(card.get("title") or "数据表格"), card["rows"], self.surface)
                )
            elif ctype == "action":
                ac = ActionCard(card, self.surface)
                ac.confirm_requested.connect(self.action_confirm_requested.emit)
                ac.reject_requested.connect(self.action_reject_requested.emit)
                aid = str(card.get("action_id") or "")
                if aid:
                    self._action_cards[aid] = ac
                self._cards_box.addWidget(ac)

    def _resolve_tokens(self) -> ThemeTokens:
        """返回当前渲染应使用的主题令牌。"""
        return self._tokens if self._tokens is not None else current_theme_tokens()

    def _apply_markdown_body(self) -> None:
        """按当前主题令牌把正文渲染为 Qt RichText 排版 HTML。"""
        html_text = render_markdown_html(self._content_text, self._resolve_tokens())
        self.body_label.setTextFormat(Qt.TextFormat.RichText)
        self.body_label.setText(html_text)
        self._markdown_rendered = True

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后按新令牌重渲染已完成消息的 Markdown 正文与研判卡。"""
        self._tokens = tokens
        for report_card in self._report_cards:
            report_card.apply_theme(tokens)
        if self._is_user or self._status == "streaming" or not self._markdown_rendered:
            return
        self._apply_markdown_body()

    def set_action_status(self, action_id: str, status: str, detail: str = "") -> None:
        """更新气泡内指定提案确认卡的状态并同步本地卡片缓存。"""
        for card in self._cards:
            if (
                isinstance(card, dict)
                and str(card.get("type") or "") == "action"
                and str(card.get("action_id") or "") == action_id
            ):
                card["status"] = status
                if detail:
                    card["error"] = detail
        widget = self._action_cards.get(action_id)
        if widget is not None:
            widget.set_status(status, detail)

    def _sync_user_bubble_width(self, *, avail_override: int | None = None) -> None:
        """按内容自然宽度舒展用户气泡（最宽与 AI 回复等宽），避免短句被挤成竖长条或首帧变形闪烁。"""
        if not self._is_user:
            return
        avail = avail_override if avail_override is not None else self.width()
        if avail <= 0:
            self.surface.setMinimumWidth(0)
            self.surface.setMaximumWidth(16_777_215)
            return
        lines = (self._content_text or "").splitlines() or [""]
        fm = self.body_label.fontMetrics()
        # 预留左右内边距与 QSS/DPI 误差，避免临界处多折一行；长消息限制在 86% 宽度内更自然。
        natural_w = max(fm.horizontalAdvance(line) for line in lines) + 44
        width_cap = min(avail, max(240, int(avail * 0.86)))
        target_w = max(48, min(width_cap, natural_w))
        if self.surface.maximumWidth() != width_cap:
            self.surface.setMaximumWidth(width_cap)
        if self.surface.minimumWidth() != target_w:
            self.surface.setMinimumWidth(target_w)

    def resizeEvent(self, event: QResizeEvent) -> None:
        """窗口缩放时同步调整用户气泡宽度上限与自然宽度。"""
        super().resizeEvent(event)
        if self._is_user:
            self._sync_user_bubble_width()

    def set_content(self, text: str, *, markdown: bool = False) -> None:
        """更新气泡正文（流式阶段使用纯文本避免抖动，完成态切换 Markdown 或研判卡）。"""
        self._content_text = text
        if self._is_user:
            self.body_label.setText(text)
            self.body_label.setVisible(bool(text))
            self._sync_user_bubble_width()
            return
        if not markdown:
            self.update_streaming_text(text)
            return
        self._render_body_and_cards(markdown=True)

    def update_streaming_text(self, text: str) -> None:
        """流式正文高频快路径：仅更新文本，绝不销毁重建卡片或切换格式。"""
        self._content_text = text
        self._markdown_rendered = False
        if self.body_label.textFormat() != Qt.TextFormat.PlainText:
            self.body_label.setTextFormat(Qt.TextFormat.PlainText)
        self.body_label.setText(text)
        if text and self.body_label.isHidden():
            self.body_label.show()

    def set_reasoning(self, text: str) -> None:
        """更新思考过程文本并内部滚动贴底，避免撑动主回复正文。"""
        self._reasoning_text = text
        self.reasoning_label.setText(text)
        if not self._is_user:
            self._sync_trace_visibility()
            if self._status == "streaming":
                rbar = self._reasoning_scroll.verticalScrollBar()
                if rbar is not None:
                    rbar.setValue(rbar.maximum())

    def finalize_message(
        self,
        *,
        content: str,
        reasoning: str,
        tool_calls: list[dict[str, Any]],
        cards: list[dict[str, Any]],
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: int,
        status: str,
    ) -> None:
        """单次合并更新完成态消息，避免连续多次重排造成页面跳动。"""
        self._content_text = content
        self._reasoning_text = reasoning
        self._tool_calls = list(tool_calls)
        self._cards = list(cards)
        if self._trace_expanded:
            self.reasoning_label.setText(reasoning)
            self._reasoning_populated = bool(reasoning)
            self._rebuild_tools()
            self._tools_populated = bool(self._tool_calls)
        else:
            self._reasoning_populated = False
            self._tools_populated = False
        self._sync_trace_visibility()
        self.update_meta(
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency_ms,
            status=status,
        )
        self._render_body_and_cards(markdown=True)

    def set_tool_calls(self, tool_calls: list[dict[str, Any]]) -> None:
        """更新工具调用胶囊网格。"""
        self._tool_calls = list(tool_calls)
        if not self._is_user:
            self._rebuild_tools()
            self._sync_trace_visibility()

    def set_cards(self, cards: list[dict[str, Any]]) -> None:
        """更新结构化卡片。"""
        self._cards = list(cards)
        if not self._is_user:
            self._render_body_and_cards(markdown=(self._status != "streaming"))

    def set_error(self, error: str) -> None:
        """显示错误文本，并在无正文时隐藏「思考中…」占位文案。"""
        self.error_label.setText(error)
        self.error_label.setVisible(bool(error))
        if error and not self._is_user and not self._content_text:
            self.body_label.hide()

    def update_meta(
        self,
        *,
        model: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
        status: str = "done",
    ) -> None:
        """刷新思考卡片右上角与底部元信息。"""
        self._status = status
        if self._is_user:
            return
        self._model = model or self._model
        self._prompt_tokens = int(prompt_tokens or self._prompt_tokens)
        self._completion_tokens = int(completion_tokens or self._completion_tokens)
        self._latency_ms = int(latency_ms or self._latency_ms)

        self.model_badge.setText(self._model)
        self.model_badge.setVisible(bool(self._model))

        parts: list[str] = []
        if self._latency_ms:
            parts.append(f"{self._latency_ms / 1000.0:.2f}s")
        total = self._prompt_tokens + self._completion_tokens
        if total:
            parts.append(f"{total} tokens")
        if self._model:
            parts.append(self._model)
        if status == "streaming":
            parts.append("生成中…")
        elif status == "cancelled":
            parts.append("已停止")
        elif status == "error":
            parts.append("失败")
        text = " · ".join(parts)

        self.trace_meta_label.setText(text)
        has_trace = bool(self._reasoning_text or self._tool_calls)
        self.meta_label.setText(text)
        self.meta_label.setVisible(bool(text) and not has_trace)
        self.copy_btn.setVisible(bool(self._content_text) and status != "streaming")

    def copy_markdown(self, *, show_dialog: bool = True) -> str:
        """默认复制完整 Markdown 原文，并可选弹出可自由划选复制的预览窗口。"""
        text = self._content_text or ""
        clipboard = QApplication.clipboard()
        if clipboard is not None and text:
            clipboard.setText(text)
        self.copy_btn.setText("已复制")
        QTimer.singleShot(1500, lambda: self.copy_btn.setText("复制 MD"))
        if show_dialog and text:
            dialog = MarkdownCopyDialog(text, parent=self)
            dialog.exec()
        return text


__all__ = ["MarkdownCopyDialog", "MessageBubble"]
