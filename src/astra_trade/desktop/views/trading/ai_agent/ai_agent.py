"""AI Agent 研判工作台页面：自动研判流、真实工具调用详情与策略建议展示。"""

from __future__ import annotations

import contextlib
import json
from datetime import datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.common.config.settings import get_settings
from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.api.chat_api import ChatApiClient
from astra_trade.desktop.api.chat_ws import ChatWebSocketThread
from astra_trade.desktop.components.chat import ChatView
from astra_trade.desktop.components.common.alert_banner import AlertBanner
from astra_trade.desktop.components.common.combo import ComboBox
from astra_trade.desktop.components.common.empty_state import EmptyStateWidget
from astra_trade.desktop.components.common.loading import LoadingButton
from astra_trade.desktop.components.common.master_list import MasterListItem
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.utils.formatting import time_text
from astra_trade.desktop.utils.labels import (
    AGENT_ACTION,
    DIRECTION,
    TOOL_STATUS,
    code_label,
)
from astra_trade.desktop.views.base import BasePage
from astra_trade.desktop.views.trading.ai_agent.scheduled_tasks import (
    TEMPLATE_LABELS,
    ScheduledTaskDialog,
    ScheduledTaskView,
)

_PAGE_SIZE = 20
_MAX_LOADED_DECISIONS = 100
_MAX_FAILED_ENTRIES = 30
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
    """将毫秒时间戳格式化为紧凑本地时间，避免左侧栏标签溢出。

    精确到秒：研判周期本身以秒计，省略秒会让相邻两轮的间隔看起来比实际更大。
    """
    if ts_ms is None or ts_ms == "":
        return ""
    try:
        dt = datetime.fromtimestamp(float(ts_ms) / 1000.0)
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    if dt.date() == datetime.now().date():
        return dt.strftime("%H:%M:%S")
    return dt.strftime("%m-%d %H:%M:%S")


def _countdown_text(target_ms: Any) -> str:
    """把「下次研判」时间点格式化为相对倒计时文本。"""
    if target_ms is None or target_ms == "":
        return ""
    try:
        target = float(target_ms) / 1000.0
    except (TypeError, ValueError):
        return ""
    remain = round(target - datetime.now().timestamp())
    if remain <= 0:
        return "即将研判"
    if remain < 60:
        return f"下次 {remain}s"
    minutes, seconds = divmod(remain, 60)
    if minutes < 60:
        return f"下次 {minutes}m{seconds}s"
    hours, minutes = divmod(minutes, 60)
    return f"下次 {hours}h{minutes}m"


def _entry_ts(item: dict[str, Any]) -> float:
    """取条目排序用时间戳，异常值统一按 0 处理。"""
    try:
        return float(item.get("created_at_ms") or 0)
    except (TypeError, ValueError):
        return 0.0


