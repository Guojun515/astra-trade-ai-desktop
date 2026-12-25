"""AI 对话工作台与抽屉专用 QSS 片段（从 styles.py 拆分以降低单文件体积）。"""

from __future__ import annotations

from astra_trade.desktop.styles.tokens import ThemeTokens


def _overlay_rgba(surface: str, alpha: float = 0.78) -> str:
    """把 hex 表面色转为半透明 rgba。"""
    digits = surface.lstrip("#")
    red, green, blue = (int(digits[i : i + 2], 16) for i in (0, 2, 4))
    return f"rgba({red}, {green}, {blue}, {alpha})"


def build_chat_stylesheet(tokens: ThemeTokens) -> str:
    """生成 AI 对话工作台、消息卡片、工具胶囊与输入区 QSS。"""
    return f"""
/* ---------------------------------------------------------------- AI 对话工作台 */
QSplitter#AgentSplitter::handle {{
    background: transparent;
}}
QSplitter#AgentSplitter::handle:hover {{
    background-color: {tokens.accent_soft};
    border-radius: 3px;
}}
QLineEdit#SidebarSearch {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 6px;
    padding: 2px 9px;
    min-height: 22px;
    font-size: 12px;
}}
QLineEdit#SidebarSearch:focus {{
    background-color: {tokens.surface};
    border-color: {tokens.accent};
}}
QPushButton#SidebarNewChatBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: {tokens.accent};
    font-size: 12px;
    font-weight: 600;
    padding: 1px 6px;
}}
QPushButton#SidebarNewChatBtn:hover {{
    background-color: {tokens.accent_soft};
}}
QFrame#ChatSessionRow {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
}}
QFrame#ChatSessionRow:hover {{
    background-color: {tokens.surface_alt};
}}
QFrame#ChatSessionRow[selected="true"] {{
    background-color: {tokens.accent_soft};
    border-color: {_overlay_rgba(tokens.accent, 0.22)};
}}
QLabel#ChatSessionTitle {{
    color: {tokens.text};
    font-size: 12.5px;
    font-weight: 500;
    background: transparent;
}}
QLabel#ChatSessionModePill {{
    background-color: {tokens.surface_alt};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
    border-radius: 6px;
    padding: 1px 5px;
    font-size: 10px;
    font-weight: 600;
}}
QLabel#ChatSessionModePill[tone="danger"] {{
    background-color: {tokens.danger_soft};
    color: {tokens.danger};
    border-color: {_overlay_rgba(tokens.danger, 0.35)};
}}
QLabel#ChatSessionTime {{
    color: {tokens.muted};
    font-size: 10.5px;
    background: transparent;
}}
QLabel#ChatHeaderTitle {{
    color: {tokens.text};
    font-size: 15px;
    font-weight: 700;
    background: transparent;
}}
QLabel#ChatStatusPill {{
    border-radius: 6px;
    padding: 2px 8px;
    min-height: 16px;
    font-size: 11px;
    font-weight: 600;
    background-color: {tokens.surface_alt};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
}}
QLabel#ChatStatusPill[tone="ok"] {{
    background-color: {tokens.down_soft};
    color: {tokens.down};
    border-color: {_overlay_rgba(tokens.down, 0.30)};
}}
QLabel#ChatStatusPill[tone="accent"] {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
    border-color: {_overlay_rgba(tokens.accent, 0.30)};
}}
QLabel#ChatStatusPill[tone="danger"] {{
    background-color: {tokens.danger_soft};
    color: {tokens.danger};
    border-color: {_overlay_rgba(tokens.danger, 0.30)};
}}
QPushButton#HeaderActionBtn {{
    background-color: {tokens.surface};
    color: {tokens.text};
    border: 1px solid {tokens.border};
    border-radius: 6px;
    padding: 4px 10px;
    min-height: 20px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#HeaderActionBtn:hover {{
    background-color: {tokens.elevated};
    border-color: {tokens.border_strong};
}}
QPushButton#HeaderActionBtn[tone="danger"] {{
    color: {tokens.danger};
}}
QPushButton#HeaderActionBtn[tone="danger"]:hover {{
    background-color: {tokens.danger_soft};
    border-color: {tokens.danger};
}}
QFrame#ChatUserBubble {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 14px;
}}
QFrame#ChatAssistantBubble {{
    background: transparent;
    border: none;
}}
QLabel#ChatAgentAvatar {{
    background-color: {tokens.accent};
    color: {tokens.on_accent};
    border-radius: 13px;
    font-size: 10px;
    font-weight: 700;
}}
QLabel#ChatAgentName {{
    color: {tokens.text};
    font-size: 13px;
    font-weight: 600;
    background: transparent;
}}
QLabel#ChatModelBadge {{
    background-color: {tokens.surface_alt};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
    border-radius: 6px;
    padding: 1px 7px;
    font-size: 10.5px;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
}}
QLabel#ChatUserBody {{
    color: {tokens.text};
    font-size: 14px;
    background: transparent;
}}
QLabel#ChatBody {{
    color: {tokens.text};
    font-size: 14px;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", sans-serif;
    background: transparent;
}}
QScrollArea#ChatMessagesScroll, QScrollArea#ChatMessagesScroll > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QScrollArea#ChatMessagesScroll QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 4px 0px 4px 0px;
}}
QScrollArea#ChatMessagesScroll QScrollBar::handle:vertical {{
    background: {_overlay_rgba(tokens.muted, 0.30)};
    border-radius: 3px;
    min-height: 28px;
}}
QScrollArea#ChatMessagesScroll QScrollBar::handle:vertical:hover {{
    background: {_overlay_rgba(tokens.muted, 0.55)};
}}
QScrollArea#ChatMessagesScroll QScrollBar::add-line:vertical,
QScrollArea#ChatMessagesScroll QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QLabel#ChatMetaLabel {{
    color: {tokens.muted};
    font-size: 11px;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    background: transparent;
}}
QPushButton#ChatCopyButton {{
    background: transparent;
    border: 1px solid {tokens.border};
    border-radius: 6px;
    color: {tokens.muted};
    font-size: 11px;
    padding: 2px 8px;
}}
QPushButton#ChatCopyButton:hover {{
    color: {tokens.accent};
    border-color: {tokens.accent};
}}
QFrame#ChatTraceCard {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 8px;
}}
QPushButton#ChatReasoningToggle {{
    background: transparent;
    border: none;
    color: {tokens.text};
    font-size: 12px;
    font-weight: 600;
    padding: 2px 4px;
    text-align: left;
}}
QPushButton#ChatReasoningToggle:hover {{
    color: {tokens.accent};
}}
QFrame#ChatReasoningBlock {{
    background-color: {tokens.surface};
    border: 1px solid {tokens.border};
    border-left: 3px solid {tokens.border_strong};
    border-radius: 6px;
}}
QScrollArea#ChatReasoningScroll, QScrollArea#ChatReasoningScroll > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QLabel#ChatReasoningText {{
    color: {tokens.muted};
    font-size: 12px;
    background: transparent;
}}
QPushButton#ChatToolChip {{
    background-color: {tokens.surface};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
    border-radius: 6px;
    padding: 4px 10px;
    min-height: 20px;
    font-size: 11px;
    font-weight: 500;
    text-align: left;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
}}
QPushButton#ChatToolChip:hover {{
    border-color: {tokens.border_strong};
}}
QPushButton#ChatToolChip:checked {{
    border-color: {tokens.accent};
    background-color: {tokens.accent_soft};
    color: {tokens.text};
}}
QPushButton#ChatToolChip[status="ok"] {{
    background-color: {tokens.down_soft};
    color: {tokens.down};
    border-color: {_overlay_rgba(tokens.down, 0.30)};
}}
QPushButton#ChatToolChip[status="error"] {{
    background-color: {tokens.danger_soft};
    color: {tokens.danger};
    border-color: {_overlay_rgba(tokens.danger, 0.40)};
}}
QPushButton#ChatToolChip[status="running"] {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
    border-color: {tokens.accent};
}}
QLabel#ChatToolDetailTitle {{
    color: {tokens.text};
    font-size: 12px;
    font-weight: 600;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    background: transparent;
}}
QFrame#ChatReportCard {{
    background-color: {tokens.surface};
    border: 1px solid {tokens.border};
    border-radius: 10px;
}}
QLabel#ReportTitle {{
    color: {tokens.text};
    font-size: 15px;
    font-weight: 700;
    background: transparent;
}}
QLabel#ReportSentimentPill {{
    border-radius: 6px;
    padding: 2px 9px;
    font-size: 11px;
    font-weight: 600;
    background-color: {tokens.surface_alt};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
}}
QLabel#ReportSentimentPill[tone="danger"] {{
    background-color: {tokens.danger_soft};
    color: {tokens.danger};
    border-color: {_overlay_rgba(tokens.danger, 0.40)};
}}
QLabel#ReportSentimentPill[tone="success"] {{
    background-color: {tokens.down_soft};
    color: {tokens.down};
    border-color: {_overlay_rgba(tokens.down, 0.35)};
}}
QFrame#ReportMetricTile {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 8px;
}}
QLabel#ReportMetricLabel {{
    color: {tokens.muted};
    font-size: 11px;
    background: transparent;
}}
QLabel#ReportMetricValue {{
    color: {tokens.text};
    font-size: 15px;
    font-weight: 700;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", monospace;
    background: transparent;
}}
QLabel#ReportMetricValue[tone="danger"] {{
    color: {tokens.danger};
}}
QLabel#ReportMetricValue[tone="success"] {{
    color: {tokens.down};
}}
QLabel#ReportMetricSub {{
    color: {tokens.muted};
    font-size: 10.5px;
    background: transparent;
}}
QFrame#ReportSectionBox {{
    background-color: transparent;
    border: none;
    border-radius: 0px;
}}
QLabel#ReportSectionTitle {{
    color: {tokens.text};
    font-size: 14px;
    font-weight: 600;
    background: transparent;
}}
QPushButton#ReportActionBtn {{
    background-color: {tokens.surface};
    color: {tokens.text};
    border: 1px solid {tokens.border};
    border-radius: 6px;
    padding: 4px 12px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#ReportActionBtn:hover {{
    background-color: {tokens.accent_soft};
    border-color: {tokens.accent};
    color: {tokens.accent};
}}
QLabel#DangerPill {{
    background-color: {tokens.danger_soft};
    color: {tokens.danger};
    border: 1px solid {_overlay_rgba(tokens.danger, 0.45)};
    border-radius: 6px;
    padding: 2px 8px;
    min-height: 16px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#DangerText {{
    color: {tokens.danger};
    font-size: 12px;
    background: transparent;
}}
QFrame#ChatComposer {{
    background-color: {tokens.surface};
    border: 1px solid {tokens.border_strong};
    border-radius: 10px;
}}
QPlainTextEdit#ChatComposerEdit {{
    background: transparent;
    border: none;
    color: {tokens.text};
    font-size: 13px;
    padding: 2px 2px;
    selection-background-color: {tokens.accent};
    selection-color: {tokens.on_accent};
}}
QListWidget#ChatSkillPopup {{
    background-color: {tokens.surface};
    border: 1px solid {tokens.border_strong};
    border-radius: 8px;
    padding: 4px;
    color: {tokens.text};
    font-size: 12.5px;
    outline: none;
}}
QListWidget#ChatSkillPopup::item {{
    padding: 6px 10px;
    border-radius: 6px;
}}
QListWidget#ChatSkillPopup::item:selected,
QListWidget#ChatSkillPopup::item:hover {{
    background-color: {tokens.accent_soft};
    color: {tokens.accent};
}}
QFrame#ComposerSkillPill {{
    background-color: {tokens.surface_alt};
    border: 1px solid {tokens.border};
    border-radius: 8px;
}}
QLabel#ComposerSkillPillText {{
    color: {tokens.text};
    font-size: 11.5px;
    background: transparent;
}}
QPushButton#ComposerPillClose {{
    background: transparent;
    border: none;
    border-radius: 6px;
    color: {tokens.muted};
    font-size: 13px;
    font-weight: 600;
    padding: 0px;
    min-height: 0px;
}}
QPushButton#ComposerPillClose:hover {{
    background-color: {tokens.danger_soft};
    color: {tokens.danger};
}}
QPushButton#ComposerToolBtn {{
    background-color: {tokens.surface_alt};
    color: {tokens.text};
    border: 1px solid {tokens.border};
    border-radius: 6px;
    padding: 2px 9px;
    min-height: 20px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#ComposerToolBtn:hover {{
    background-color: {tokens.elevated};
    border-color: {tokens.border_strong};
}}
QComboBox#ComposerCombo {{
    background-color: {tokens.surface_alt};
    color: {tokens.text};
    border: 1px solid {tokens.border};
    border-radius: 6px;
    padding: 1px 22px 1px 8px;
    min-height: 22px;
    font-size: 12px;
    font-weight: 500;
}}
QComboBox#ComposerCombo:hover {{
    border-color: {tokens.border_strong};
    background-color: {tokens.elevated};
}}
QComboBox#ComposerCombo::drop-down {{
    border: none;
    width: 20px;
    background: transparent;
}}
QLabel#ComposerWarningPill {{
    border-radius: 6px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 500;
    background-color: {tokens.surface_alt};
    color: {tokens.muted};
    border: 1px solid {tokens.border};
}}
QLabel#ComposerWarningPill[tone="warning"] {{
    background-color: {tokens.warning_soft};
    color: {tokens.warning};
    border-color: {_overlay_rgba(tokens.warning, 0.35)};
}}
QLabel#ComposerWarningPill[tone="danger"] {{
    background-color: {tokens.danger_soft};
    color: {tokens.danger};
    border-color: {_overlay_rgba(tokens.danger, 0.35)};
}}
"""


__all__ = ["build_chat_stylesheet"]
