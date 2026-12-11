"""AI Agent 研判与对话工作台页面：自动研判流、真实工具调用详情与未实现功能禁用提示。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from html import escape
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.services.api_client import SupervisorApiClient
from astra_trade.desktop.theme.icons import make_icon
from astra_trade.desktop.viewmodels.context import DesktopContext
from astra_trade.desktop.viewmodels.formatting import time_text
from astra_trade.desktop.viewmodels.labels import AGENT_ACTION, DIRECTION, TOOL_STATUS, code_label
from astra_trade.desktop.views.base import BasePage
from astra_trade.desktop.widgets.alert_banner import AlertBanner
from astra_trade.desktop.widgets.combo import ComboBox
from astra_trade.desktop.widgets.empty_state import EmptyStateWidget
from astra_trade.desktop.widgets.loading import LoadingButton
from astra_trade.desktop.widgets.master_list import MasterListItem
from astra_trade.desktop.widgets.panel import Panel
from astra_trade.desktop.widgets.status_badge import StatusBadge
from astra_trade.desktop.widgets.toast import show_toast

_QUICK_PROMPTS: tuple[str, ...] = (
    "分析当前持仓风险",
    "扫描监控币种机会",
    "复盘今日盈亏",
)
_AUTO_QUICK_PROMPTS: tuple[str, ...] = (
    "立即复盘当前持仓",
    "评估 BTC-USDT 盘面",
    "检查策略风控状态",
)
_PAGE_SIZE = 20
_MAX_LOADED_DECISIONS = 100
_MAX_TOOL_PREVIEW_CHARS = 240
_ACTION_FILTER_TRADE_ONLY = "__trade__"
_TIME_RANGES: tuple[tuple[str, str], ...] = (
    ("全部时间", ""),
    ("今天", "today"),
    ("近 3 天", "3d"),
    ("近 7 天", "7d"),
)


def _date_heading(ts_ms: Any) -> str:
    """将毫秒时间戳格式化为本地日期分组标题。"""
    if ts_ms is None or ts_ms == "":
        return ""
    try:
        dt = datetime.fromtimestamp(float(ts_ms) / 1000.0).date()
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    today = datetime.now().date()
    if dt == today:
        return f"今天 · {dt.isoformat()}"
    if dt == today - timedelta(days=1):
        return f"昨天 · {dt.isoformat()}"
    return dt.isoformat()


def _since_ms_for_range(range_code: str) -> int | None:
    """把时间范围编码转换为起始毫秒时间戳。"""
    if not range_code:
        return None
    now = datetime.now()
    if range_code == "today":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return int(start.timestamp() * 1000)
    if range_code == "3d":
        return int((now - timedelta(days=3)).timestamp() * 1000)
    if range_code == "7d":
        return int((now - timedelta(days=7)).timestamp() * 1000)
    return None


def _short_time_text(ts_ms: Any) -> str:
    """将毫秒时间戳格式化为紧凑本地时间，避免左侧栏标签溢出。"""
    if ts_ms is None or ts_ms == "":
        return ""
    try:
        dt = datetime.fromtimestamp(float(ts_ms) / 1000.0)
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    if dt.date() == datetime.now().date():
        return dt.strftime("%H:%M")
    return dt.strftime("%m-%d %H:%M")


def _compact_json(value: Any) -> str:
    """将工具入参或结果序列化为单行摘要文本。"""
    if value is None or value == "" or value == {}:
        return "无参数"
    if isinstance(value, str):
        text = value.strip()
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except TypeError:
            text = str(value)
    if len(text) > _MAX_TOOL_PREVIEW_CHARS:
        return f"{text[:_MAX_TOOL_PREVIEW_CHARS]}…"
    return text


def _format_confidence(value: Any) -> str | None:
    """安全格式化置信度百分比。"""
    if value is None or value == "":
        return None
    try:
        ratio = float(value)
    except (TypeError, ValueError):
        return None
    return f"置信度 {ratio * 100:.1f}%"


def _make_dot_icon(color: str, size: int = 8) -> QIcon:
    """绘制单一平滑圆点图标，避免与文字圆点重叠。"""
    scale = 2
    canvas = size * scale
    pixmap = QPixmap(canvas, canvas)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(0, 0, canvas, canvas)
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return QIcon(pixmap)


def _action_badge_spec(action: str, direction: str) -> tuple[str, str]:
    """把 AI 动作与方向映射为最醒目的头部语义徽章（遵循红涨绿跌规范）。"""
    act = action.strip().lower()
    raw_dir = direction.strip().lower()
    if not act or act == "hold":
        return ("观望", "neutral")
    if act == "open_direct":
        if raw_dir in {"buy", "long"}:
            return ("开多", "danger")
        if raw_dir in {"sell", "short"}:
            return ("开空", "success")
        return ("开仓", "warning")
    if act == "create_grid":
        return ("创建网格", "warning")
    if act == "update_strategy":
        return ("调仓", "warning")
    if act == "close_position":
        return ("平仓", "warning")
    if act == "early_exit":
        return ("提前退出", "warning")
    if act == "stop_strategy":
        return ("停止策略", "warning")
    return (code_label(AGENT_ACTION, act), "neutral")


def _extract_symbols(item: dict[str, Any]) -> list[str]:
    """提取卡片头部展示的去重交易对列表。"""
    ordered: list[str] = []
    seen: set[str] = set()
    candidates: list[Any] = [item.get("symbol")]
    decision_payload = item.get("decision")
    if isinstance(decision_payload, dict):
        extra = decision_payload.get("symbols")
        if isinstance(extra, list):
            candidates.extend(extra)
        elif decision_payload.get("symbol"):
            candidates.append(decision_payload.get("symbol"))
    for raw in candidates:
        sym = str(raw or "").strip().upper()
        if sym and sym not in seen:
            seen.add(sym)
            ordered.append(sym)
    return ordered


def _format_decision_body_html(reason: str) -> str:
    """格式化决策正文 HTML：增大行高并加粗首句关键结论。"""
    text = reason.strip() or "已完成一轮行情研判。"
    split_pos = -1
    for sep in ("\n", "。"):
        pos = text.find(sep)
        if pos > 0:
            end = pos + (1 if sep == "。" else 0)
            if split_pos == -1 or end < split_pos:
                split_pos = end
    if 0 < split_pos < len(text):
        lead = escape(text[:split_pos].strip())
        rest = escape(text[split_pos:].lstrip("\n "))
        if rest:
            body_html = f"<b>{lead}</b><br/>{rest.replace(chr(10), '<br/>')}"
        else:
            body_html = f"<b>{lead}</b>"
    else:
        body_html = escape(text).replace("\n", "<br/>")
    return f"<div style='line-height: 155%;'>{body_html}</div>"


class _ToolToggleButton(QPushButton):
    """带右对齐展开/收起指示的工具调用折叠条按钮。"""

    def __init__(self, summary_text: str, parent: QWidget | None = None) -> None:
        """创建工具调用折叠条。"""
        super().__init__(parent)
        self._summary_text = summary_text
        self._expanded = False
        self.setObjectName("ToolPill")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        super().setText("")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(8)
        self._left_label = QLabel(summary_text, self)
        self._left_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._right_label = QLabel("展开 ▾", self)
        self._right_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._left_label, 1, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self._right_label, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_expanded(self, expanded: bool) -> None:
        """同步右对齐的展开/收起文案。"""
        self._expanded = bool(expanded)
        self._right_label.setText("收起 ▴" if self._expanded else "展开 ▾")

    def text(self) -> str:
        """返回完整可读摘要文本，供无障碍与测试校验使用。"""
        suffix = "收起 ▴" if self._expanded else "展开 ▾"
        return f"{self._summary_text}  {suffix}"


class AiAgentPage(BasePage):
    """AI Agent 研判与对话工作台。

    左侧区分「自动化」与「对话」两类工作流：
    1. 自动化视图展示「自动研判分析流」、按币种与动作筛选、真实决策流及工具调用详情；
    2. 对话视图提供可点击预览的「交互式对话（规划中）」占位工作台，
       多会话创建、自由文本对话、快捷指令、单轮模型与多 Skill 切换统一置为禁用态并附带说明。
    """

    requires_account = False

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建 AI Agent 工作台页面。"""
        super().__init__(
            "AI Agent",
            "自动化研判监控流与交互式 AI 对话工作台。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._agent_config: dict[str, Any] = {}
        self._agent_status: dict[str, Any] = {}
        self._models: list[dict[str, Any]] = []
        self._decisions: list[dict[str, Any]] = []
        self._tool_calls: list[dict[str, Any]] = []
        self._active_mode: str = "automation"
        self._selected_symbol: str = ""
        self._selected_action: str = ""
        self._selected_time_range: str = ""
        self._has_more: bool = False
        self._loading_more: bool = False
        self._loaded_pages: int = 1
        self._has_server_sync: bool = False
        self._force_replace_next: bool = False
        self._pending_refresh_data: dict[str, Any] | None = None
        self._load_more_seq: int = 0
        self._suppress_auto_load_more: bool = False
        self.load_more_button: LoadingButton | None = None
        self._render_signature: str | None = None
        self._banner_route = "llm"

        # 页头操作：刷新 + 模型日志 + Agent 配置 ---------------------------
        self.refresh_button = LoadingButton("刷新", self, color=tokens.muted)
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.setIcon(make_icon("refresh", tokens.muted, size=15))
        self.refresh_button.setIconSize(QSize(15, 15))
        self.refresh_button.clicked.connect(self._refresh_with_loading)
        self.register_refresh_button(self.refresh_button)

        self.logs_button = QPushButton("模型日志", self)
        self.logs_button.setObjectName("Ghost")
        self.logs_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.logs_button.setIcon(make_icon("audit", tokens.muted, size=15))
        self.logs_button.setIconSize(QSize(15, 15))
        self.logs_button.clicked.connect(lambda: self.navigation_requested.emit("ai_logs"))

        self.config_button = QPushButton("Agent 配置", self)
        self.config_button.setObjectName("Ghost")
        self.config_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.config_button.setIcon(make_icon("sliders", tokens.muted, size=15))
        self.config_button.setIconSize(QSize(15, 15))
        self.config_button.clicked.connect(lambda: self.navigation_requested.emit("agent_config"))

        self.add_header_action(self.refresh_button)
        self.add_header_action(self.logs_button)
        self.add_header_action(self.config_button)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)

        # 左侧：搜索 + 可折叠独立滚动「自动化 / 对话」分区（252px）-----------
        self.history_panel = Panel("工作流与对话", "区分自动化研判与自由对话", self)
        self.history_panel.setFixedWidth(252)

        self.sidebar_search = QLineEdit(self.history_panel)
        self.sidebar_search.setPlaceholderText("搜索任务或对话…")
        self.sidebar_search.setClearButtonEnabled(True)
        self.sidebar_search.setFixedHeight(30)
        self.sidebar_search.textChanged.connect(self._filter_sidebar)
        self.history_panel.add_widget(self.sidebar_search)

        self.auto_section_toggle = QPushButton("▾ 自动化 (1)", self.history_panel)
        self.auto_section_toggle.setObjectName("SidebarSectionToggle")
        self.auto_section_toggle.setFixedHeight(26)
        self.auto_section_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_section_toggle.clicked.connect(self._toggle_auto_section)
        self.history_panel.add_widget(self.auto_section_toggle)

        self.auto_scroll = QScrollArea(self.history_panel)
        self.auto_scroll.setWidgetResizable(True)
        self.auto_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.auto_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.auto_scroll.setMinimumHeight(74)
        self.auto_scroll.setMaximumHeight(200)
        auto_container = QWidget(self.auto_scroll)
        self._automation_list_layout = QVBoxLayout(auto_container)
        self._automation_list_layout.setContentsMargins(0, 2, 0, 2)
        self._automation_list_layout.setSpacing(6)
        self.stream_item = MasterListItem("auto-stream", "自动研判分析流", auto_container)
        self.stream_item.set_selected(True)
        self.stream_item.set_status("等待同步", "neutral")
        self.stream_item.set_chips([("等待首次研判", "neutral")])
        self.stream_item.clicked.connect(lambda _key: self._switch_mode("automation"))
        self._automation_list_layout.addWidget(self.stream_item)
        self._automation_list_layout.addStretch(1)
        self.auto_scroll.setWidget(auto_container)
        self.history_panel.add_widget(self.auto_scroll)

        section_divider = QFrame(self.history_panel)
        section_divider.setObjectName("HLine")
        section_divider.setFixedHeight(1)
        self.history_panel.add_widget(section_divider)

        chat_header = QHBoxLayout()
        chat_header.setContentsMargins(0, 2, 0, 0)
        chat_header.setSpacing(6)
        self.chat_section_toggle = QPushButton("▾ 对话", self.history_panel)
        self.chat_section_toggle.setObjectName("SidebarSectionToggle")
        self.chat_section_toggle.setFixedHeight(26)
        self.chat_section_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chat_section_toggle.clicked.connect(self._toggle_chat_section)
        self.new_chat_button = QPushButton("+ 新建", self.history_panel)
        self.new_chat_button.setObjectName("Ghost")
        self.new_chat_button.setFixedHeight(26)
        self.new_chat_button.setEnabled(False)
        self.new_chat_button.setToolTip("暂未实现：多会话创建与历史持久化将在后续版本开放")
        chat_header.addWidget(self.chat_section_toggle, 1, Qt.AlignmentFlag.AlignVCenter)
        chat_header.addWidget(self.new_chat_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.history_panel.add_layout(chat_header)

        self.chat_scroll = QScrollArea(self.history_panel)
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        chat_container = QWidget(self.chat_scroll)
        self._chat_list_layout = QVBoxLayout(chat_container)
        self._chat_list_layout.setContentsMargins(0, 2, 0, 2)
        self._chat_list_layout.setSpacing(6)
        self.chat_preview_item = MasterListItem("chat-preview", "交互式对话", chat_container)
        self.chat_preview_item.set_selected(False)
        self.chat_preview_item.set_status("规划中", "neutral")
        self.chat_preview_item.set_chips([("持仓诊断", "neutral"), ("复盘问答", "neutral")])
        self.chat_preview_item.setToolTip("点击预览交互式对话工作台（功能规划中）")
        self.chat_preview_item.clicked.connect(lambda _key: self._switch_mode("chat"))
        self._chat_list_layout.addWidget(self.chat_preview_item)

        self.history_hint = QLabel("多会话存档与流式问答暂未开放", chat_container)
        self.history_hint.setObjectName("FieldHint")
        self.history_hint.setWordWrap(True)
        self._chat_list_layout.addWidget(self.history_hint)
        self._chat_list_layout.addStretch(1)
        self.chat_scroll.setWidget(chat_container)
        self.history_panel.add_widget(self.chat_scroll, 1)
        body.addWidget(self.history_panel)

        # 右侧：双模式主工作台卡片（自动化视图 / 对话预览视图）----------------
        self.chat_card = QFrame(self)
        self.chat_card.setObjectName("Card")
        card_layout = QVBoxLayout(self.chat_card)
        card_layout.setContentsMargins(16, 12, 16, 12)
        card_layout.setSpacing(0)

        self.workspace_stack = QStackedWidget(self.chat_card)
        card_layout.addWidget(self.workspace_stack, 1)

        # 视图 1：自动化研判流（紧凑头部 + 消息流 + 底部快捷研判栏）
        self.automation_view = QWidget(self.workspace_stack)
        auto_layout = QVBoxLayout(self.automation_view)
        auto_layout.setContentsMargins(0, 0, 0, 0)
        auto_layout.setSpacing(8)

        top_strip = QHBoxLayout()
        top_strip.setContentsMargins(0, 0, 0, 0)
        top_strip.setSpacing(8)
        self.session_title = QLabel("自动研判分析流", self.automation_view)
        self.session_title.setObjectName("SectionTitle")
        self.skill_badge = QLabel("Skill: 内置默认策略", self.automation_view)
        self.skill_badge.setObjectName("MetaPill")
        self.skill_badge.setToolTip("当前固定使用内置默认策略提示词；多 Skill 模板切换暂未开放")
        self.model_summary_label = QLabel("默认绑定", self.automation_view)
        self.model_summary_label.setObjectName("MetaPillMono")
        top_strip.addWidget(self.session_title, 0, Qt.AlignmentFlag.AlignVCenter)
        top_strip.addWidget(self.skill_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        top_strip.addWidget(self.model_summary_label, 0, Qt.AlignmentFlag.AlignVCenter)
        top_strip.addStretch(1)

        self.auto_status_button = QPushButton("自动调度：已关闭", self.automation_view)
        self.auto_status_button.setObjectName("AutoStatusPill")
        self.auto_status_button.setFixedHeight(32)
        self.auto_status_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_status_button.setIcon(_make_dot_icon(tokens.muted, size=8))
        self.auto_status_button.setIconSize(QSize(8, 8))
        self.auto_status_button.setToolTip(
            "自动调度由「Agent 配置」统一管理，点击前往开启或关闭；关闭时仍可点击「立即分析」手动研判"
        )
        self.auto_status_button.clicked.connect(
            lambda: self.navigation_requested.emit("agent_config")
        )

        self.run_button = LoadingButton("立即分析", self.automation_view, color=tokens.on_accent)
        self.run_button.setObjectName("Primary")
        self.run_button.setProperty("compact", "true")
        self.run_button.setFixedHeight(32)
        self.run_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_button.setIcon(make_icon("spark", tokens.on_accent, size=14))
        self.run_button.setIconSize(QSize(14, 14))
        self.run_button.setToolTip("立即触发一轮后台 AI 行情分析与工具调用")
        self.run_button.clicked.connect(self._trigger_analysis)

        top_strip.addWidget(self.auto_status_button, 0, Qt.AlignmentFlag.AlignVCenter)
        top_strip.addWidget(self.run_button, 0, Qt.AlignmentFlag.AlignVCenter)
        auto_layout.addLayout(top_strip)

        # 条件状态提示横幅（模型未配置 / 自动调度未开启）
        self.banner_action_btn = QPushButton("去配置模型 →", self.automation_view)
        self.banner_action_btn.setObjectName("LinkButton")
        self.banner_action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.banner_action_btn.clicked.connect(
            lambda: self.navigation_requested.emit(self._banner_route)
        )
        self.status_banner = AlertBanner(
            "",
            "warning",
            self.automation_view,
            trailing=self.banner_action_btn,
        )
        self.status_banner.hide()
        auto_layout.addWidget(self.status_banner)

        # 紧凑筛选栏（直接呈现币种 / 动作 / 时间范围，去掉冗余前缀文字）
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(6)
        self.symbol_filter = ComboBox(self.automation_view)
        self.symbol_filter.setObjectName("CompactFilter")
        self.symbol_filter.setMinimumWidth(130)
        self.symbol_filter.setFixedHeight(28)
        self.symbol_filter.addItem("全部币种", "")
        self.symbol_filter.currentIndexChanged.connect(self._on_filter_changed)

        self.action_filter = ComboBox(self.automation_view)
        self.action_filter.setObjectName("CompactFilter")
        self.action_filter.setMinimumWidth(124)
        self.action_filter.setFixedHeight(28)
        self.action_filter.addItem("全部动作", "")
        self.action_filter.addItem("仅交易与策略", _ACTION_FILTER_TRADE_ONLY)
        for code, label in AGENT_ACTION.items():
            self.action_filter.addItem(label, code)
        self.action_filter.currentIndexChanged.connect(self._on_filter_changed)

        self.time_filter = ComboBox(self.automation_view)
        self.time_filter.setObjectName("CompactFilter")
        self.time_filter.setMinimumWidth(104)
        self.time_filter.setFixedHeight(28)
        for label, code in _TIME_RANGES:
            self.time_filter.addItem(label, code)
        self.time_filter.currentIndexChanged.connect(self._on_filter_changed)

        self.filter_reset_button = QPushButton("重置", self.automation_view)
        self.filter_reset_button.setObjectName("Ghost")
        self.filter_reset_button.setProperty("compact", "true")
        self.filter_reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.filter_reset_button.setFixedHeight(28)
        self.filter_reset_button.clicked.connect(self._reset_filters)
        self.filter_reset_button.hide()

        self.filter_count_label = QLabel("共 0 条", self.automation_view)
        self.filter_count_label.setObjectName("FieldHint")

        filter_row.addWidget(self.symbol_filter, 0, Qt.AlignmentFlag.AlignVCenter)
        filter_row.addWidget(self.action_filter, 0, Qt.AlignmentFlag.AlignVCenter)
        filter_row.addWidget(self.time_filter, 0, Qt.AlignmentFlag.AlignVCenter)
        filter_row.addWidget(self.filter_reset_button, 0, Qt.AlignmentFlag.AlignVCenter)
        filter_row.addStretch(1)
        filter_row.addWidget(self.filter_count_label, 0, Qt.AlignmentFlag.AlignVCenter)
        auto_layout.addLayout(filter_row)

        divider = QFrame(self.automation_view)
        divider.setObjectName("HLine")
        divider.setFixedHeight(1)
        auto_layout.addWidget(divider)

        # 中部滚动消息流（从旧到新排列，最新在最底部，向上到顶加载更早历史）
        self.message_scroll = QScrollArea(self.automation_view)
        self.message_scroll.setWidgetResizable(True)
        self.message_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.message_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.message_scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        scrollbar = self.message_scroll.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.valueChanged.connect(self._on_scroll_value_changed)

        self.message_container = QWidget(self.message_scroll)
        self.message_container.setMaximumWidth(900)
        self.message_layout = QVBoxLayout(self.message_container)
        self.message_layout.setContentsMargins(14, 6, 14, 10)
        self.message_layout.setSpacing(12)
        self.message_layout.addStretch(1)
        self.message_scroll.setWidget(self.message_container)
        auto_layout.addWidget(self.message_scroll, 1)

        self.new_results_button = QPushButton("", self.automation_view)
        self.new_results_button.setObjectName("ToolPill")
        self.new_results_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_results_button.hide()
        self.new_results_button.clicked.connect(self._apply_pending_refresh)
        auto_layout.addWidget(self.new_results_button)

        # 底部固定吸附快捷指令 / 单次研判输入栏（形成工作台闭环）
        self.auto_command_bar = QFrame(self.automation_view)
        self.auto_command_bar.setObjectName("AutoCommandBar")
        cmd_layout = QVBoxLayout(self.auto_command_bar)
        cmd_layout.setContentsMargins(0, 8, 0, 0)
        cmd_layout.setSpacing(6)

        cmd_quick_row = QHBoxLayout()
        cmd_quick_row.setContentsMargins(0, 0, 0, 0)
        cmd_quick_row.setSpacing(6)
        self.auto_quick_buttons: list[QPushButton] = []
        for prompt in _AUTO_QUICK_PROMPTS:
            chip = QPushButton(prompt, self.auto_command_bar)
            chip.setObjectName("AutoQuickChip")
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setToolTip(f"快捷触发单次研判（关注：{prompt}）")
            chip.clicked.connect(lambda _checked=False, text=prompt: self._submit_auto_command(text))
            self.auto_quick_buttons.append(chip)
            cmd_quick_row.addWidget(chip)
        cmd_quick_row.addStretch(1)
        cmd_hint = QLabel("快捷研判 · 自由对话开发中", self.auto_command_bar)
        cmd_hint.setObjectName("FieldHint")
        cmd_quick_row.addWidget(cmd_hint)
        cmd_layout.addLayout(cmd_quick_row)

        cmd_input_row = QHBoxLayout()
        cmd_input_row.setContentsMargins(0, 0, 0, 0)
        cmd_input_row.setSpacing(8)
        self.auto_input_box = QLineEdit(self.auto_command_bar)
        self.auto_input_box.setFixedHeight(32)
        self.auto_input_box.setPlaceholderText(
            "输入补充研判关注点，或点击上方快捷指令触发单次研判（自由对话开发中）…"
        )
        self.auto_input_box.returnPressed.connect(self._submit_auto_command)
        self.auto_send_button = QPushButton("立即研判", self.auto_command_bar)
        self.auto_send_button.setObjectName("Primary")
        self.auto_send_button.setProperty("compact", "true")
        self.auto_send_button.setFixedHeight(32)
        self.auto_send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_send_button.setToolTip("以当前指令意图触发一次实时 Agent 分析")
        self.auto_send_button.clicked.connect(lambda: self._submit_auto_command())
        cmd_input_row.addWidget(self.auto_input_box, 1)
        cmd_input_row.addWidget(self.auto_send_button, 0)
        cmd_layout.addLayout(cmd_input_row)
        auto_layout.addWidget(self.auto_command_bar)

        # 视图 2：交互式对话预览（规划中占位 + 快捷指令 + 禁用输入区）
        self.chat_view = QWidget(self.workspace_stack)
        chat_view_layout = QVBoxLayout(self.chat_view)
        chat_view_layout.setContentsMargins(0, 0, 0, 0)
        chat_view_layout.setSpacing(12)

        chat_top = QHBoxLayout()
        chat_top.setContentsMargins(0, 0, 0, 0)
        chat_top.setSpacing(10)
        chat_title = QLabel("交互式对话", self.chat_view)
        chat_title.setObjectName("SectionTitle")
        self.chat_status_badge = StatusBadge("规划中 · 暂未开放", "neutral", self.chat_view)
        self.chat_status_badge.setToolTip(
            "自由文本对话、快捷指令、多会话与单轮模型/Skill 切换正在规划开发中"
        )
        self.back_to_auto_button = QPushButton("返回自动研判流 →", self.chat_view)
        self.back_to_auto_button.setObjectName("LinkButton")
        self.back_to_auto_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_to_auto_button.clicked.connect(lambda: self._switch_mode("automation"))
        chat_top.addWidget(chat_title, 0, Qt.AlignmentFlag.AlignVCenter)
        chat_top.addWidget(self.chat_status_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        chat_top.addStretch(1)
        chat_top.addWidget(self.back_to_auto_button, 0, Qt.AlignmentFlag.AlignVCenter)
        chat_view_layout.addLayout(chat_top)

        chat_divider = QFrame(self.chat_view)
        chat_divider.setObjectName("HLine")
        chat_divider.setFixedHeight(1)
        chat_view_layout.addWidget(chat_divider)

        self.chat_preview_empty = EmptyStateWidget(
            "交互式自由对话规划中",
            "即将支持围绕当前持仓、行情 K 线与历史盈亏进行多轮问答、快捷指令诊断与自然语言草拟策略。\n"
            "当前可返回「自动化 → 自动研判分析流」查看定时研判或触发「立即分析」。",
            self.chat_view,
            action_text="前往自动研判流",
        )
        self.chat_preview_empty.action_clicked.connect(lambda: self._switch_mode("automation"))
        chat_view_layout.addWidget(self.chat_preview_empty, 1)

        # 快捷指令胶囊行（未实现 → 禁用 + 提示）
        quick_row = QHBoxLayout()
        quick_row.setContentsMargins(0, 0, 0, 0)
        quick_row.setSpacing(8)
        self.quick_prompt_buttons: list[QPushButton] = []
        for prompt in _QUICK_PROMPTS:
            chip = QPushButton(prompt, self.chat_view)
            chip.setObjectName("TagChip")
            chip.setEnabled(False)
            chip.setToolTip("暂未实现：交互式快捷指令将在后续版本开放")
            self.quick_prompt_buttons.append(chip)
            quick_row.addWidget(chip)
        quick_row.addStretch(1)
        chat_view_layout.addLayout(quick_row)

        # 底部极简圆角输入区（未实现 → 禁用 + 明确提示）
        self.composer = QFrame(self.chat_view)
        self.composer.setObjectName("ChatComposer")
        self.composer.setProperty("disabled", "true")
        composer_layout = QVBoxLayout(self.composer)
        composer_layout.setContentsMargins(14, 10, 14, 10)
        composer_layout.setSpacing(8)

        self.input_box = QPlainTextEdit(self.composer)
        self.input_box.setObjectName("ChatInput")
        self.input_box.setFixedHeight(56)
        self.input_box.setEnabled(False)
        self.input_box.setPlaceholderText(
            "交互式自由对话暂未实现（规划中），请返回「自动化」点击「立即分析」或在「Agent 配置」开启自动调度…"
        )
        self.input_box.setToolTip("暂未实现：自由文本对话与流式回复将在后续版本开放")
        composer_layout.addWidget(self.input_box)

        composer_footer = QHBoxLayout()
        composer_footer.setContentsMargins(0, 0, 0, 0)
        composer_footer.setSpacing(8)
        self.model_selector = ComboBox(self.composer)
        self.model_selector.setMinimumWidth(240)
        self.model_selector.setMaximumWidth(320)
        self.model_selector.addItem("默认绑定模型", "")
        self.model_selector.setEnabled(False)
        self.model_selector.setToolTip(
            "暂未实现：单轮对话临时切换模型暂未开放；当前请在「Agent 配置 → 任务模型绑定」中配置"
        )

        self.skill_selector = ComboBox(self.composer)
        self.skill_selector.setFixedWidth(160)
        self.skill_selector.addItem("内置默认策略", "default")
        self.skill_selector.setEnabled(False)
        self.skill_selector.setToolTip("暂未实现：多 Skill 技能模板切换将在后续版本开放")

        composer_footer.addWidget(self.model_selector)
        composer_footer.addWidget(self.skill_selector)
        composer_footer.addStretch(1)

        self.composer_hint = QLabel("规划中 · 敬请期待", self.composer)
        self.composer_hint.setObjectName("FieldHint")
        composer_footer.addWidget(self.composer_hint)

        self.send_button = QPushButton("发送", self.composer)
        self.send_button.setObjectName("Primary")
        self.send_button.setFixedWidth(84)
        self.send_button.setEnabled(False)
        self.send_button.setToolTip("暂未实现：交互式对话发送将在后续版本开放")
        composer_footer.addWidget(self.send_button)
        composer_layout.addLayout(composer_footer)
        chat_view_layout.addWidget(self.composer)

        self.workspace_stack.addWidget(self.automation_view)
        self.workspace_stack.addWidget(self.chat_view)
        self._switch_mode("automation")

        body.addWidget(self.chat_card, 1)
        self.content.addLayout(body, 1)

        self._render_messages(force=True)

    def _refresh_with_loading(self) -> None:
        """手动点击刷新时强制拉取最新一页并恢复顶部视图。"""
        self._force_replace_next = True
        super()._refresh_with_loading()

    def fetch_data(self, client: SupervisorApiClient) -> dict[str, Any]:
        """读取 Agent 配置、运行状态、可用模型与首页分页决策及工具调用。"""
        action_param = (
            "trade_only"
            if self._selected_action == _ACTION_FILTER_TRADE_ONLY
            else (self._selected_action or None)
        )
        raw_decisions = client.agent_decisions(
            limit=_PAGE_SIZE + 1,
            symbol=self._selected_symbol or None,
            action=action_param,
            since_ms=_since_ms_for_range(self._selected_time_range),
        )
        has_more = len(raw_decisions) > _PAGE_SIZE
        page_decisions = raw_decisions[:_PAGE_SIZE]
        exec_ids = list(
            dict.fromkeys(
                str(item.get("execution_id") or "").strip()
                for item in page_decisions
                if str(item.get("execution_id") or "").strip()
            )
        )
        tool_calls = (
            client.agent_tool_calls(limit=500, execution_ids=exec_ids) if exec_ids else []
        )
        return {
            "agent_config": client.agent_config(),
            "agent_status": client.agent_status(),
            "models": client.ai_models(),
            "decisions": page_decisions,
            "tool_calls": tool_calls,
            "has_more": has_more,
            "_from_server": True,
        }

    def apply_data(self, data: Any) -> None:
        """同步 Agent 运行状态、模型信息，并以不打断阅读的方式更新决策流。"""
        if not isinstance(data, dict):
            return
        cfg = data.get("agent_config")
        status = data.get("agent_status")
        self._agent_config = cfg if isinstance(cfg, dict) else {}
        self._agent_status = status if isinstance(status, dict) else {}
        self._models = [item for item in (data.get("models") or []) if isinstance(item, dict)]
        if bool(data.get("_from_server")):
            self._has_server_sync = True

        incoming_decisions = [
            item for item in (data.get("decisions") or []) if isinstance(item, dict)
        ]
        incoming_tools = [
            item for item in (data.get("tool_calls") or []) if isinstance(item, dict)
        ]
        has_more = bool(data.get("has_more", False))

        self._sync_auto_status()
        self._sync_model_display()
        self._sync_status_banner()

        bar = self.message_scroll.verticalScrollBar()
        is_browsing_history = (
            bar is not None and bar.maximum() > 0 and bar.value() < bar.maximum() - 40
        ) or self._loaded_pages > 1
        if is_browsing_history and not self._force_replace_next and self._decisions:
            existing_ids = {
                str(item.get("decision_id") or item.get("created_at_ms") or "")
                for item in self._decisions
            }
            new_count = sum(
                1
                for item in incoming_decisions
                if str(item.get("decision_id") or item.get("created_at_ms") or "")
                not in existing_ids
            )
            if new_count > 0:
                self._pending_refresh_data = {
                    "decisions": incoming_decisions,
                    "tool_calls": incoming_tools,
                    "has_more": has_more,
                }
                self.new_results_button.setText(
                    f"↓ 新增 {new_count} 条执行结果 · 点击查看最新"
                )
                self.new_results_button.show()
            self._sync_filter_options()
            return

        self._force_replace_next = False
        self._pending_refresh_data = None
        self.new_results_button.hide()
        self._loaded_pages = 1
        self._loading_more = False
        self._decisions = incoming_decisions[:_MAX_LOADED_DECISIONS]
        self._tool_calls = incoming_tools
        self._has_more = has_more

        self._sync_stream_item()
        self._sync_filter_options()
        self._render_messages(scroll_to_bottom=True)

    def _toggle_auto_section(self) -> None:
        """折叠或展开左侧「自动化」分组。"""
        expanded = not self.auto_scroll.isVisible()
        self.auto_scroll.setVisible(expanded)
        prefix = "▾" if expanded else "▸"
        self.auto_section_toggle.setText(f"{prefix} 自动化 (1)")

    def _toggle_chat_section(self) -> None:
        """折叠或展开左侧「对话」分组。"""
        expanded = not self.chat_scroll.isVisible()
        self.chat_scroll.setVisible(expanded)
        prefix = "▾" if expanded else "▸"
        self.chat_section_toggle.setText(f"{prefix} 对话")

    def _filter_sidebar(self, query: str) -> None:
        """按关键字过滤左侧自动化任务与对话项。"""
        needle = query.strip().lower()
        if not needle:
            self.stream_item.show()
            self.chat_preview_item.show()
            return
        self.stream_item.setVisible("自动研判分析流自动化".lower().find(needle) >= 0)
        self.chat_preview_item.setVisible("交互式对话持仓诊断复盘问答".lower().find(needle) >= 0)

    def _apply_pending_refresh(self) -> None:
        """应用后台暂存的最新执行结果并滚动到底部最新条。"""
        pending = self._pending_refresh_data
        self._pending_refresh_data = None
        self.new_results_button.hide()
        if pending is None:
            return
        self._loaded_pages = 1
        self._loading_more = False
        self._decisions = list(pending.get("decisions") or [])[:_MAX_LOADED_DECISIONS]
        self._tool_calls = list(pending.get("tool_calls") or [])
        self._has_more = bool(pending.get("has_more", False))
        self._sync_stream_item()
        self._sync_filter_options()
        self._render_messages(force=True, scroll_to_bottom=True)

    def _scroll_to_bottom(self) -> None:
        """平滑定位到最底部最新一条执行结果，同时避免误触发向上翻页。"""
        bar = self.message_scroll.verticalScrollBar()
        if bar is None:
            return
        self._suppress_auto_load_more = True
        try:
            bar.setValue(bar.maximum())
        finally:
            self._suppress_auto_load_more = False

    def _on_scroll_value_changed(self, value: int) -> None:
        """向上滚动接近顶部时自动加载更早历史记录。"""
        if self._suppress_auto_load_more:
            return
        bar = self.message_scroll.verticalScrollBar()
        if bar is None or bar.maximum() <= 0:
            return
        if (
            value <= 60
            and self._has_more
            and not self._loading_more
            and len(self._decisions) < _MAX_LOADED_DECISIONS
        ):
            self._load_more()

    def _load_more(self) -> None:
        """按末尾记录的游标异步加载下一页更早决策及对应工具调用。"""
        if (
            self._loading_more
            or not self._has_more
            or not self._decisions
            or len(self._decisions) >= _MAX_LOADED_DECISIONS
        ):
            return
        last = self._decisions[-1]
        raw_ts = last.get("created_at_ms")
        if raw_ts is None:
            return
        before_ms = int(raw_ts)
        raw_id = last.get("id")
        before_id = int(raw_id) if raw_id is not None else None
        action_param = (
            "trade_only"
            if self._selected_action == _ACTION_FILTER_TRADE_ONLY
            else (self._selected_action or None)
        )
        symbol_param = self._selected_symbol or None
        since_param = _since_ms_for_range(self._selected_time_range)

        self._load_more_seq += 1
        seq = self._load_more_seq
        self._loading_more = True
        if self.load_more_button is not None:
            self.load_more_button.set_loading(True, "加载中...")

        def _fetch_next(client: SupervisorApiClient) -> dict[str, Any]:
            raw = client.agent_decisions(
                limit=_PAGE_SIZE + 1,
                before_ms=before_ms,
                before_id=before_id,
                since_ms=since_param,
                symbol=symbol_param,
                action=action_param,
            )
            has_more = len(raw) > _PAGE_SIZE
            page = raw[:_PAGE_SIZE]
            exec_ids = list(
                dict.fromkeys(
                    str(item.get("execution_id") or "").strip()
                    for item in page
                    if str(item.get("execution_id") or "").strip()
                )
            )
            calls = client.agent_tool_calls(limit=500, execution_ids=exec_ids) if exec_ids else []
            return {"decisions": page, "tool_calls": calls, "has_more": has_more}

        def _done(payload: Any) -> None:
            if seq != self._load_more_seq:
                return
            self._loading_more = False
            if not isinstance(payload, dict):
                return
            page = [item for item in (payload.get("decisions") or []) if isinstance(item, dict)]
            calls = [item for item in (payload.get("tool_calls") or []) if isinstance(item, dict)]

            existing_ids = {
                str(item.get("decision_id") or item.get("created_at_ms") or "")
                for item in self._decisions
            }
            for item in page:
                key = str(item.get("decision_id") or item.get("created_at_ms") or "")
                if key not in existing_ids and len(self._decisions) < _MAX_LOADED_DECISIONS:
                    existing_ids.add(key)
                    self._decisions.append(item)

            existing_calls = {
                str(item.get("call_id") or f"{item.get('execution_id')}:{item.get('tool_name')}")
                for item in self._tool_calls
            }
            for call in calls:
                key = str(
                    call.get("call_id") or f"{call.get('execution_id')}:{call.get('tool_name')}"
                )
                if key not in existing_calls:
                    existing_calls.add(key)
                    self._tool_calls.append(call)

            self._loaded_pages += 1
            self._has_more = bool(payload.get("has_more", False))

            bar = self.message_scroll.verticalScrollBar()
            old_max = bar.maximum() if bar is not None else 0
            old_val = bar.value() if bar is not None else 0
            self._sync_stream_item()
            self._sync_filter_options()
            self._render_messages(force=True, scroll_to_bottom=False)
            if bar is not None:

                def _anchor_scroll(prev_val: int = old_val, prev_max: int = old_max) -> None:
                    self._suppress_auto_load_more = True
                    try:
                        delta = max(0, bar.maximum() - prev_max)
                        bar.setValue(prev_val + delta)
                    finally:
                        self._suppress_auto_load_more = False

                QTimer.singleShot(0, _anchor_scroll)

        def _fail(message: str) -> None:
            if seq != self._load_more_seq:
                return
            self._loading_more = False
            if self.load_more_button is not None:
                self.load_more_button.set_loading(False)
            show_toast(self, message or "加载历史记录失败", self.context.theme.tokens, level="error")

        self.context.fetch_async(_fetch_next, _done, _fail)

    def _switch_mode(self, mode: str) -> None:
        """切换右侧主工作区（自动化研判流 / 交互式对话预览）。"""
        self._active_mode = "chat" if mode == "chat" else "automation"
        is_chat = self._active_mode == "chat"
        self.workspace_stack.setCurrentWidget(self.chat_view if is_chat else self.automation_view)
        self.stream_item.set_selected(not is_chat)
        self.chat_preview_item.set_selected(is_chat)

    def _sync_filter_options(self) -> None:
        """根据配置币种与历史决策更新币种筛选下拉框选项。"""
        ordered: list[str] = []
        seen: set[str] = set()
        for raw in list(self._agent_config.get("symbols") or []) + [
            item.get("symbol") for item in self._decisions
        ]:
            sym = str(raw or "").strip().upper()
            if sym and sym not in seen:
                seen.add(sym)
                ordered.append(sym)

        current = self._selected_symbol
        self.symbol_filter.blockSignals(True)
        self.symbol_filter.clear()
        self.symbol_filter.addItem("全部币种", "")
        for sym in ordered:
            self.symbol_filter.addItem(sym, sym)
        idx = self.symbol_filter.findData(current) if current else 0
        if idx < 0:
            self._selected_symbol = ""
            idx = 0
        self.symbol_filter.setCurrentIndex(idx)
        self.symbol_filter.blockSignals(False)
        has_filters = bool(
            self._selected_symbol or self._selected_action or self._selected_time_range
        )
        self.filter_reset_button.setVisible(has_filters)

    def _on_filter_changed(self) -> None:
        """响应币种、动作或时间范围筛选变化并刷新消息流。"""
        self._selected_symbol = str(self.symbol_filter.currentData() or "")
        self._selected_action = str(self.action_filter.currentData() or "")
        self._selected_time_range = str(self.time_filter.currentData() or "")
        self._loaded_pages = 1
        self._loading_more = False
        self._load_more_seq += 1
        self._pending_refresh_data = None
        self.new_results_button.hide()
        has_filters = bool(
            self._selected_symbol or self._selected_action or self._selected_time_range
        )
        self.filter_reset_button.setVisible(has_filters)
        self._render_messages(force=True, scroll_to_bottom=True)
        if self._has_server_sync:
            self._force_replace_next = True
            self.refresh(force=True)

    def _reset_filters(self) -> None:
        """重置币种、动作与时间范围筛选条件。"""
        self.symbol_filter.blockSignals(True)
        self.action_filter.blockSignals(True)
        self.time_filter.blockSignals(True)
        self.symbol_filter.setCurrentIndex(0)
        self.action_filter.setCurrentIndex(0)
        self.time_filter.setCurrentIndex(0)
        self.symbol_filter.blockSignals(False)
        self.action_filter.blockSignals(False)
        self.time_filter.blockSignals(False)
        self._selected_symbol = ""
        self._selected_action = ""
        self._selected_time_range = ""
        self._loaded_pages = 1
        self._loading_more = False
        self._load_more_seq += 1
        self._pending_refresh_data = None
        self.new_results_button.hide()
        self.filter_reset_button.hide()
        self._render_messages(force=True, scroll_to_bottom=True)
        if self._has_server_sync:
            self._force_replace_next = True
            self.refresh(force=True)

    def _filtered_decisions(self) -> list[dict[str, Any]]:
        """按当前筛选条件过滤决策列表（保持最新在前的倒序）。"""
        since_ms = _since_ms_for_range(self._selected_time_range)
        result: list[dict[str, Any]] = []
        for item in self._decisions:
            symbol = str(item.get("symbol") or "").strip().upper()
            action = str(item.get("action") or "").strip().lower()
            if self._selected_symbol and symbol != self._selected_symbol:
                continue
            if self._selected_action == _ACTION_FILTER_TRADE_ONLY:
                if not action or action == "hold":
                    continue
            elif self._selected_action and action != self._selected_action:
                continue
            if since_ms is not None:
                try:
                    if int(item.get("created_at_ms") or 0) < since_ms:
                        continue
                except (TypeError, ValueError):
                    continue
            result.append(item)
        return result

    def _sync_auto_status(self) -> None:
        """同步顶部只读自动调度状态按钮的文本与单一圆点图标。"""
        tokens = self.context.theme.tokens
        config_error = str(self._agent_status.get("configuration_error") or "").strip()
        enabled = bool(self._agent_config.get("enabled"))
        if config_error:
            self.auto_status_button.setText("自动调度：待配置")
            self.auto_status_button.setIcon(_make_dot_icon(tokens.warning, size=8))
        elif enabled:
            self.auto_status_button.setText("自动调度：运行中")
            self.auto_status_button.setIcon(_make_dot_icon(tokens.down, size=8))
        else:
            self.auto_status_button.setText("自动调度：已关闭")
            self.auto_status_button.setIcon(_make_dot_icon(tokens.muted, size=8))

    def _sync_model_display(self) -> None:
        """同步当前生效默认模型展示（仅回显，选择器保持禁用）。"""
        active_model = str(self._agent_status.get("model") or "").strip()
        if not active_model:
            default_item = next((m for m in self._models if m.get("is_default")), None)
            if default_item is None and self._models:
                default_item = self._models[0]
            if default_item is not None:
                active_model = str(
                    default_item.get("label") or default_item.get("model_name") or ""
                ).strip()

        self.model_summary_label.setText(active_model or "未配置模型")
        self.model_summary_label.setToolTip(
            f"当前默认模型：{active_model}" if active_model else "未配置默认模型"
        )
        self.model_selector.blockSignals(True)
        self.model_selector.clear()
        display_text = f"默认：{active_model}" if active_model else "默认绑定模型"
        self.model_selector.addItem(display_text, "")
        self.model_selector.setToolTip(
            f"当前默认模型：{active_model}\n"
            "暂未实现：单轮对话临时切换模型暂未开放；当前请在「Agent 配置 → 任务模型绑定」中配置"
            if active_model
            else "暂未实现：单轮对话临时切换模型暂未开放；当前请在「Agent 配置 → 任务模型绑定」中配置"
        )
        self.model_selector.blockSignals(False)

    def _sync_status_banner(self) -> None:
        """按 Agent 配置与运行错误切换顶部提示横幅。"""
        config_error = str(self._agent_status.get("configuration_error") or "").strip()
        enabled = bool(self._agent_config.get("enabled"))
        if config_error:
            self._set_banner(config_error, "warning", "去配置模型 →", "llm")
            return
        if not enabled:
            self._set_banner(
                "后台自动调度当前已关闭；您仍可随时点击「立即分析」手动研判，或前往配置页开启定时调度。",
                "info",
                "前往 Agent 配置 →",
                "agent_config",
            )
            return
        self.status_banner.hide()

    def _set_banner(self, text: str, tone: str, action_text: str, route: str) -> None:
        """更新提示横幅文案、色调与跳转目标。"""
        self._banner_route = route
        self.status_banner.set_text(text)
        if self.status_banner.property("tone") != tone:
            self.status_banner.setProperty("tone", tone)
            style = self.status_banner.style()
            if style is not None:
                style.unpolish(self.status_banner)
                style.polish(self.status_banner)
        self.banner_action_btn.setText(action_text)
        self.status_banner.show()

    def _sync_stream_item(self) -> None:
        """更新左侧内置研判流卡片的状态徽章与决策计数。"""
        config_error = str(self._agent_status.get("configuration_error") or "").strip()
        enabled = bool(self._agent_config.get("enabled"))
        if config_error:
            self.stream_item.set_status("待配置", "warning")
        elif enabled:
            self.stream_item.set_status("运行中", "success")
        else:
            self.stream_item.set_status("已暂停", "neutral")

        count = len(self._decisions)
        if count == 0:
            self.stream_item.set_chips([("等待首次研判", "neutral")])
            return
        latest_ts = _short_time_text(self._decisions[0].get("created_at_ms"))
        chips = [(f"共 {count} 条", "neutral")]
        if latest_ts:
            chips.append((latest_ts, "neutral"))
        self.stream_item.set_chips(chips)

    def _grouped_tool_calls(self) -> dict[str, list[dict[str, Any]]]:
        """按 execution_id 聚合真实工具调用记录，并保持正序展示。"""
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in reversed(self._tool_calls):
            exec_id = str(item.get("execution_id") or "")
            if exec_id:
                grouped.setdefault(exec_id, []).append(item)
        return grouped

    def _render_messages(self, *, force: bool = False, scroll_to_bottom: bool = False) -> None:
        """按从旧到新顺序分页渲染决策流（最新在最底部）；签名未变时跳过重建。"""
        filtered = self._filtered_decisions()
        total_count = len(self._decisions)
        visible_decisions = list(reversed(filtered[:_MAX_LOADED_DECISIONS]))
        visible_count = len(visible_decisions)
        has_filters = bool(
            self._selected_symbol or self._selected_action or self._selected_time_range
        )
        if has_filters and not self._has_server_sync:
            self.filter_count_label.setText(f"已筛选 {visible_count} / {total_count} 条")
        elif has_filters:
            suffix = " · 还有更多" if self._has_more else ""
            self.filter_count_label.setText(f"已匹配 {visible_count} 条{suffix}")
        elif self._has_more:
            self.filter_count_label.setText(f"已加载 {visible_count} 条 · 还有更多")
        else:
            self.filter_count_label.setText(f"共 {visible_count} 条")

        grouped_tools = self._grouped_tool_calls()
        signature_parts = [
            self._selected_symbol,
            self._selected_action,
            self._selected_time_range,
            self._has_more,
            self._loaded_pages,
            total_count,
            [
                (
                    str(item.get("decision_id") or item.get("created_at_ms") or ""),
                    str(item.get("strategy_id") or ""),
                    len(grouped_tools.get(str(item.get("execution_id") or ""), [])),
                )
                for item in visible_decisions
            ],
        ]
        signature = repr(signature_parts)
        if not force and signature == self._render_signature:
            if scroll_to_bottom and visible_decisions:
                QTimer.singleShot(0, self._scroll_to_bottom)
            return
        self._render_signature = signature
        self.load_more_button = None

        while self.message_layout.count():
            child = self.message_layout.takeAt(0)
            if child is None:
                continue
            widget = child.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

        if not visible_decisions:
            if total_count > 0 or has_filters:
                empty = EmptyStateWidget(
                    "当前筛选条件下暂无记录",
                    "可调整币种、动作或时间范围，或重置筛选查看全部研判记录。",
                    self.message_container,
                    action_text="重置筛选",
                )
                empty.action_clicked.connect(self._reset_filters)
            else:
                empty = EmptyStateWidget(
                    "暂无 AI 研判记录",
                    "在「Agent 配置」中开启自动调度，或直接点击「立即分析」后，Agent 的研判结论、真实工具调用与策略建议会按时间流呈现（最新在底部）。",
                    self.message_container,
                    action_text="立即分析",
                )
                empty.action_clicked.connect(self._trigger_analysis)
            self.message_layout.insertWidget(0, empty, 1)
            return

        # 历史翻页入口放在最顶部，方便向上回溯更早的执行记录。
        tokens = self.context.theme.tokens
        if self._has_more and len(self._decisions) < _MAX_LOADED_DECISIONS:
            header_widget = QWidget(self.message_container)
            header_row = QHBoxLayout(header_widget)
            header_row.setContentsMargins(0, 2, 0, 6)
            header_row.addStretch(1)
            btn = LoadingButton("加载更早历史记录", header_widget, color=tokens.muted)
            btn.setObjectName("Ghost")
            btn.setProperty("compact", "true")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(self._load_more)
            self.load_more_button = btn
            header_row.addWidget(btn)
            header_row.addStretch(1)
            self.message_layout.addWidget(header_widget)
        elif self._has_more and len(self._decisions) >= _MAX_LOADED_DECISIONS:
            cap_widget = QWidget(self.message_container)
            cap_row = QHBoxLayout(cap_widget)
            cap_row.setContentsMargins(0, 2, 0, 6)
            cap_row.setSpacing(8)
            cap_row.addStretch(1)
            cap_lbl = QLabel(
                "已达到单页展示上限（100 条），可缩小币种/时间筛选范围，或前往「模型日志与审计」查看调用明细",
                cap_widget,
            )
            cap_lbl.setObjectName("FieldHint")
            logs_link = QPushButton("前往模型日志 →", cap_widget)
            logs_link.setObjectName("LinkButton")
            logs_link.setCursor(Qt.CursorShape.PointingHandCursor)
            logs_link.clicked.connect(lambda: self.navigation_requested.emit("ai_logs"))
            cap_row.addWidget(cap_lbl)
            cap_row.addWidget(logs_link)
            cap_row.addStretch(1)
            self.message_layout.addWidget(cap_widget)
        elif self._loaded_pages > 1:
            end_lbl = QLabel("已加载全部更早匹配记录", self.message_container)
            end_lbl.setObjectName("FieldHint")
            end_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.message_layout.addWidget(end_lbl)

        last_date = ""
        for item in visible_decisions:
            heading = _date_heading(item.get("created_at_ms"))
            if heading and heading != last_date:
                last_date = heading
                self.message_layout.addWidget(self._build_date_divider(heading))
            exec_id = str(item.get("execution_id") or "")
            calls = grouped_tools.get(exec_id, []) if exec_id else []
            card = self._build_decision_widget(item, calls)
            self.message_layout.addWidget(card)

        self.message_layout.addStretch(1)
        if scroll_to_bottom:
            QTimer.singleShot(0, self._scroll_to_bottom)

    def _build_date_divider(self, text: str) -> QWidget:
        """构造决策流内的轻量跨天日期分隔条。"""
        row = QWidget(self.message_container)
        row.setObjectName("DateDivider")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 4, 0, 2)
        layout.setSpacing(10)
        left = QFrame(row)
        left.setObjectName("HLine")
        left.setFixedHeight(1)
        label = QLabel(text, row)
        label.setObjectName("FieldHint")
        right = QFrame(row)
        right.setObjectName("HLine")
        right.setFixedHeight(1)
        layout.addWidget(left, 1, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(label, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(right, 1, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _build_decision_widget(
        self,
        item: dict[str, Any],
        tool_calls: list[dict[str, Any]],
    ) -> QWidget:
        """构造单条真实 Agent 研判消息卡片（强化动作/币种层级与底部审计入口）。"""
        tokens = self.context.theme.tokens
        bubble = QFrame(self.message_container)
        bubble.setObjectName("ChatBubbleAi")
        box = QVBoxLayout(bubble)
        box.setContentsMargins(16, 12, 16, 10)
        box.setSpacing(10)

        # 头部元信息：Avatar + 动作语义徽章 + 目标交易对 + 次级模型标签 + 时间
        meta = QHBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(8)

        avatar = QFrame(bubble)
        avatar.setObjectName("ChatAvatar")
        avatar.setFixedSize(24, 24)
        avatar_layout = QVBoxLayout(avatar)
        avatar_layout.setContentsMargins(0, 0, 0, 0)
        avatar_icon = QLabel(avatar)
        avatar_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar_icon.setPixmap(make_icon("bot", tokens.accent, size=14).pixmap(14, 14))
        avatar_layout.addWidget(avatar_icon)
        meta.addWidget(avatar)

        action_code = str(item.get("action") or "").strip().lower()
        raw_dir = str(item.get("direction") or item.get("side") or "").strip().lower()
        action_text, action_tone = _action_badge_spec(action_code, raw_dir)
        meta.addWidget(StatusBadge(action_text, action_tone, bubble))

        for sym in _extract_symbols(item):
            sym_lbl = QLabel(sym, bubble)
            sym_lbl.setObjectName("SymbolPill")
            meta.addWidget(sym_lbl)

        model_name = str(item.get("model") or "").strip()
        if model_name:
            model_pill = QLabel(model_name, bubble)
            model_pill.setObjectName("MetaPillMono")
            model_pill.setToolTip(f"模型：{model_name}")
            meta.addWidget(model_pill)

        meta.addStretch(1)
        ts_lbl = QLabel(time_text(item.get("created_at_ms")), bubble)
        ts_lbl.setObjectName("Muted")
        meta.addWidget(ts_lbl)
        box.addLayout(meta)

        # 真实工具调用胶囊（右对齐展开/收起 + 悬停高亮）
        if tool_calls:
            tool_names = list(
                dict.fromkeys(str(call.get("tool_name") or "unknown") for call in tool_calls)
            )
            summary_names = " · ".join(tool_names[:4])
            if len(tool_names) > 4:
                summary_names = f"{summary_names} 等 {len(tool_names)} 项"
            base_pill_text = f"✓ 已调用 {len(tool_calls)} 次工具：{summary_names}"

            pill = _ToolToggleButton(base_pill_text, bubble)
            box.addWidget(pill)

            detail_box = self._build_tool_detail_box(bubble, tool_calls)
            detail_box.hide()
            box.addWidget(detail_box)

            def _toggle_detail(
                checked: bool,
                btn: _ToolToggleButton = pill,
                panel: QFrame = detail_box,
            ) -> None:
                panel.setVisible(checked)
                btn.set_expanded(checked)

            pill.toggled.connect(_toggle_detail)

        # 研判正文（首句结论加粗 + 舒适行高）
        reason = str(item.get("reason") or "已完成一轮行情研判。").strip()
        text_label = QLabel(bubble)
        text_label.setObjectName("DecisionBody")
        text_label.setTextFormat(Qt.TextFormat.RichText)
        text_label.setText(_format_decision_body_html(reason))
        text_label.setWordWrap(True)
        text_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(text_label)

        # 可执行策略建议卡片（仅含交易/策略动作且指向具体交易对时展示）
        symbol = str(item.get("symbol") or "").strip()
        if symbol and action_code not in {"", "hold"}:
            box.addWidget(self._build_suggestion_card(bubble, item, symbol))

        # 底部轻量元信息栏：置信度 / 耗时 / Token 消耗 + 完整调用日志入口
        box.addWidget(self._build_decision_footer(bubble, item))
        return bubble

    def _build_decision_footer(self, parent: QWidget, item: dict[str, Any]) -> QFrame:
        """构造卡片底部轻量元信息栏与完整调用日志跳转入口。"""
        footer = QFrame(parent)
        footer.setObjectName("DecisionFooter")
        row = QHBoxLayout(footer)
        row.setContentsMargins(0, 8, 0, 0)
        row.setSpacing(10)

        parts: list[str] = []
        conf_text = _format_confidence(item.get("confidence"))
        if conf_text:
            parts.append(conf_text)

        decision_payload = item.get("decision")
        extra = decision_payload if isinstance(decision_payload, dict) else {}
        latency_ms = item.get("latency_ms") or extra.get("latency_ms")
        if latency_ms not in (None, "", 0):
            parts.append(f"耗时 {int(latency_ms):,} ms")

        total_tokens = item.get("total_tokens") or extra.get("total_tokens")
        if total_tokens in (None, "", 0):
            prompt_tok = int(item.get("prompt_tokens") or extra.get("prompt_tokens") or 0)
            comp_tok = int(item.get("completion_tokens") or extra.get("completion_tokens") or 0)
            if prompt_tok + comp_tok > 0:
                total_tokens = prompt_tok + comp_tok
        if total_tokens not in (None, "", 0):
            parts.append(f"{int(total_tokens):,} Tokens")

        strategy_id = str(item.get("strategy_id") or "").strip()
        if strategy_id:
            parts.append(f"策略 {strategy_id}")

        meta_lbl = QLabel(" · ".join(parts) if parts else "自动研判", footer)
        meta_lbl.setObjectName("FieldHint")
        row.addWidget(meta_lbl, 1)

        logs_btn = QPushButton("查看完整调用日志 →", footer)
        logs_btn.setObjectName("LinkButton")
        logs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        logs_btn.clicked.connect(lambda: self.navigation_requested.emit("ai_logs"))
        row.addWidget(logs_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        return footer

    def _build_tool_detail_box(
        self,
        parent: QWidget,
        tool_calls: list[dict[str, Any]],
    ) -> QFrame:
        """构建可折叠的真实工具调用明细面板（含步骤序号、状态、入参摘要与时间戳）。"""
        detail = QFrame(parent)
        detail.setObjectName("ChatToolDetail")
        layout = QVBoxLayout(detail)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        for idx, call in enumerate(tool_calls, start=1):
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)

            status = str(call.get("status") or "ok").lower()
            icon_char = "✓" if status == "ok" else ("⏱" if status == "timeout" else "✕")
            tone = "success" if status == "ok" else ("warning" if status == "timeout" else "danger")

            step_lbl = QLabel(f"{idx}.", detail)
            step_lbl.setObjectName("FieldHint")
            row.addWidget(step_lbl)

            row.addWidget(
                StatusBadge(f"{icon_char} {code_label(TOOL_STATUS, status)}", tone, detail)
            )

            name_lbl = QLabel(str(call.get("tool_name") or "--"), detail)
            name_lbl.setObjectName("MetaPillMono")
            row.addWidget(name_lbl)

            err_text = str(call.get("error") or "").strip()
            arg_summary = f"错误：{err_text}" if err_text else _compact_json(call.get("arguments"))
            summary_lbl = QLabel(arg_summary, detail)
            summary_lbl.setObjectName("Muted")
            summary_lbl.setWordWrap(True)
            row.addWidget(summary_lbl, 1)

            latency = call.get("latency_ms")
            ts_hint = (
                f"{int(latency):,} ms"
                if latency not in (None, "", 0)
                else time_text(call.get("created_at_ms"))
            )
            if ts_hint and ts_hint != "--":
                time_lbl = QLabel(ts_hint, detail)
                time_lbl.setObjectName("FieldHint")
                row.addWidget(time_lbl)

            layout.addLayout(row)

        return detail

    def _submit_auto_command(self, preset: str | None = None) -> None:
        """处理底部快捷提示词或指令输入：提示自由对话开发中并按需触发单次研判。"""
        text = (preset if preset is not None else self.auto_input_box.text()).strip()
        if not text:
            self.auto_input_box.setFocus()
            show_toast(
                self,
                "自由对话开发中，当前支持点击上方快捷研判或输入指令后触发单次研判",
                self.context.theme.tokens,
                level="info",
            )
            return

        config_error = str(self._agent_status.get("configuration_error") or "").strip()
        if config_error:
            show_toast(self, config_error, self.context.theme.tokens, level="warning")
            return

        self.auto_input_box.clear()
        show_toast(
            self,
            f"自由对话开发中，已按「{text}」触发一次实时研判",
            self.context.theme.tokens,
            level="info",
        )
        self._trigger_analysis()

    def _build_suggestion_card(
        self,
        parent: QWidget,
        item: dict[str, Any],
        symbol: str,
    ) -> QFrame:
        """构建内嵌关联策略卡片，支持一键跳转策略管理查看详情。"""
        card = QFrame(parent)
        card.setObjectName("ChatSuggestCard")
        s_row = QHBoxLayout(card)
        s_row.setContentsMargins(12, 8, 12, 8)
        s_row.setSpacing(8)

        strategy_id = str(item.get("strategy_id") or "").strip()
        heading = f"关联策略 · {symbol}" if strategy_id else f"策略建议 · {symbol}"
        title = QLabel(heading, card)
        title.setObjectName("SectionTitle")
        s_row.addWidget(title)

        action_code = str(item.get("action") or "").strip()
        if action_code:
            s_row.addWidget(StatusBadge(code_label(AGENT_ACTION, action_code), "info", card))

        raw_dir = str(item.get("direction") or item.get("side") or "").strip().lower()
        if raw_dir in {"buy", "long"}:
            s_row.addWidget(StatusBadge("做多", "danger", card))
        elif raw_dir in {"sell", "short"}:
            s_row.addWidget(StatusBadge("做空", "success", card))
        elif raw_dir:
            s_row.addWidget(StatusBadge(code_label(DIRECTION, raw_dir), "info", card))

        conf_text = _format_confidence(item.get("confidence"))
        if conf_text:
            conf_lbl = QLabel(conf_text, card)
            conf_lbl.setObjectName("Muted")
            s_row.addWidget(conf_lbl)

        if strategy_id:
            strat_lbl = QLabel(f"策略 {strategy_id}", card)
            strat_lbl.setObjectName("Muted")
            s_row.addWidget(strat_lbl)

        s_row.addStretch(1)
        go_btn = QPushButton("查看策略 →", card)
        go_btn.setObjectName("Primary")
        go_btn.setProperty("compact", "true")
        go_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        go_btn.clicked.connect(lambda: self.navigation_requested.emit("strategy"))
        s_row.addWidget(go_btn)
        return card

    def _trigger_analysis(self) -> None:
        """触发一次后台 Agent 立即分析。"""
        config_error = str(self._agent_status.get("configuration_error") or "").strip()
        if config_error:
            show_toast(self, config_error, self.context.theme.tokens, level="warning")
            return

        self.run_button.set_loading(True, "分析中...")

        def _run(client: SupervisorApiClient) -> Any:
            return client.run_agent()

        def _done(_result: Any) -> None:
            self.run_button.set_loading(False)
            show_toast(self, "已完成一轮 Agent 分析", self.context.theme.tokens, level="success")
            self._force_replace_next = True
            self.refresh(force=True)

        def _fail(message: str) -> None:
            self.run_button.set_loading(False)
            show_toast(self, message or "触发分析失败", self.context.theme.tokens, level="error")

        self.context.fetch_async(_run, _done, _fail)


__all__ = ["AiAgentPage"]