def _failed_execution_entries(
    executions: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """把「没有产出决策」的失败轮次转换成可在决策流里渲染的轻量条目。

    Args:
        executions: 运行记录（最新在前），字段来自 /api/agent/executions。
        decisions: 已加载的决策记录，用于排除本身已有卡片的轮次。

    Returns:
        倒序（最新在前）的伪决策条目，``kind`` 为 ``"failed_cycle"``。
    """
    covered = {
        str(item.get("execution_id") or "").strip()
        for item in decisions
        if str(item.get("execution_id") or "").strip()
    }
    entries: list[dict[str, Any]] = []
    for row in executions:
        status = str(row.get("status") or "").strip().lower()
        if status not in {"failed", "rejected"}:
            continue
        exec_id = str(row.get("execution_id") or "").strip()
        if exec_id and exec_id in covered:
            continue
        created_at = row.get("finished_at_ms") or row.get("started_at_ms")
        if created_at in (None, ""):
            continue
        entries.append(
            {
                "kind": "failed_cycle",
                "decision_id": f"failed:{exec_id or created_at}",
                "execution_id": exec_id,
                "created_at_ms": created_at,
                "action": "",
                "symbol": "",
                "reason": str(row.get("error") or "").strip(),
                "model": str(row.get("model") or "").strip(),
                "latency_ms": row.get("latency_ms"),
                "prompt_tokens": row.get("prompt_tokens"),
                "completion_tokens": row.get("completion_tokens"),
                "status": status,
            }
        )
        if len(entries) >= _MAX_FAILED_ENTRIES:
            break
    return entries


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


def _format_session_time(ts_ms: Any) -> str:
    """将对话更新时间格式化为紧凑时间标签。"""
    if ts_ms in (None, "", 0):
        return ""
    try:
        dt = datetime.fromtimestamp(float(ts_ms) / 1000.0)
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    if dt.date() == datetime.now().date():
        return dt.strftime("%H:%M")
    return dt.strftime("%m-%d %H:%M")


class _ChatSessionItem(QFrame):
    """左侧精简对话列表项：标题 + 右侧模式标签 + 下方小号时间戳，选中带左侧蓝条。"""

    def __init__(self, key: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._key = key
        self._callback: Any = None
        self.setObjectName("ChatSessionRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 7, 10, 7)
        layout.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        self.title_label = QLabel("", self)
        self.title_label.setObjectName("ChatSessionTitle")
        self.title_label.setMinimumWidth(0)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.mode_badge = QLabel("询问", self)
        self.mode_badge.setObjectName("ChatSessionModePill")
        self.mode_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        top.addWidget(self.title_label, 1)
        top.addWidget(self.mode_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(top)

        self.time_label = QLabel("", self)
        self.time_label.setObjectName("ChatSessionTime")
        self.time_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.time_label)

    def bind(self, title: str, mode_text: str, mode_tone: str, ts_text: str, on_click: Any) -> None:
        """填充对话标题、权限模式标签、时间戳与点击回调。"""
        self._raw_title = title
        self.title_label.setToolTip(title)
        self._elide_title()
        self.mode_badge.setText(mode_text)
        self.mode_badge.setProperty("tone", mode_tone)
        style = self.mode_badge.style()
        if style is not None:
            style.unpolish(self.mode_badge)
            style.polish(self.mode_badge)
        self.time_label.setText(ts_text)
        self.time_label.setVisible(bool(ts_text))
        self._callback = on_click

    def _elide_title(self) -> None:
        raw = getattr(self, "_raw_title", "")
        avail = max(40, self.title_label.width())
        if self.title_label.width() <= 0:
            self.title_label.setText(raw)
            return
        fm = self.title_label.fontMetrics()
        self.title_label.setText(fm.elidedText(raw, Qt.TextElideMode.ElideRight, avail))

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._elide_title()

    def set_selected(self, selected: bool) -> None:
        """切换选中态（浅蓝底 + 左侧 3px 蓝色高亮条）。"""
        self.setProperty("selected", "true" if selected else "false")
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton and callable(self._callback):
            self._callback(self._key)
        super().mousePressEvent(event)


class AiAgentPage(BasePage):
    """AI Agent 自动研判工作台。

    左侧展示「自动研判分析流」入口；右侧支持按币种、动作与时间范围筛选，
    展示真实决策流、工具调用详情与策略建议卡片。
    """

    requires_account = False

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建 AI Agent 工作台页面。"""
        super().__init__(
            "AI Agent",
            "定时任务、报告提案审批与 AI 对话工作台。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._agent_config: dict[str, Any] = {}
        self._agent_status: dict[str, Any] = {}
        self._models: list[dict[str, Any]] = []
        self._decisions: list[dict[str, Any]] = []
        self._executions: list[dict[str, Any]] = []
        self._tool_calls: list[dict[str, Any]] = []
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
        self._chat_sessions: list[dict[str, Any]] = []
        self._chat_items: dict[str, _ChatSessionItem] = {}
        self._active_chat_session_id: str = ""
        self._active_chat_run_id: str = ""
        self._chat_select_seq: int = 0
        self._pending_chat_attachments: list[dict[str, str]] = []
        self._auto_section_expanded: bool = False
        self._chat_section_expanded: bool = False
        self._report_tasks: list[dict[str, Any]] = []
        self._task_items: dict[str, MasterListItem] = {}
        self._active_task_id: str = ""
        self._running_report_tasks: set[str] = set()
        self._task_runs_cache: dict[str, list[dict[str, Any]]] = {}
        self._chat_client: ChatApiClient | None = None
        self._chat_ws: ChatWebSocketThread | None = None
        if context.token:
            backend_url = get_settings().backend_url
            self._chat_client = ChatApiClient(backend_url, context.token)
            self._chat_ws = ChatWebSocketThread(backend_url, context.token)
            self._chat_ws.event_received.connect(self._on_chat_ws_event)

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

        # 主工作区：可拖拽 QSplitter 左右分栏（左 220~250px，右全宽自适应）
        self.workspace_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.workspace_splitter.setObjectName("AgentSplitter")
        self.workspace_splitter.setHandleWidth(6)
        self.workspace_splitter.setChildrenCollapsible(False)

        # 左侧：极简会话与工作流列表（220~280px，默认 236px）
        self.history_panel = Panel("", "", self, spacing=8, header_gap=0)
        self.history_panel.setMinimumWidth(220)
        self.history_panel.setMaximumWidth(280)
        self.history_panel.layout().setContentsMargins(12, 12, 12, 12)  # type: ignore[union-attr]

        self.sidebar_search = QLineEdit(self.history_panel)
        self.sidebar_search.setObjectName("SidebarSearch")
        self.sidebar_search.setPlaceholderText("搜索...")
        self.sidebar_search.setClearButtonEnabled(True)
        self.sidebar_search.setFixedHeight(28)
        self.sidebar_search.textChanged.connect(self._filter_sidebar)
        self.history_panel.add_widget(self.sidebar_search)

        # 定时任务分区（替代旧「自动研判分析流」，每个 report_task 独立一项）
        task_header = QHBoxLayout()
        task_header.setContentsMargins(0, 0, 0, 0)
        task_header.setSpacing(4)
        self.auto_section_toggle = QPushButton("▸ 定时任务 (0)", self.history_panel)
        self.auto_section_toggle.setObjectName("SidebarSectionToggle")
        self.auto_section_toggle.setFixedHeight(24)
        self.auto_section_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_section_toggle.clicked.connect(self._toggle_auto_section)
        self.new_task_button = QPushButton("+ 新建任务", self.history_panel)
        self.new_task_button.setObjectName("SidebarNewChatBtn")
        self.new_task_button.setFixedHeight(24)
        self.new_task_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_task_button.clicked.connect(self._create_report_task)
        task_header.addWidget(self.auto_section_toggle, 1)
        task_header.addWidget(self.new_task_button, 0)
        self.history_panel.add_layout(task_header)

        self.auto_scroll = QScrollArea(self.history_panel)
        self.auto_scroll.setWidgetResizable(True)
        self.auto_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.auto_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.auto_scroll.setMaximumHeight(220)
        auto_container = QWidget(self.auto_scroll)
        self._automation_list_layout = QVBoxLayout(auto_container)
        self._automation_list_layout.setContentsMargins(0, 2, 0, 2)
        self._automation_list_layout.setSpacing(4)
        # 保留隐藏占位项以兼容内部状态更新；界面上不再展示旧「自动研判分析流」。
        self.stream_item = MasterListItem(
            "auto-stream", "定时任务", auto_container, compact_chips=True
        )
        self.stream_item.hide()
        self._automation_list_layout.addStretch(1)
        self.auto_scroll.setWidget(auto_container)
        self.auto_scroll.hide()
        self.history_panel.add_widget(self.auto_scroll, 0)

        # 对话会话分区（可折叠，右侧保留 + 新对话）
        chat_header = QHBoxLayout()
        chat_header.setContentsMargins(0, 4, 0, 0)
        chat_header.setSpacing(4)
        self.chat_section_toggle = QPushButton("▸ 对话 (0)", self.history_panel)
        self.chat_section_toggle.setObjectName("SidebarSectionToggle")
        self.chat_section_toggle.setFixedHeight(24)
        self.chat_section_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chat_section_toggle.clicked.connect(self._toggle_chat_section)
        self.new_chat_button = QPushButton("+ 新对话", self.history_panel)
        self.new_chat_button.setObjectName("SidebarNewChatBtn")
        self.new_chat_button.setFixedHeight(24)
        self.new_chat_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_chat_button.clicked.connect(self._create_chat_session)
        chat_header.addWidget(self.chat_section_toggle, 1)
        chat_header.addWidget(self.new_chat_button, 0)
        self.history_panel.add_layout(chat_header)

        self.chat_scroll = QScrollArea(self.history_panel)
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._chat_container = QWidget(self.chat_scroll)
        self._chat_list_layout = QVBoxLayout(self._chat_container)
        self._chat_list_layout.setContentsMargins(0, 2, 0, 2)
        self._chat_list_layout.setSpacing(4)
        self._chat_list_layout.addStretch(1)
        self.chat_scroll.setWidget(self._chat_container)
        self.chat_scroll.hide()
        self.history_panel.add_widget(self.chat_scroll, 1)
        self._sidebar_bottom_spacer = QWidget(self.history_panel)
        self._sidebar_bottom_spacer.show()
        self.history_panel.add_widget(self._sidebar_bottom_spacer, 1)
        self.workspace_splitter.addWidget(self.history_panel)

        # 右侧：全宽自适应工作台卡片（左右 18px 内边距）
        self.workspace_card = QFrame(self)
        self.workspace_card.setObjectName("Card")
        self.workspace_card.setMinimumWidth(480)
        card_layout = QVBoxLayout(self.workspace_card)
        card_layout.setContentsMargins(18, 12, 18, 12)
        card_layout.setSpacing(0)

        # 自动化研判流（紧凑头部 + 筛选栏 + 消息流）
        self.automation_view = QWidget(self.workspace_card)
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

        self.workspace_stack = QStackedWidget(self.workspace_card)
        self.automation_view.hide()
        self.scheduled_task_view = ScheduledTaskView(self.workspace_card)
        self.scheduled_task_view.run_requested.connect(self._run_report_task_now)
        self.scheduled_task_view.edit_requested.connect(self._edit_report_task)
        self.scheduled_task_view.delete_requested.connect(self._delete_report_task)
        self.scheduled_task_view.toggle_enabled_requested.connect(
            self._toggle_report_task_enabled
        )
        self.scheduled_task_view.proposal_decision_requested.connect(
            self._decide_report_proposal
        )
        self.scheduled_task_view.proposal_rollback_requested.connect(
            self._rollback_report_proposal
        )
        self.workspace_stack.addWidget(self.scheduled_task_view)
        self.workspace_stack.addWidget(self.automation_view)
        self.chat_view = ChatView(self.workspace_card)
        self.chat_view.send_requested.connect(self._send_chat_message)
        self.chat_view.stop_requested.connect(self._cancel_chat_run)
        self.chat_view.upload_requested.connect(self._upload_chat_attachment)
        self.chat_view.input_bar.attachment_removed.connect(self._remove_pending_attachment)
        self.chat_view.input_bar.attachments_changed.connect(self._sync_pending_attachments)
        self.chat_view.rename_requested.connect(self._rename_chat_session)
        self.chat_view.export_requested.connect(self._export_chat_report)
        self.chat_view.clear_history_requested.connect(self._clear_chat_history)
        self.chat_view.permission_mode_changed.connect(self._on_chat_permission_mode_changed)
        self.chat_view.model_changed.connect(self._on_chat_model_changed)
        self.chat_view.active_skills_changed.connect(self._on_chat_skills_changed)
        self.chat_view.manage_extensions_requested.connect(
            lambda: self.navigation_requested.emit("agent_config")
        )
        self.chat_view.report_action_requested.connect(self._on_report_action_requested)
        self.chat_view.action_confirm_requested.connect(self._on_chat_action_confirm)
        self.chat_view.action_reject_requested.connect(self._on_chat_action_reject)
        self.workspace_stack.addWidget(self.chat_view)
        card_layout.addWidget(self.workspace_stack, 1)

        self.workspace_splitter.addWidget(self.workspace_card)
        self.workspace_splitter.setStretchFactor(0, 0)
        self.workspace_splitter.setStretchFactor(1, 1)
        self.workspace_splitter.setSizes([236, 980])
        self.content.addWidget(self.workspace_splitter, 1)

        self._render_messages(force=True, scroll_to_bottom=True)
        self.chat_view.apply_theme(tokens)
        context.theme.add_listener(self._apply_theme)

    def _apply_theme(self, tokens: Any) -> None:
        """主题切换后刷新对话气泡 Markdown 配色；页面隐藏时延后到重新显示执行。"""
        self._run_theme_update(tokens, self._refresh_theme_widgets)

    def _refresh_theme_widgets(self, tokens: Any) -> None:
        """按新主题重渲染已加载的对话消息。"""
        self.chat_view.apply_theme(tokens)

    def _refresh_with_loading(self) -> None:
        """手动点击刷新时强制拉取最新一页并恢复顶部视图。"""
        self._force_replace_next = True
        super()._refresh_with_loading()

    def fetch_data(self, client: BackendApiClient) -> dict[str, Any]:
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
        tool_calls = client.agent_tool_calls(limit=500, execution_ids=exec_ids) if exec_ids else []
        executions = client.agent_executions(limit=_MAX_FAILED_ENTRIES * 3)
        return {
            "agent_config": client.agent_config(),
            "agent_status": client.agent_status(),
            "models": client.ai_models(),
            "decisions": page_decisions,
            "executions": executions,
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
        incoming_executions = [
            item for item in (data.get("executions") or []) if isinstance(item, dict)
        ]
        incoming_tools = [item for item in (data.get("tool_calls") or []) if isinstance(item, dict)]
        has_more = bool(data.get("has_more", False))

        self._sync_auto_status()
        self._sync_model_display()
        self._sync_status_banner()
        self.chat_view.set_models(self._models)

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
                    "executions": incoming_executions,
                    "tool_calls": incoming_tools,
                    "has_more": has_more,
                }
                self.new_results_button.setText(f"↓ 新增 {new_count} 条执行结果 · 点击查看最新")
                self.new_results_button.show()
            self._sync_filter_options()
            return

        self._force_replace_next = False
        self._pending_refresh_data = None
        self.new_results_button.hide()
        self._loaded_pages = 1
        self._loading_more = False
        self._decisions = incoming_decisions[:_MAX_LOADED_DECISIONS]
        self._executions = incoming_executions
        self._tool_calls = incoming_tools
        self._has_more = has_more

        self._sync_stream_item()
        self._sync_filter_options()
        self._refresh_report_tasks()
        self._refresh_chat_sessions()
        self._render_messages(scroll_to_bottom=True)

    def _toggle_auto_section(self) -> None:
        """折叠或展开左侧「定时任务」分组。"""
        self._auto_section_expanded = not self._auto_section_expanded
        self.auto_scroll.setVisible(self._auto_section_expanded)
        prefix = "▾" if self._auto_section_expanded else "▸"
        self.auto_section_toggle.setText(f"{prefix} 定时任务 ({len(self._report_tasks)})")

    def _toggle_chat_section(self) -> None:
        """折叠或展开左侧「对话」分组。"""
        self._chat_section_expanded = not self._chat_section_expanded
        self.chat_scroll.setVisible(self._chat_section_expanded)
        self._sidebar_bottom_spacer.setVisible(not self._chat_section_expanded)
        prefix = "▾" if self._chat_section_expanded else "▸"
        self.chat_section_toggle.setText(f"{prefix} 对话 ({len(self._chat_sessions)})")

    def _select_auto_stream(self) -> None:
        """切换到当前选中的「定时任务」视图（已下线旧自动研判分析流）。"""
        self._active_chat_session_id = ""
        for item in self._chat_items.values():
            item.set_selected(False)
        if self._chat_ws is not None:
            self._chat_ws.stop()
        if self._active_task_id and self._active_task_id in self._task_items:
            self._select_report_task(self._active_task_id)
        elif self._report_tasks:
            self._select_report_task(str(self._report_tasks[0]["task_id"]))
        else:
            self.scheduled_task_view.set_task(None)
            self.workspace_stack.setCurrentWidget(self.scheduled_task_view)

    def _refresh_report_tasks(self, *, select_task_id: str = "", select_run_id: str = "") -> None:
        """从后台拉取 ``report_task`` 列表并刷新左侧「定时任务」分组。"""
        if self.context.client is None:
            return
        with contextlib.suppress(Exception):
            self._report_tasks = self.context.client.report_tasks()
        self._rebuild_task_list()
        target_id = select_task_id or self._active_task_id
        if target_id and any(str(t.get("task_id")) == target_id for t in self._report_tasks):
            if not self._active_chat_session_id:
                self._select_report_task(target_id, select_run_id=select_run_id)
        elif self._report_tasks and not self._active_chat_session_id:
            self._select_report_task(str(self._report_tasks[0]["task_id"]))
        elif not self._active_chat_session_id:
            self._active_task_id = ""
            self.scheduled_task_view.set_task(None)
            self.workspace_stack.setCurrentWidget(self.scheduled_task_view)

    def _rebuild_task_list(self) -> None:
        """重绘左侧「定时任务」独立列表项（无数据时自动收起，有数据时展开）。"""
        for item in self._task_items.values():
            self._automation_list_layout.removeWidget(item)
            item.deleteLater()
        self._task_items.clear()
        if not self._report_tasks:
            self._auto_section_expanded = False
        elif not self._task_items and not self._auto_section_expanded:
            self._auto_section_expanded = True
        self.auto_scroll.setVisible(self._auto_section_expanded)
        prefix = "▾" if self._auto_section_expanded else "▸"
        self.auto_section_toggle.setText(f"{prefix} 定时任务 ({len(self._report_tasks)})")

        container = self.auto_scroll.widget()
        if container is None:
            return
        insert_idx = 0
        for task in self._report_tasks:
            tid = str(task.get("task_id") or "")
            if not tid:
                continue
            name = str(task.get("name") or "未命名任务")
            tpl = str(task.get("template_type") or "daily_review")
            enabled = bool(task.get("enabled", True))
            cron_expr = str(task.get("cron_expr") or "")
            item = MasterListItem(tid, name, container, compact_chips=True)
            item.set_status("• 启用" if enabled else "• 停用", "success" if enabled else "neutral")
            item.set_chips([(TEMPLATE_LABELS.get(tpl, tpl), "neutral"), (cron_expr, "neutral")])
            item.set_selected(tid == self._active_task_id and not self._active_chat_session_id)
            item.clicked.connect(lambda key: self._select_report_task(str(key)))
            self._automation_list_layout.insertWidget(insert_idx, item)
            self._task_items[tid] = item
            insert_idx += 1

    def _select_report_task(self, task_id: str, *, select_run_id: str = "") -> None:
        """切换并加载指定定时任务的报告执行历史。"""
        self._active_task_id = task_id
        self._active_chat_session_id = ""
        for item in self._chat_items.values():
            item.set_selected(False)
        for tid, item in self._task_items.items():
            item.set_selected(tid == task_id)
        if self._chat_ws is not None:
            self._chat_ws.stop()
        self.workspace_stack.setCurrentWidget(self.scheduled_task_view)

        task = next((t for t in self._report_tasks if str(t.get("task_id")) == task_id), None)
        runs: list[dict[str, Any]] = []
        if self.context.client is not None and task is not None:
            with contextlib.suppress(Exception):
                runs = self.context.client.report_runs(task_id=task_id, limit=50)
                self._task_runs_cache[task_id] = runs
        self.scheduled_task_view.set_task(
            task, runs, select_run_id=select_run_id, models=self._models
        )
        self.scheduled_task_view.set_running(task_id in self._running_report_tasks)

    def _fetch_report_variables(self) -> list[dict[str, Any]] | None:
        """拉取后台报告参数元数据；未连接或旧后台时返回 ``None`` 以便弹窗兜底。"""
        if self.context.client is None:
            return None
        try:
            items = self.context.client.report_variables()
            return items if items else None
        except Exception:
            return None

    def _create_report_task(self) -> None:
        """打开新建定时任务弹窗并提交至后台。"""
        if self.context.client is None:
            return
        dlg = ScheduledTaskDialog(
            self,
            variables=self._fetch_report_variables(),
            models=self._models,
        )
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        try:
            created = self.context.client.create_report_task(dlg.payload())
        except Exception as exc:
            show_toast(
                self, f"创建定时任务失败：{exc}", self.context.theme.tokens, level="error"
            )
            return
        show_toast(self, "定时任务已创建", self.context.theme.tokens, level="success")
        self._auto_section_expanded = True
        self._refresh_report_tasks(select_task_id=str(created.get("task_id") or ""))

    def _edit_report_task(self, task_id: str) -> None:
        """编辑指定定时任务。"""
        if self.context.client is None:
            return
        task = next((t for t in self._report_tasks if str(t.get("task_id")) == task_id), None)
        if task is None:
            return
        dlg = ScheduledTaskDialog(
            self,
            task=task,
            variables=self._fetch_report_variables(),
            models=self._models,
        )
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        try:
            self.context.client.update_report_task(task_id, dlg.payload())
        except Exception as exc:
            show_toast(
                self, f"更新定时任务失败：{exc}", self.context.theme.tokens, level="error"
            )
            return
        show_toast(self, "定时任务已更新", self.context.theme.tokens, level="success")
        self._refresh_report_tasks(select_task_id=task_id)

    def _toggle_report_task_enabled(self, task_id: str, enabled: bool) -> None:
        """启停单个定时任务。"""
        if self.context.client is None:
            return
        try:
            self.context.client.update_report_task(task_id, {"enabled": enabled})
        except Exception as exc:
            show_toast(self, f"切换状态失败：{exc}", self.context.theme.tokens, level="error")
            return
        self._refresh_report_tasks(select_task_id=task_id)

    def _delete_report_task(self, task_id: str) -> None:
        """确认后删除指定定时任务。"""
        if self.context.client is None:
            return
        ans = QMessageBox.question(
            self,
            "删除定时任务",
            "确定删除该定时任务吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            self.context.client.delete_report_task(task_id)
        except Exception as exc:
            show_toast(
                self, f"删除定时任务失败：{exc}", self.context.theme.tokens, level="error"
            )
            return
        show_toast(self, "定时任务已删除", self.context.theme.tokens, level="success")
        self._active_task_id = ""
        self._refresh_report_tasks()

    def _run_report_task_now(self, task_id: str) -> None:
        """异步立即触发一次定时报告任务，并展示 loading 状态避免界面卡死。"""
        if self.context.client is None or task_id in self._running_report_tasks:
            return
        self._running_report_tasks.add(task_id)
        if self._active_task_id == task_id:
            self.scheduled_task_view.set_running(True)

        def _done(result: Any) -> None:
            self._running_report_tasks.discard(task_id)
            run = result if isinstance(result, dict) else {}
            if self._active_task_id == task_id:
                self.scheduled_task_view.set_running(False)
                self._select_report_task(task_id, select_run_id=str(run.get("run_id") or ""))
            if str(run.get("model") or "") == "fact_snapshot":
                show_toast(
                    self,
                    "LLM 调用失败，已回退为事实快照摘要",
                    self.context.theme.tokens,
                    level="warning",
                )
            else:
                show_toast(self, "报告已生成", self.context.theme.tokens, level="success")

        def _failed(message: str) -> None:
            self._running_report_tasks.discard(task_id)
            if self._active_task_id == task_id:
                self.scheduled_task_view.set_running(False)
            show_toast(
                self,
                f"执行报告任务失败：{message}",
                self.context.theme.tokens,
                level="error",
            )

        self.context.fetch_async(
            lambda client: client.run_report_task(task_id),
            _done,
            _failed,
        )

    def _decide_report_proposal(self, run_id: str, proposal_id: str, action: str) -> None:
        """人工确认应用或拒绝单条报告提案。"""
        if self.context.client is None:
            return
        label = "确认应用" if action == "apply" else "拒绝"
        ans = QMessageBox.question(
            self,
            f"{label}提案",
            f"确定{label}该提案吗？应用后将立即写库并留存可回滚审计记录。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            self.context.client.decide_report_proposal(
                run_id,
                proposal_id,
                action=action,
                exchange_id=self.context.exchange_id or None,
                target_account_id=self.context.account_id or None,
            )
        except Exception as exc:
            show_toast(
                self, f"{label}提案失败：{exc}", self.context.theme.tokens, level="error"
            )
            return
        show_toast(self, f"提案已{label}", self.context.theme.tokens, level="success")
        self._select_report_task(self._active_task_id, select_run_id=run_id)

    def _rollback_report_proposal(self, run_id: str, proposal_id: str) -> None:
        """一键回滚已应用的报告提案。"""
        if self.context.client is None:
            return
        ans = QMessageBox.question(
            self,
            "回滚提案",
            "确定将配置回滚至该提案应用前的快照吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            self.context.client.rollback_report_proposal(run_id, proposal_id)
        except Exception as exc:
            show_toast(
                self, f"回滚提案失败：{exc}", self.context.theme.tokens, level="error"
            )
            return
        show_toast(self, "提案已回滚", self.context.theme.tokens, level="success")
        self._select_report_task(self._active_task_id, select_run_id=run_id)

    def _refresh_chat_extensions(self) -> None:
        """拉取已安装的 Skill 与 MCP 插件列表供输入框选择。"""
        if self._chat_client is None:
            return
        skills: list[dict[str, Any]] = []
        plugins: list[dict[str, Any]] = []
        with contextlib.suppress(Exception):
            skills = self._chat_client.list_skills()
        with contextlib.suppress(Exception):
            plugins = self._chat_client.list_tool_sources()
        self.chat_view.set_available_extensions(skills, plugins)

    def _refresh_chat_sessions(self) -> None:
        """从后台拉取会话列表并刷新左侧分组。"""
        if self._chat_client is None:
            return
        with contextlib.suppress(Exception):
            self._chat_sessions = self._chat_client.list_sessions()
        self._rebuild_chat_list()
        self._refresh_chat_extensions()

    def _rebuild_chat_list(self) -> None:
        for item in self._chat_items.values():
            item.deleteLater()
        self._chat_items.clear()
        while self._chat_list_layout.count() > 1:
            it = self._chat_list_layout.takeAt(0)
            if it and it.widget() is not None:
                it.widget().deleteLater()
        for sess in self._chat_sessions:
            sid = str(sess.get("session_id") or "")
            if not sid:
                continue
            title = str(sess.get("title") or "新对话")
            if sess.get("pinned"):
                title = f"📌 {title}"
            perm = str(sess.get("permission_mode") or "ask")
            perm_label = {"read_only": "只读", "ask": "询问", "auto": "自动"}.get(perm, "询问")
            perm_tone = (
                "danger"
                if (perm == "auto" and str(sess.get("trade_env") or "demo") == "live")
                else "neutral"
            )
            ts_text = _format_session_time(sess.get("updated_at_ms") or sess.get("created_at_ms"))
            item = _ChatSessionItem(sid, self._chat_container)
            item.bind(title, perm_label, perm_tone, ts_text, self._select_chat_session)
            item.set_selected(sid == self._active_chat_session_id)
            idx = max(0, self._chat_list_layout.count() - 1)
            self._chat_list_layout.insertWidget(idx, item)
            self._chat_items[sid] = item
        if not self._chat_sessions:
            self._chat_section_expanded = False
        elif not self._chat_section_expanded:
            self._chat_section_expanded = True
        self.chat_scroll.setVisible(self._chat_section_expanded)
        self._sidebar_bottom_spacer.setVisible(not self._chat_section_expanded)
        prefix = "▾" if self._chat_section_expanded else "▸"
        self.chat_section_toggle.setText(f"{prefix} 对话 ({len(self._chat_sessions)})")

    def _create_chat_session(self) -> None:
        """新建对话会话并切换到对话工作台。"""
        if self._chat_client is None:
            show_toast(
                self, "未连接后台服务，无法创建对话", self.context.theme.tokens, level="warning"
            )
            return
        try:
            created = self._chat_client.create_session(
                title="新对话",
                exchange_id=self.context.exchange_id,
                account_id=self.context.account_id,
                account_label=self.context.account_scope(),
                trade_env="demo" if self.context.account_demo else "live",
                model_id=self.chat_view.selected_model_id(),
            )
        except Exception as exc:
            show_toast(self, f"创建对话失败：{exc}", self.context.theme.tokens, level="error")
            return
        sid = str(created.get("session_id") or "")
        self._chat_sessions.insert(0, created)
        self._chat_section_expanded = True
        self._rebuild_chat_list()
        if sid:
            self._select_chat_session(sid)

    def _select_chat_session(self, session_id: str) -> None:
        """异步切换并加载指定对话会话，避免同步 HTTP 请求阻塞主界面造成卡顿。"""
        self._active_chat_session_id = session_id
        self._pending_chat_attachments = []
        self._chat_select_seq += 1
        seq = self._chat_select_seq
        for item in self._task_items.values():
            item.set_selected(False)
        for sid, item in self._chat_items.items():
            item.set_selected(sid == session_id)
        self.workspace_stack.setCurrentWidget(self.chat_view)
        if self._chat_ws is not None:
            self._chat_ws.set_session(session_id)
        if self._chat_client is None:
            return
        chat_client = self._chat_client
        sess_meta = next(
            (s for s in self._chat_sessions if s.get("session_id") == session_id),
            {},
        )
        if sess_meta.get("title"):
            self.chat_view.title_label.setText(str(sess_meta["title"]))
        self.chat_view._set_status_pill("• 加载中…", "accent")

        def _fetch(_backend: BackendApiClient) -> dict[str, Any]:
            detail = chat_client.get_session(session_id)
            skills: list[dict[str, Any]] | None = None
            plugins: list[dict[str, Any]] | None = None
            with contextlib.suppress(Exception):
                skills = chat_client.list_skills()
            with contextlib.suppress(Exception):
                plugins = chat_client.list_tool_sources()
            return {"detail": detail, "skills": skills, "plugins": plugins}

        def _done(payload: Any) -> None:
            if seq != self._chat_select_seq or self._active_chat_session_id != session_id:
                return
            if not isinstance(payload, dict):
                return
            detail = payload.get("detail")
            skills = payload.get("skills")
            plugins = payload.get("plugins")
            if isinstance(skills, list) or isinstance(plugins, list):
                self.chat_view.set_available_extensions(skills or [], plugins or [])
            if isinstance(detail, dict):
                self.chat_view.set_models(
                    self._models, selected_id=str(detail.get("model_id") or "")
                )
                self.chat_view.load_session(detail)

        def _fail(message: str) -> None:
            if seq != self._chat_select_seq:
                return
            self.chat_view._set_status_pill("• 加载失败", "danger")
            show_toast(self, f"读取会话失败：{message}", self.context.theme.tokens, level="error")

        self.context.fetch_async(_fetch, _done, _fail)

    def _on_chat_model_changed(self, model_id: str) -> None:
        """持久化当前会话选中的 AI 模型。"""
        if not self._active_chat_session_id or self._chat_client is None:
            return
        sess = next(
            (s for s in self._chat_sessions if s.get("session_id") == self._active_chat_session_id),
            {},
        )
        prev_model_id = str(sess.get("model_id") or "")
        if model_id == prev_model_id:
            return
        try:
            updated = self._chat_client.update_session(
                self._active_chat_session_id,
                model_id=model_id,
            )
            for idx, s in enumerate(self._chat_sessions):
                if s.get("session_id") == self._active_chat_session_id:
                    self._chat_sessions[idx] = updated
                    break
            show_toast(self, "已切换当前会话模型", self.context.theme.tokens, level="success")
        except Exception as exc:
            self.chat_view.set_selected_model(prev_model_id)
            show_toast(self, f"切换模型失败：{exc}", self.context.theme.tokens, level="error")

    def _on_chat_skills_changed(self, skill_ids: list[str]) -> None:
        """持久化当前会话显式激活的 Skill 列表。"""
        if not self._active_chat_session_id or self._chat_client is None:
            return
        sess = next(
            (s for s in self._chat_sessions if s.get("session_id") == self._active_chat_session_id),
            {},
        )
        prev_skills = list(sess.get("active_skills") or [])
        try:
            updated = self._chat_client.update_session(
                self._active_chat_session_id,
                active_skills=list(skill_ids),
            )
            for idx, s in enumerate(self._chat_sessions):
                if s.get("session_id") == self._active_chat_session_id:
                    self._chat_sessions[idx] = updated
                    break
        except Exception as exc:
            self.chat_view.set_active_skills(prev_skills)
            show_toast(self, f"更新 Skill 失败：{exc}", self.context.theme.tokens, level="error")

    def _on_chat_permission_mode_changed(self, mode: str) -> None:
        """处理聊天窗口三档权限切换（实盘切 ``auto`` 当场弹出强二次确认）。"""
        if not self._active_chat_session_id or self._chat_client is None:
            return
        sess = next(
            (s for s in self._chat_sessions if s.get("session_id") == self._active_chat_session_id),
            {},
        )
        trade_env = str(sess.get("trade_env") or "demo")
        prev_mode = str(sess.get("permission_mode") or "ask")
        if trade_env == "live" and mode == "auto":
            expected = self.context.account_code or self.context.account_name or "LIVE"
            typed, ok = QInputDialog.getText(
                self,
                "确认切换实盘自动模式",
                f"警告：当前为实盘账户！自动模式将在风控预检与频率上限内自动执行 L0–L3 操作。\n"
                f"请输入账户标识「{expected}」确认切换：",
            )
            if not ok or typed.strip() != expected:
                self.chat_view.set_permission_mode(prev_mode, trade_env=trade_env)
                show_toast(
                    self, "已取消切换实盘自动模式", self.context.theme.tokens, level="warning"
                )
                return
        try:
            updated = self._chat_client.update_session(
                self._active_chat_session_id,
                permission_mode=mode,
            )
            for idx, s in enumerate(self._chat_sessions):
                if s.get("session_id") == self._active_chat_session_id:
                    self._chat_sessions[idx] = updated
                    break
            self.chat_view.set_permission_mode(mode, trade_env=trade_env)
            self._rebuild_chat_list()
        except Exception as exc:
            self.chat_view.set_permission_mode(prev_mode, trade_env=trade_env)
            show_toast(self, f"切换权限档位失败：{exc}", self.context.theme.tokens, level="error")

    def _rename_chat_session(self, session_id: str) -> None:
        """重命名当前对话会话。"""
        if not session_id or self._chat_client is None:
            return
        current = next(
            (
                str(s.get("title") or "")
                for s in self._chat_sessions
                if s.get("session_id") == session_id
            ),
            "",
        )
        new_title, ok = QInputDialog.getText(self, "重命名对话", "会话标题：", text=current)
        if not ok or not new_title.strip():
            return
        try:
            updated = self._chat_client.update_session(session_id, title=new_title.strip())
            for idx, s in enumerate(self._chat_sessions):
                if s.get("session_id") == session_id:
                    self._chat_sessions[idx] = updated
                    break
            self._rebuild_chat_list()
            self.chat_view.title_label.setText(new_title.strip())
        except Exception as exc:
            show_toast(self, f"重命名失败：{exc}", self.context.theme.tokens, level="error")

    def _export_chat_report(self, session_id: str) -> None:
        """将当前会话记录导出为本地 Markdown 报告文件。"""
        messages = self.chat_view.session_messages()
        if not messages:
            show_toast(self, "当前对话暂无可导出内容", self.context.theme.tokens, level="info")
            return
        title = self.chat_view.title_label.text().strip() or "AI对话报告"
        default_name = f"{title.replace('/', '_').replace(' ', '_')}.md"
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "导出报告",
            default_name,
            "Markdown 文档 (*.md);;文本文件 (*.txt)",
        )
        if not file_path:
            return
        lines: list[str] = [f"# {title}", ""]
        for m in messages:
            role_name = "用户" if str(m.get("role") or "") == "user" else "AI 助手"
            ts_str = _format_session_time(m.get("created_at_ms"))
            header = f"## {role_name}" + (f" · {ts_str}" if ts_str else "")
            lines.append(header)
            lines.append("")
            lines.append(str(m.get("content") or "").strip())
            lines.append("")
        try:
            with open(file_path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines))
            show_toast(self, f"报告已导出：{file_path}", self.context.theme.tokens, level="success")
        except OSError as exc:
            show_toast(self, f"导出失败：{exc}", self.context.theme.tokens, level="error")

    def _clear_chat_history(self, session_id: str) -> None:
        """确认后删除当前会话并切换至干净视图或新会话。"""
        if not session_id or self._chat_client is None:
            return
        reply = QMessageBox.question(
            self,
            "清除历史",
            "确认删除当前对话及其全部消息记录？此操作不可撤销。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            self._chat_client.delete_session(session_id)
            self._chat_sessions = [
                s for s in self._chat_sessions if str(s.get("session_id") or "") != session_id
            ]
            self._active_chat_session_id = ""
            self._rebuild_chat_list()
            if self._chat_sessions:
                next_sid = str(self._chat_sessions[0].get("session_id") or "")
                if next_sid:
                    self._select_chat_session(next_sid)
            else:
                self._select_auto_stream()
            show_toast(self, "已清除当前对话历史", self.context.theme.tokens, level="success")
        except Exception as exc:
            show_toast(self, f"清除失败：{exc}", self.context.theme.tokens, level="error")

    def _on_chat_action_confirm(
        self,
        action_id: str,
        payload_hash: str,
        confirm_phrase: str,
        allow_for_session: bool,
    ) -> None:
        """人工点击确认卡片后调用后台执行写操作提案。"""
        if not action_id or self._chat_client is None:
            return
        sess = next(
            (s for s in self._chat_sessions if s.get("session_id") == self._active_chat_session_id),
            {},
        )
        trade_env = str(sess.get("trade_env") or ("demo" if self.context.account_demo else "live"))
        expected_phrase = (
            self.context.account_code or self.context.account_name or "LIVE"
            if trade_env == "live"
            else ""
        )
        try:
            res = self._chat_client.confirm_action(
                action_id,
                payload_hash=payload_hash,
                account_id=self.context.account_id,
                trade_env=trade_env,
                confirm_phrase=confirm_phrase,
                expected_live_phrase=expected_phrase,
                allow_for_session=allow_for_session,
            )
            status = str(res.get("status") or "succeeded")
            err = str(res.get("error") or "")
            detail = err or ("已确认并生效" if status == "succeeded" else "")
            self.chat_view.update_action_status(action_id, status, detail)
            level = "success" if status == "succeeded" else "warning"
            show_toast(
                self,
                detail or f"提案状态：{status}",
                self.context.theme.tokens,
                level=level,
            )
        except Exception as exc:
            err_text = str(exc)
            detail_msg = err_text
            response = getattr(exc, "response", None)
            if response is not None:
                with contextlib.suppress(Exception):
                    payload = response.json()
                    if isinstance(payload, dict) and payload.get("detail"):
                        detail_msg = str(payload["detail"])
            self.chat_view.update_action_status(action_id, "failed", detail_msg)
            show_toast(
                self, f"确认执行失败：{detail_msg}", self.context.theme.tokens, level="error"
            )

    def _on_chat_action_reject(self, action_id: str, reason: str) -> None:
        """人工点击拒绝按钮后作废待确认提案。"""
        if not action_id or self._chat_client is None:
            return
        try:
            res = self._chat_client.reject_action(action_id, reason=reason)
            status = str(res.get("status") or "rejected")
            self.chat_view.update_action_status(action_id, status, reason or "已拒绝")
            show_toast(self, "已拒绝该写操作提案", self.context.theme.tokens, level="info")
        except Exception as exc:
            show_toast(self, f"拒绝提案失败：{exc}", self.context.theme.tokens, level="error")

    def _on_report_action_requested(self, action_key: str, data: dict[str, Any]) -> None:
        """响应研判报告卡片底部快捷操作按钮。"""
        symbol = str(data.get("symbol") or "当前标的")
        if action_key == "export_report":
            raw_md = str(data.get("raw_markdown") or "").strip()
            if raw_md:
                title = str(data.get("title") or "研判报告")
                default_name = f"{title.replace('/', '_').replace(' ', '_')}.md"
                file_path, _ = QFileDialog.getSaveFileName(
                    self, "导出完整报告", default_name, "Markdown 文档 (*.md)"
                )
                if file_path:
                    try:
                        with open(file_path, "w", encoding="utf-8") as fh:
                            fh.write(raw_md)
                        show_toast(
                            self, f"已导出：{file_path}", self.context.theme.tokens, level="success"
                        )
                    except OSError as exc:
                        show_toast(
                            self, f"导出失败：{exc}", self.context.theme.tokens, level="error"
                        )
            else:
                self._export_chat_report(self._active_chat_session_id)
        elif action_key == "create_grid":
            self.navigation_requested.emit("strategy")
            show_toast(
                self, f"已跳转策略管理，可基于 {symbol} 研判参数创建网格", self.context.theme.tokens
            )
        elif action_key == "watch":
            show_toast(
                self, f"已将 {symbol} 加入关注提示", self.context.theme.tokens, level="success"
            )
        elif action_key == "alert":
            show_toast(self, f"已为 {symbol} 标记预警提醒", self.context.theme.tokens, level="info")

    def _sync_pending_attachments(self, items: list[Any]) -> None:
        """同步历史回填恢复的待发送附件队列。"""
        self._pending_chat_attachments = [dict(a) for a in items if isinstance(a, dict)]

    def _remove_pending_attachment(self, attachment_id: str) -> None:
        """从待发送附件队列中移除指定附件。"""
        self._pending_chat_attachments = [
            a for a in self._pending_chat_attachments if a.get("attachment_id") != attachment_id
        ]

    def _upload_chat_attachment(self, file_path: str) -> None:
        """上传文档或图片附件并加入待发送队列。"""
        if not self._active_chat_session_id or self._chat_client is None:
            return
        local_path = Path(file_path)
        is_temp_paste = local_path.name.startswith("astra_paste_") and local_path.suffix == ".png"
        try:
            att = self._chat_client.upload_attachment(self._active_chat_session_id, file_path)
            att_id = str(att.get("attachment_id") or "")
            fname = str(att.get("filename") or local_path.name)
            fext = str(att.get("file_ext") or local_path.suffix.lstrip(".")).lower()
            if att_id:
                self._pending_chat_attachments.append(
                    {"attachment_id": att_id, "filename": fname, "file_ext": fext}
                )
            self.chat_view.input_bar.set_attachments(list(self._pending_chat_attachments))
            is_img = fext in {"png", "jpg", "jpeg", "webp"}
            tip = "已附加图片" if is_img else "已上传并解析"
            show_toast(
                self,
                f"{tip}：{fname}",
                self.context.theme.tokens,
                level="success",
            )
        except Exception as exc:
            show_toast(self, f"附件上传失败：{exc}", self.context.theme.tokens, level="error")
        finally:
            if is_temp_paste:
                with contextlib.suppress(OSError):
                    local_path.unlink()

    def _send_chat_message(self, text: str) -> None:
        """发送消息并携带待发送附件与激活 Skill，随后清空输入区附件队列。"""
        if not self._active_chat_session_id or self._chat_client is None:
            return
        pending_atts = list(self._pending_chat_attachments)
        att_ids = [a["attachment_id"] for a in pending_atts if a.get("attachment_id")]
        att_cards = [
            {
                "type": "attachment",
                "attachment_id": a.get("attachment_id", ""),
                "filename": a.get("filename", ""),
                "file_ext": a.get("file_ext", ""),
            }
            for a in pending_atts
        ]
        skill_cards = self.chat_view.active_skill_cards()
        self._pending_chat_attachments.clear()
        self.chat_view.setUpdatesEnabled(False)
        try:
            self.chat_view.input_bar.set_attachments([])
            self.chat_view.set_active_skills([])
            self.chat_view.append_message(
                {
                    "role": "user",
                    "content": text,
                    "cards": [*skill_cards, *att_cards],
                }
            )
            self.chat_view.begin_streaming()
        finally:
            self.chat_view.setUpdatesEnabled(True)
            self.chat_view.update()
        try:
            selected_model = self.chat_view.selected_model_id() or None
            selected_effort = self.chat_view.selected_reasoning_effort() or None
            res = self._chat_client.send_message(
                self._active_chat_session_id,
                text,
                attachment_ids=att_ids,
                model_id=selected_model,
                reasoning_effort=selected_effort,
            )
            self._active_chat_run_id = str(res.get("run_id") or "")
        except Exception as exc:
            self.chat_view.handle_stream_event({"type": "error", "error": str(exc)})

    def _cancel_chat_run(self) -> None:
        """取消当前正在生成的对话轮次。"""
        if self._active_chat_run_id and self._chat_client is not None:
            with contextlib.suppress(Exception):
                self._chat_client.cancel_run(self._active_chat_run_id)

    def _on_chat_ws_event(self, payload: dict[str, Any]) -> None:
        """接收 ``WS /ws/chat`` 事件并投递给当前对话视图。"""
        if str(payload.get("session_id") or "") != self._active_chat_session_id:
            return
        self.chat_view.handle_stream_event(payload)
        if payload.get("type") in {"message_done", "error"}:
            self._active_chat_run_id = ""
            self._refresh_chat_sessions()

    def _filter_sidebar(self, query: str) -> None:
        """按关键字过滤左侧定时任务与对话会话。"""
        needle = query.strip().lower()
        if not needle:
            for item in self._task_items.values():
                item.show()
            for item in self._chat_items.values():
                item.show()
            return
        for task in self._report_tasks:
            tid = str(task.get("task_id") or "")
            item = self._task_items.get(tid)
            if item is not None:
                title = str(task.get("name") or "").lower()
                item.setVisible(needle in title)
        for sess in self._chat_sessions:
            sid = str(sess.get("session_id") or "")
            item = self._chat_items.get(sid)
            if item is not None:
                title = str(sess.get("title") or "").lower()
                item.setVisible(needle in title)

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
        self._executions = list(pending.get("executions") or [])
        self._tool_calls = list(pending.get("tool_calls") or [])
        self._has_more = bool(pending.get("has_more", False))
        self._sync_stream_item()
        self._sync_filter_options()
        self._render_messages(force=True, scroll_to_bottom=True)

    def _scroll_to_bottom(self) -> None:
        """聊天框式自动贴底：先同步重算布局再定位，并在事件循环稳定后二次兜底。"""
        self._apply_scroll_to_bottom()
        # 卡片重建后滚动条最大值可能延迟更新，稍后再补一次定位。
        QTimer.singleShot(0, self._apply_scroll_to_bottom)

    def _apply_scroll_to_bottom(self) -> None:
        """将滚动条定位到当前内容底部，同时避免误触发向上翻页。"""
        bar = self.message_scroll.verticalScrollBar()
        if bar is None:
            return
        self.message_layout.activate()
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

        def _fetch_next(client: BackendApiClient) -> dict[str, Any]:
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
                anchored = False

                def _anchor_scroll(prev_val: int = old_val, prev_max: int = old_max) -> None:
                    nonlocal anchored
                    if anchored:
                        return
                    self.message_layout.activate()
                    self.message_container.adjustSize()
                    new_max = bar.maximum()
                    if new_max <= prev_max:
                        return
                    anchored = True
                    self._suppress_auto_load_more = True
                    try:
                        bar.setValue(prev_val + (new_max - prev_max))
                    finally:
                        self._suppress_auto_load_more = False

                def _on_range_changed(_min_v: int, _max_v: int) -> None:
                    _anchor_scroll()
                    if anchored:
                        with contextlib.suppress(RuntimeError, TypeError):
                            bar.rangeChanged.disconnect(_on_range_changed)

                bar.rangeChanged.connect(_on_range_changed)
                QTimer.singleShot(0, _anchor_scroll)
                QTimer.singleShot(40, _anchor_scroll)
                QTimer.singleShot(120, _anchor_scroll)

        def _fail(message: str) -> None:
            if seq != self._load_more_seq:
                return
            self._loading_more = False
            if self.load_more_button is not None:
                self.load_more_button.set_loading(False)
            show_toast(
                self, message or "加载历史记录失败", self.context.theme.tokens, level="error"
            )

        self.context.fetch_async(_fetch_next, _done, _fail)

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

    def _failed_entries(self) -> list[dict[str, Any]]:
        """取当前筛选条件下应当展示的「失败轮次」条目（最新在前）。

        失败轮次没有 symbol/action，因此在按币种或动作筛选时不再展示，
        避免出现无法解释的空卡片；时间范围筛选仍然生效。
        """
        if self._selected_symbol or self._selected_action:
            return []
        entries = _failed_execution_entries(self._executions, self._decisions)
        since_ms = _since_ms_for_range(self._selected_time_range)
        if since_ms is None:
            return entries
        kept: list[dict[str, Any]] = []
        for item in entries:
            try:
                if int(item.get("created_at_ms") or 0) >= since_ms:
                    kept.append(item)
            except (TypeError, ValueError):
                continue
        return kept

    def _visible_entries(self) -> list[dict[str, Any]]:
        """合并真实决策与失败轮次，按时间倒序返回（最新在前）。"""
        merged = list(self._filtered_decisions()) + self._failed_entries()
        merged.sort(key=lambda item: _entry_ts(item), reverse=True)
        return merged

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
        """同步当前生效默认模型展示（仅回显）。"""
        active_model = str(self._agent_status.get("model") or "").strip()
        if not active_model:
            usable_models = [
                m
                for m in self._models
                if m.get("enabled", True) and m.get("provider_enabled", True)
            ]
            default_item = next((m for m in usable_models if m.get("is_default")), None)
            if default_item is None and usable_models:
                default_item = usable_models[0]
            if default_item is not None:
                active_model = str(
                    default_item.get("label") or default_item.get("model_name") or ""
                ).strip()

        self.model_summary_label.setText(active_model or "未配置模型")
        self.model_summary_label.setToolTip(
            f"当前默认模型：{active_model}" if active_model else "未配置默认模型"
        )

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
            self.stream_item.set_status("• 待配置", "warning")
        elif enabled:
            self.stream_item.set_status("• 运行中", "success")
        else:
            self.stream_item.set_status("• 已暂停", "neutral")

        count = len(self._decisions)
        if count == 0:
            self.stream_item.set_chips([("等待首次研判", "neutral")])
            return
        countdown = _countdown_text(self._agent_status.get("next_run_ms")).replace("下次 ", "")
        if countdown:
            summary = f"{count}条 · {countdown}"
        elif self._agent_status.get("running"):
            summary = f"{count}条 · 研判中"
        else:
            latest_ts = _short_time_text(self._decisions[0].get("created_at_ms"))
            summary = f"{count}条 · {latest_ts}" if latest_ts else f"{count}条"
        self.stream_item.set_chips([(summary, "neutral")])

    def _grouped_tool_calls(self) -> dict[str, list[dict[str, Any]]]:
        """按 execution_id 聚合真实工具调用记录，并保持正序展示。"""
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in reversed(self._tool_calls):
            exec_id = str(item.get("execution_id") or "")
            if exec_id:
                grouped.setdefault(exec_id, []).append(item)
        return grouped

    def _render_messages(self, *, force: bool = False, scroll_to_bottom: bool = False) -> None:
        """按从旧到新顺序分页渲染决策流（最新在最底部）；签名未变时跳过重建。

        决策流由两部分合并而成：真实决策卡片，以及「本轮研判失败」的轻量条目，
        后者保证失败轮次也能在时间线上留下痕迹，不会表现为无解释的长时间空档。
        """
        entries = self._visible_entries()
        total_count = len(self._decisions)
        visible_entries = list(reversed(entries[:_MAX_LOADED_DECISIONS]))
        visible_count = len(visible_entries)
        failed_count = sum(1 for item in visible_entries if item.get("kind") == "failed_cycle")
        has_filters = bool(
            self._selected_symbol or self._selected_action or self._selected_time_range
        )
        suffix_parts = [f"共 {visible_count} 条"]
        if failed_count:
            suffix_parts.append(f"{failed_count} 条失败")
        if has_filters and not self._has_server_sync:
            self.filter_count_label.setText(f"已筛选 {visible_count} / {total_count} 条")
        elif has_filters:
            more = " · 还有更多" if self._has_more else ""
            detail = f" · {failed_count} 条失败" if failed_count else ""
            self.filter_count_label.setText(f"已匹配 {visible_count} 条{detail}{more}")
        elif self._has_more:
            detail = f" · {failed_count} 条失败" if failed_count else ""
            self.filter_count_label.setText(f"已加载 {visible_count} 条{detail} · 还有更多")
        else:
            self.filter_count_label.setText(" · ".join(suffix_parts))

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
                for item in visible_entries
            ],
        ]
        signature = repr(signature_parts)
        if not force and signature == self._render_signature:
            if scroll_to_bottom and visible_entries:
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

        if not visible_entries:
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
        for item in visible_entries:
            heading = _date_heading(item.get("created_at_ms"))
            if heading and heading != last_date:
                last_date = heading
                self.message_layout.addWidget(self._build_date_divider(heading))
            if item.get("kind") == "failed_cycle":
                self.message_layout.addWidget(self._build_failed_cycle_widget(item))
                continue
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

    def _build_failed_cycle_widget(self, item: dict[str, Any]) -> QWidget:
        """构造「本轮研判失败」的轻量时间线条目。

        失败轮次不会产生决策记录，若不呈现，时间线上就会出现无法解释的空档，
        因此这里用一条紧凑提示保留痕迹（不展开工具详情，避免误导）。
        """
        frame = QFrame(self.message_container)
        frame.setObjectName("ChatBubbleAi")
        row = QHBoxLayout(frame)
        row.setContentsMargins(16, 8, 16, 8)
        row.setSpacing(10)

        row.addWidget(StatusBadge("本轮研判失败", "danger", frame))

        reason = str(item.get("reason") or "").strip() or "模型未返回有效决策"
        if len(reason) > _MAX_TOOL_PREVIEW_CHARS:
            reason = f"{reason[:_MAX_TOOL_PREVIEW_CHARS]}…"
        body = QLabel(reason, frame)
        body.setObjectName("Muted")
        body.setWordWrap(True)
        row.addWidget(body, 1)

        latency = item.get("latency_ms")
        if latency not in (None, "", 0):
            latency_lbl = QLabel(f"{int(latency):,} ms", frame)
            latency_lbl.setObjectName("FieldHint")
            row.addWidget(latency_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        ts_lbl = QLabel(time_text(item.get("created_at_ms")), frame)
        ts_lbl.setObjectName("FieldHint")
        row.addWidget(ts_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        return frame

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
        exec_status = str(item.get("execution_status") or "").strip().lower()
        exec_error = str(item.get("execution_error") or "").strip()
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

        if exec_status in {"rejected", "failed"}:
            badge_text = "已拒绝" if exec_status == "rejected" else "执行失败"
            badge = StatusBadge(badge_text, "warning" if exec_status == "rejected" else "danger", card)
            if exec_error:
                badge.setToolTip(exec_error)
            s_row.addWidget(badge)

        conf_text = _format_confidence(item.get("confidence"))
        if conf_text:
            conf_lbl = QLabel(conf_text, card)
            conf_lbl.setObjectName("Muted")
            s_row.addWidget(conf_lbl)

        if strategy_id:
            strat_lbl = QLabel(f"策略 {strategy_id}", card)
            strat_lbl.setObjectName("Muted")
            s_row.addWidget(strat_lbl)
        elif exec_error:
            err_lbl = QLabel(exec_error, card)
            err_lbl.setObjectName("Muted")
            err_lbl.setToolTip(exec_error)
            s_row.addWidget(err_lbl)

        s_row.addStretch(1)
        if strategy_id:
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

        def _run(client: BackendApiClient) -> Any:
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
