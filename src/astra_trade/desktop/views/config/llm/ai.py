"""AI 管理页面：左侧供应商列表 + 右侧供应商配置、模型列表、任务模型绑定与 Agent 配置审计。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.common.domain.agent import AgentTradeMode
from astra_trade.common.domain.ai_tasks import AI_TASKS
from astra_trade.common.utils.time import utc_now_ms
from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.components.common.alert_banner import AlertBanner
from astra_trade.desktop.components.common.collapsible_card import CollapsibleCard
from astra_trade.desktop.components.common.combo import ComboBox
from astra_trade.desktop.components.common.confirm_dialog import confirm, error
from astra_trade.desktop.components.common.data_table import Column, DataTable
from astra_trade.desktop.components.common.empty_state import EmptyStateWidget
from astra_trade.desktop.components.common.forms import (
    Field,
    FieldGrid,
    ToggleSwitch,
    form_row,
    style_form,
)
from astra_trade.desktop.components.common.inline_actions import InlineAction, InlineActionsCell
from astra_trade.desktop.components.common.loading import LoadingButton, LoadingOverlay
from astra_trade.desktop.components.common.master_list import MasterListItem
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.segmented_control import SegmentedControl
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.structured_row_card import RowColumn, StructuredRowCard
from astra_trade.desktop.components.common.tag_input import TagInput
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.styles.tokens import ThemeTokens
from astra_trade.desktop.utils.formatting import time_text
from astra_trade.desktop.utils.labels import (
    AGENT_ACTION,
    DIRECTION,
    TOOL_STATUS,
    code_label,
)
from astra_trade.desktop.views.base import BasePage
from astra_trade.desktop.views.config.llm.ai_model_dialog import AIModelDialog
from astra_trade.desktop.views.config.llm.ai_model_logs_dialog import AIModelLogsDialog
from astra_trade.desktop.views.config.llm.ai_provider_dialog import AIProviderDialog

# 模型列表滚动区最小高度：单张模型卡片 80px，默认露出约 3 行。
_MODEL_LIST_MIN_HEIGHT = 260

# 页面每 10 秒自动刷新一次；三张表单各自保存，未保存时不能被后台数据顶掉。
_CONFIG_UNSAVED_HINT = (
    "有未保存的修改：自动刷新不会覆盖配置卡，点「保存配置」生效，或切换供应商放弃。"
)
_TASKS_UNSAVED_HINT = "有未保存的绑定：自动刷新不会覆盖选择，点「保存绑定」生效。"
_AGENT_UNSAVED_HINT = "有未保存的修改：自动刷新不会覆盖 Agent 配置，点「保存 Agent 配置」生效。"


def _extra_of(item: dict[str, Any]) -> dict[str, Any]:
    """读取扩展字段。"""
    extra = item.get("extra")
    return extra if isinstance(extra, dict) else {}


def _key_status(provider: dict[str, Any]) -> tuple[str, str]:
    """把供应商配置转换为密钥状态徽章。"""
    if not provider.get("enabled", True):
        return "未启用", "neutral"
    if not provider.get("has_api_key"):
        return "缺少 Key", "warning"
    return "已配置", "success"


def _model_status(model: dict[str, Any]) -> str:
    """模型状态文案。"""
    if not model.get("enabled", True):
        return "已停用"
    return "默认" if model.get("is_default") else "启用"


class AiPage(BasePage):
    """供应商连接、模型列表、任务模型绑定与 Agent 配置审计。"""

    # 全局配置页：模型与任务绑定不区分交易账户，页头不跟随账户联动。
    account_scoped = False

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建页面。"""
        super().__init__(
            "大模型管理",
            "全局配置：左侧选择供应商；右侧维护连接配置、模型列表与任务模型绑定，并查看 Agent 配置与审计。",
            context,
            parent,
        )
        self._providers: list[dict[str, Any]] = []
        self._models: list[dict[str, Any]] = []
        self._tasks: list[dict[str, Any]] = []
        self._task_bindings: dict[str, str] = {}
        self._token_stats: dict[str, Any] = {}
        # 三张表单各自保存：供应商配置、任务绑定、Agent 配置。
        self._config_dirty = False
        self._tasks_dirty = False
        self._agent_dirty = False
        # 正在把后台数据写回表单，期间控件信号不算用户编辑。
        self._applying = False
        # 最近一次保存时刻；早于它发起的响应可能带着旧数据，直接丢弃表单回填。
        self._saved_at_ms = 0
        self._available_agent_symbols: list[str] = []
        # 已灌入选择器的币种；``None`` 表示尚未同步过，首次必定重建。
        self._agent_symbol_items: list[str] | None = None
        self._agent_exchange_id = context.exchange_id
        self._task_signature: tuple[Any, ...] | None = None
        self._rows: dict[str, MasterListItem] = {}
        self._selected = ""
        tokens = context.theme.tokens

        run_button = LoadingButton("立即分析", self, color=tokens.on_accent)
        run_button.setObjectName("Primary")
        run_button.setCursor(Qt.CursorShape.PointingHandCursor)
        run_button.setIcon(make_icon("spark", tokens.on_accent, size=15))
        run_button.setIconSize(QSize(15, 15))
        run_button.clicked.connect(self.run_agent)
        self.run_button = run_button
        add_provider = QPushButton("新增供应商", self)
        add_provider.setObjectName("Primary")
        add_provider.setCursor(Qt.CursorShape.PointingHandCursor)
        add_provider.setIcon(make_icon("plus", tokens.on_accent, size=15))
        add_provider.setIconSize(QSize(15, 15))
        add_provider.clicked.connect(self.add_provider)
        self.add_header_action(run_button)
        self.add_header_action(add_provider)

        refresh = LoadingButton("刷新", self, color=tokens.muted)
        refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh.setIcon(make_icon("refresh", tokens.muted, size=15))
        refresh.setIconSize(QSize(15, 15))
        refresh.clicked.connect(self._refresh_with_loading)
        self.refresh_button = refresh
        self.actions_layout.insertWidget(0, refresh)

        # 左侧主列表 ------------------------------------------------------
        self.list_panel = Panel("模型供应商", "点击切换供应商", self)
        self.list_panel.setFixedWidth(270)
        self.search = QLineEdit(self.list_panel)
        self.search.setObjectName("MarketSearch")
        self.search.setPlaceholderText("搜索供应商")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(32)
        self.search.addAction(
            make_icon("search", tokens.muted, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search.textChanged.connect(self._filter_rows)
        self.list_panel.add_widget(self.search)
        scroll = QScrollArea(self.list_panel)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        list_content = QWidget(scroll)
        list_content.setObjectName("MarketListContent")
        self._list_layout = QVBoxLayout(list_content)
        self._list_layout.setContentsMargins(4, 2, 4, 2)
        self._list_layout.setSpacing(2)
        self._list_layout.addStretch(1)
        scroll.setWidget(list_content)
        self.list_panel.add_widget(scroll, 1)

        # 右侧：供应商配置卡（默认收起）------------------------------------
        self.config_card = CollapsibleCard("供应商配置", self)
        self.config_badge = StatusBadge("", "neutral", self.config_card)
        self.config_card.add_summary_widget(self.config_badge)
        self.config_summary = QLabel("", self.config_card)
        self.config_summary.setObjectName("MasterMeta")
        self.config_card.add_summary_widget(self.config_summary)

        self.alert = AlertBanner(
            "缺少 API Key：该供应商下的模型将无法调用。", "warning", self.config_card
        )
        self.config_card.add_widget(self.alert)

        self.base_url = QLineEdit(self.config_card)
        self.base_url.setPlaceholderText("https://api.deepseek.com")
        self.api_key = QLineEdit(self.config_card)
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText("粘贴新的 API Key")
        copy_key = QPushButton("复制", self.config_card)
        copy_key.setToolTip("复制输入框中的 API Key")
        copy_key.clicked.connect(self._copy_api_key)
        self.key_toggle = QPushButton("显示", self.config_card)
        self.key_toggle.setCheckable(True)
        self.key_toggle.toggled.connect(self._toggle_key_visible)
        self.timeout = QDoubleSpinBox(self.config_card)
        self.timeout.setRange(1, 600)
        self.timeout.setDecimals(0)
        self.timeout.setValue(30)
        self.timeout.setSuffix(" 秒")
        self.enabled = QCheckBox("启用", self.config_card)
        self.enabled.setChecked(True)

        form = QFormLayout()
        key_row = QHBoxLayout()
        key_row.setContentsMargins(0, 0, 0, 0)
        key_row.setSpacing(8)
        key_row.addWidget(self.api_key, 1)
        key_row.addWidget(copy_key)
        key_row.addWidget(self.key_toggle)
        self.base_url_label = form_row(form, "Base URL", self.base_url, required=True)
        # 本地服务可不填 Key，不打星号。
        form.addRow("API Key", key_row)
        form.addRow("超时秒数", self.timeout)
        form.addRow("", self.enabled)
        style_form(form)
        self.config_card.add_layout(form)

        footer = QHBoxLayout()
        self.config_hint = QLabel("", self.config_card)
        self.config_hint.setObjectName("Muted")
        self.delete_button = QPushButton("删除", self.config_card)
        self.delete_button.setObjectName("Ghost")
        self.delete_button.setProperty("tone", "danger")
        self.delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_button.clicked.connect(self.delete_provider)
        save_button = LoadingButton("保存配置", self.config_card)
        save_button.setObjectName("Primary")
        save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        save_button.clicked.connect(self.save_config)
        self.save_config_button = save_button
        footer.addWidget(self.config_hint, 1)
        footer.addWidget(self.delete_button)
        footer.addWidget(save_button)
        self.config_card.add_layout(footer)
        # 配置卡默认收起，需要时由用户点击「展开配置」。
        self.config_card.set_expanded(False, animated=False)

        # 右侧：模型列表（默认展开）------------------------------------------------
        self.models_card = CollapsibleCard("模型列表", self)
        self.models_badge = StatusBadge("", "neutral", self.models_card)
        self.models_card.add_summary_widget(self.models_badge)
        add_model = QPushButton("+ 新增模型", self.models_card)
        add_model.setCursor(Qt.CursorShape.PointingHandCursor)
        add_model.clicked.connect(self.add_model)
        # 测试连通属于模型/供应商整体可用性，按钮跟模型列表放在同一张卡。
        self.test_button = LoadingButton("测试连通", self.models_card, color=tokens.accent)
        self.test_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_button.clicked.connect(self.test_provider)
        self.models_card.add_header_action(self.test_button)
        self.models_card.add_header_action(add_model)
        self._model_cards: dict[str, StructuredRowCard] = {}
        models_scroll = QScrollArea(self.models_card)
        models_scroll.setWidgetResizable(True)
        models_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        models_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # 单张模型卡片 80px，滚动区至少露出 3 行，避免只显示半张卡片。
        models_scroll.setMinimumHeight(_MODEL_LIST_MIN_HEIGHT)
        self.models_scroll = models_scroll
        models_content = QWidget(models_scroll)
        models_content.setObjectName("ModelListContent")
        self._model_list_layout = QVBoxLayout(models_content)
        self._model_list_layout.setContentsMargins(0, 0, 0, 0)
        self._model_list_layout.setSpacing(0)
        self._model_rows = QVBoxLayout()
        self._model_rows.setContentsMargins(0, 0, 0, 0)
        self._model_rows.setSpacing(8)
        self._model_list_layout.addLayout(self._model_rows)
        self._model_list_layout.addStretch(1)
        self.models_empty = EmptyStateWidget(
            "暂无模型",
            "点击右上角「+ 新增模型」添加",
            models_content,
            action_text="+ 新增模型",
        )
        self.models_empty.action_clicked.connect(self.add_model)
        self.models_empty.hide()
        self._model_list_layout.addWidget(self.models_empty)
        self._model_list_layout.addStretch(1)
        models_scroll.setWidget(models_content)
        self.models_card.add_widget(models_scroll, 1)
        self.models_card.set_expanded(True, animated=False)
        self.overlay = LoadingOverlay(self.models_card, text="正在刷新…", color=tokens.accent)

        # 右侧：Token 消耗统计 --------------------------------------------
        self.token_card = CollapsibleCard("Token 消耗统计", self)
        self.token_summary = QLabel("暂无消耗记录", self.token_card)
        self.token_summary.setObjectName("Muted")
        self.token_card.add_summary_widget(self.token_summary)
        self.token_tabs = SegmentedControl(["总计 / 模型", "每天", "每月"], self.token_card)
        self.token_card.add_widget(self.token_tabs)
        self.token_table = DataTable(
            [
                Column("模型 / 日期", width=220),
                Column("输入 Tokens", resize=QHeaderView.ResizeMode.Fixed, width=120),
                Column("输出 Tokens", resize=QHeaderView.ResizeMode.Fixed, width=120),
                Column("总 Tokens", resize=QHeaderView.ResizeMode.Fixed, width=120),
                Column("调用次数", resize=QHeaderView.ResizeMode.Fixed, width=100),
            ],
            self.token_card,
            sortable=False,
            compact=True,
            auto_height=True,
        )
        self.token_card.add_widget(self.token_table)
        self.token_card.set_expanded(True, animated=False)
        self.token_tabs.changed.connect(self._render_token_stats)

        # 右侧：任务模型绑定（独立卡片，默认展开）--------------------------------
        self.tasks_card = CollapsibleCard("任务模型绑定", self)
        self.tasks_badge = StatusBadge("", "neutral", self.tasks_card)
        self.tasks_card.add_summary_widget(self.tasks_badge)
        self.task_combos: dict[str, QComboBox] = {}
        task_form = QFormLayout()
        for code, label in AI_TASKS:
            combo = QComboBox(self.tasks_card)
            self.task_combos[code] = combo
            task_form.addRow(label, combo)
        style_form(task_form)
        task_form.setVerticalSpacing(8)
        self.tasks_card.add_layout(task_form)
        self.tasks_card.content_layout.setSpacing(8)

        self.tasks_hint = QLabel("未绑定的任务使用默认模型。", self.tasks_card)
        self.tasks_hint.setObjectName("Muted")
        save_tasks = LoadingButton("保存绑定", self.tasks_card)
        save_tasks.setObjectName("Primary")
        save_tasks.setCursor(Qt.CursorShape.PointingHandCursor)
        save_tasks.clicked.connect(self.save_task_bindings)
        self.save_tasks_button = save_tasks
        tasks_footer = QHBoxLayout()
        tasks_footer.addWidget(self.tasks_hint, 1)
        tasks_footer.addWidget(save_tasks)
        self.tasks_card.add_layout(tasks_footer)
        self.tasks_card.set_expanded(True, animated=False)

        # 顶部：Agent 配置与审计（通栏单独一行）--------------------------------
        self.agent_panel = Panel("Agent 配置与审计", "自动分析与决策留痕", self)
        self.agent_tabs = SegmentedControl(
            ["Agent 配置", "决策记录", "工具调用"],
            self.agent_panel,
        )
        # 标题与页签同排，启用开关放最右。
        self.agent_panel._header.insertWidget(1, self.agent_tabs)
        self.agent_enabled = ToggleSwitch(tokens, self.agent_panel)
        self.agent_enabled_label = QLabel("启用 Agent", self.agent_panel)
        self.agent_enabled_label.setObjectName("FieldLabel")
        self.agent_panel.add_header_action(self.agent_enabled_label)
        self.agent_panel.add_header_action(self.agent_enabled)

        self.agent_stack = QStackedWidget(self.agent_panel)

        # Agent 配置页：顶部一行参数，下方内联监控交易对。
        agent_page = QWidget(self.agent_stack)
        agent_layout = QVBoxLayout(agent_page)
        agent_layout.setContentsMargins(0, 0, 0, 0)
        agent_layout.setSpacing(10)
        self.agent_trade_mode = ComboBox(agent_page)
        self.agent_trade_mode.addItem("自动选择", AgentTradeMode.AUTO.value)
        self.agent_trade_mode.addItem("直接交易", AgentTradeMode.DIRECT.value)
        self.agent_trade_mode.addItem("网格交易", AgentTradeMode.GRID.value)
        self.agent_trade_mode.setToolTip("自动选择由 Agent 判断；指定模式后只允许创建该类型策略")
        self.agent_trade_mode.setFixedHeight(36)
        self.agent_interval = QDoubleSpinBox(agent_page)
        self.agent_interval.setRange(10, 86_400)
        self.agent_interval.setDecimals(0)
        self.agent_interval.setValue(300)
        self.agent_interval.setSuffix(" 秒")
        self.agent_interval.setFixedHeight(36)
        self.agent_max_tools = QSpinBox(agent_page)
        self.agent_max_tools.setRange(1, 50)
        self.agent_max_tools.setValue(8)
        self.agent_max_tools.setSuffix(" 次")
        self.agent_max_tools.setFixedHeight(36)

        save_agent = LoadingButton("保存 Agent 配置", agent_page)
        save_agent.setObjectName("Primary")
        save_agent.setCursor(Qt.CursorShape.PointingHandCursor)
        save_agent.clicked.connect(self.save_agent_config)
        self.save_agent_button = save_agent
        save_wrap = QWidget(agent_page)
        save_layout = QHBoxLayout(save_wrap)
        save_layout.setContentsMargins(0, 0, 0, 0)
        save_layout.addWidget(save_agent)
        save_layout.addStretch(1)

        grid = FieldGrid(columns=4, parent=agent_page)
        grid.add(Field("分析间隔", self.agent_interval, width=0, parent=agent_page))
        grid.add(Field("交易模式", self.agent_trade_mode, width=0, parent=agent_page))
        grid.add(Field("每次调用工具上限", self.agent_max_tools, width=0, parent=agent_page))
        grid.add(Field("", save_wrap, width=0, parent=agent_page))
        agent_layout.addWidget(grid)

        symbol_editor = QWidget(agent_page)
        symbol_layout = QVBoxLayout(symbol_editor)
        symbol_layout.setContentsMargins(0, 0, 0, 0)
        symbol_layout.setSpacing(6)
        self.agent_symbol_tags = TagInput(symbol_editor, empty_text="尚未选择交易对", max_height=62)
        self.agent_symbol_tags.setToolTip("Agent 每轮分析监控的交易对；修改后需保存配置")
        self.agent_symbol_tags.changed.connect(self._on_agent_symbols_changed)
        symbol_layout.addWidget(self.agent_symbol_tags)
        symbol_input = ComboBox(symbol_editor)
        symbol_input.setPlaceholderText("选择交易所已配置的币种")
        symbol_input.setMinimumWidth(180)
        symbol_input.setFixedHeight(36)
        add_symbol = QPushButton("添加", symbol_editor)
        add_symbol.setCursor(Qt.CursorShape.PointingHandCursor)
        add_symbol.clicked.connect(lambda: self._add_agent_symbol(symbol_input.currentText()))
        self.agent_symbol_input = symbol_input
        symbol_row = QHBoxLayout()
        symbol_row.setContentsMargins(0, 0, 0, 0)
        symbol_row.setSpacing(6)
        symbol_row.addWidget(symbol_input, 1)
        symbol_row.addWidget(add_symbol)
        symbol_layout.addLayout(symbol_row)
        agent_layout.addWidget(Field("监控交易对", symbol_editor, width=0, parent=agent_page))

        self.agent_hint = QLabel("", agent_page)
        self.agent_hint.setObjectName("Muted")
        self.agent_hint.setWordWrap(True)
        agent_layout.addWidget(self.agent_hint)
        agent_layout.addStretch(1)
        self.agent_stack.addWidget(agent_page)

        # 决策记录 / 工具调用页
        self.decisions = DataTable(
            [
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("交易对", resize=QHeaderView.ResizeMode.Fixed, width=110),
                Column("账户", resize=QHeaderView.ResizeMode.Fixed, width=170),
                Column("模型", resize=QHeaderView.ResizeMode.Fixed, width=170),
                Column("动作", resize=QHeaderView.ResizeMode.Fixed, width=90),
                Column("方向", resize=QHeaderView.ResizeMode.Fixed, width=70),
                Column("置信度", resize=QHeaderView.ResizeMode.Fixed, width=80),
                Column("策略"),
                Column("理由"),
            ],
            self,
            sortable=False,
        )
        self.decisions.set_empty_state("暂无决策记录", "Agent 运行后自动生成")
        self.agent_stack.addWidget(self.decisions)
        self.tools = DataTable(
            [
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("工具"),
                Column("状态", resize=QHeaderView.ResizeMode.Fixed, width=90),
                Column("参数"),
                Column("错误"),
            ],
            self,
            sortable=False,
        )
        self.tools.set_empty_state("暂无工具调用", "Agent 调用工具后自动生成")
        self.agent_stack.addWidget(self.tools)
        self.agent_tabs.changed.connect(self._switch_agent_tab)
        self.agent_panel.add_widget(self.agent_stack, 1)

        # 顶部 Agent 紧凑区，中段主从视图，底部全局配置。
        self.content.addWidget(self.agent_panel, 0)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(14)
        right.addWidget(self.config_card)
        right.addWidget(self.models_card, 1)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        body.addWidget(self.list_panel, 0)
        body.addLayout(right, 1)
        self.content.addLayout(body, 3)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(14)
        bottom.addWidget(self.tasks_card, 5)
        bottom.addWidget(self.token_card, 7)
        self.content.addLayout(bottom, 2)

        context.theme.add_listener(self._apply_theme)
        self._connect_dirty_signals()

    # ------------------------------------------------------------------ 数据
    def fetch_data(self, client: BackendApiClient) -> Any:
        """后台读取供应商、模型、任务绑定、Agent 配置与审计记录。

        Returns:
            含各块数据与请求发起时刻的字典；发起时刻用于丢弃保存前的过期响应。
        """
        started_ms = utc_now_ms()
        return {
            "status": client.agent_status(),
            "providers": client.ai_providers(),
            "models": client.ai_models(),
            "tasks": client.ai_tasks(),
            "agent": client.agent_config(),
            "decisions": client.agent_decisions(),
            "tools": client.agent_tool_calls(),
            "token_stats": client.ai_token_stats(),
            "exchanges": client.exchanges(),
            "fetched_at_ms": started_ms,
        }

    def apply_data(self, data: Any) -> None:
        """更新 AI 页面；未保存的编辑与过期响应都不会回填表单。

        页面由主窗口每 10 秒自动刷新一次：供应商配置、任务绑定与 Agent 配置
        各自保存，回填前必须确认用户没有未保存的修改，否则正在编辑的内容
        （含刚粘贴的 API Key）会被后台数据顶掉。
        """
        if not isinstance(data, dict):
            return
        fetched_at_ms = int(data.get("fetched_at_ms") or 0)
        # 保存前发起的请求可能带着旧数据回来，只更新只读区域，不回填表单。
        stale = 0 < fetched_at_ms < self._saved_at_ms
        if self._agent_exchange_id != self.context.exchange_id:
            self._agent_exchange_id = self.context.exchange_id
            self._agent_dirty = False
        exchanges = data.get("exchanges") if isinstance(data.get("exchanges"), list) else []
        exchange_items = [item for item in exchanges if isinstance(item, dict)]
        exchange = next(
            (
                item
                for item in exchange_items
                if int(item.get("exchange_id") or 0) == self.context.exchange_id
            ),
            next((item for item in exchange_items if item.get("is_default")), None),
        )
        if exchange is None and exchange_items:
            exchange = exchange_items[0]
        available = exchange.get("symbols") if exchange else []
        self._available_agent_symbols = (
            [str(item).strip().upper() for item in available if str(item).strip()]
            if isinstance(available, list)
            else []
        )
        self._sync_agent_symbol_input()
        status = data.get("status") if isinstance(data.get("status"), dict) else {}
        agent = data.get("agent") if isinstance(data.get("agent"), dict) else {}
        if agent and not stale and not self._agent_dirty:
            self._apply_agent_form(agent)
        if self._agent_dirty:
            self.agent_hint.setText(_AGENT_UNSAVED_HINT)
        elif status and status.get("configuration_error"):
            self.agent_hint.setText(str(status["configuration_error"]))
        providers = data.get("providers") if isinstance(data.get("providers"), list) else []
        self._providers = [item for item in providers if isinstance(item, dict)]
        models = data.get("models") if isinstance(data.get("models"), list) else []
        self._models = [item for item in models if isinstance(item, dict)]
        tasks = data.get("tasks") if isinstance(data.get("tasks"), list) else []
        self._tasks = [item for item in tasks if isinstance(item, dict)]
        self._sync_left_rows()
        previous = self._selected
        self._ensure_selection()
        self._render_config_header()
        if self._config_dirty:
            self.config_hint.setText(_CONFIG_UNSAVED_HINT)
        elif self._selected != previous or not stale:
            # 选中项变了必须回填，否则新供应商会顶着上一家的表单值。
            self._apply_config_form()
        self._token_stats = (
            data.get("token_stats") if isinstance(data.get("token_stats"), dict) else {}
        )
        self._render_models()
        self._render_token_stats(self.token_tabs.current)
        self._render_tasks(keep_selection=stale or self._tasks_dirty)
        self._render_tables(data)

    def _connect_dirty_signals(self) -> None:
        """把三张表单的可编辑控件接到各自的未保存标记上。"""
        for edit in (self.base_url, self.api_key):
            edit.textChanged.connect(self._mark_config_dirty)
        self.timeout.valueChanged.connect(self._mark_config_dirty)
        self.enabled.toggled.connect(self._mark_config_dirty)
        self.agent_enabled.toggled.connect(self._mark_agent_dirty)
        self.agent_interval.valueChanged.connect(self._mark_agent_dirty)
        self.agent_trade_mode.currentIndexChanged.connect(self._mark_agent_dirty)
        self.agent_max_tools.valueChanged.connect(self._mark_agent_dirty)
        for combo in self.task_combos.values():
            combo.currentIndexChanged.connect(self._mark_tasks_dirty)

    def _mark_config_dirty(self, *_args: Any) -> None:
        """标记供应商配置卡存在未保存修改。"""
        if self._applying:
            return
        self._config_dirty = True
        self.config_hint.setText(_CONFIG_UNSAVED_HINT)

    def _mark_tasks_dirty(self, *_args: Any) -> None:
        """标记任务绑定存在未保存的选择。"""
        if self._applying:
            return
        self._tasks_dirty = True
        self.tasks_hint.setText(_TASKS_UNSAVED_HINT)

    def _mark_agent_dirty(self, *_args: Any) -> None:
        """标记 Agent 配置存在未保存修改。"""
        if self._applying:
            return
        self._agent_dirty = True
        self.agent_hint.setText(_AGENT_UNSAVED_HINT)

    def _apply_agent_form(self, agent: dict[str, Any]) -> None:
        """把 Agent 配置写回表单；回填期间不触发未保存标记。"""
        self._applying = True
        try:
            self.agent_enabled.setChecked(bool(agent.get("enabled")))
            self.agent_interval.setValue(float(agent.get("interval_seconds", 300)))
            trade_mode = str(agent.get("trade_mode") or AgentTradeMode.AUTO.value).upper()
            self.agent_trade_mode.setCurrentIndex(
                max(0, self.agent_trade_mode.findData(trade_mode))
            )
            symbols = agent.get("symbols") if isinstance(agent.get("symbols"), list) else []
            self._set_agent_symbols(symbols)
            self.agent_max_tools.setValue(int(agent.get("max_tool_calls", 8)))
        finally:
            self._applying = False

    def _sync_agent_symbol_input(self) -> None:
        """按交易所可用币种重建选择器；列表未变化时不重建，避免打断正在进行的输入。"""
        if self._agent_symbol_items == self._available_agent_symbols:
            return
        self._agent_symbol_items = list(self._available_agent_symbols)
        self.agent_symbol_input.clear()
        self.agent_symbol_input.addItems(self._agent_symbol_items)
        self.agent_symbol_input.setEnabled(bool(self._agent_symbol_items))

    # -------------------------------------------------------------- 监控交易对
    def _set_agent_symbols(self, symbols: list[Any]) -> None:
        """回填 Agent 监控交易对，并标记已从交易所移除的旧配置。"""
        available = set(self._available_agent_symbols)
        values = self._agent_symbol_values(symbols)
        invalid = {symbol for symbol in values if available and symbol not in available}
        self.agent_symbol_tags.set_values(values, invalid=invalid)

    def _on_agent_symbols_changed(self) -> None:
        """胶囊增加或删除后标记待保存。"""
        self._mark_agent_dirty()
        self.agent_hint.setText("交易对已调整，保存配置后生效")

    def _add_agent_symbol(self, text: str) -> None:
        """添加一个监控交易对，忽略空值与重复项。"""
        symbol = text.strip().upper()
        if not symbol:
            self.agent_hint.setText("请选择要监控的交易对")
            return
        if symbol not in self._available_agent_symbols:
            self.agent_hint.setText("只能选择当前交易所币种管理中的交易对")
            return
        if not self.agent_symbol_tags.add_value(symbol):
            self.agent_hint.setText(f"{symbol} 已在监控列表中")
            self.agent_symbol_input.clear()
            return
        self._mark_agent_dirty()
        self.agent_symbol_input.clear()
        self.agent_symbol_input.setFocus()
        self.agent_hint.setText(f"已添加 {symbol}，保存配置后生效")

    def _agent_symbol_values(self, symbols: list[Any]) -> list[str]:
        """规范化交易对列表，保持顺序并去除重复项。"""
        result: list[str] = []
        seen: set[str] = set()
        for item in symbols:
            symbol = str(item).strip().upper()
            if symbol and symbol not in seen:
                seen.add(symbol)
                result.append(symbol)
        return result

    # -------------------------------------------------------------- 左侧列表
    def _sync_left_rows(self) -> None:
        """按供应商列表增量维护左侧列表项。"""
        keys = [str(item.get("provider_id")) for item in self._providers]
        for key in list(self._rows):
            if key not in keys:
                self._rows.pop(key).deleteLater()
        for provider in self._providers:
            key = str(provider.get("provider_id"))
            row = self._rows.get(key)
            if row is None:
                row = MasterListItem(key, key, self.list_panel)
                row.clicked.connect(self._select)
                self._list_layout.insertWidget(self._list_layout.count() - 1, row)
                self._rows[key] = row
            row.set_title(str(provider.get("name") or key))
            badge_text, badge_tone = _key_status(provider)
            row.set_status(badge_text, badge_tone)
            row.set_flag("")
            row.set_chips([f"{len(self._models_of(key))} 个模型"])
        # 新建的行默认可见，自动刷新后必须重新套用当前搜索词。
        self._filter_rows(self.search.text())

    def _filter_rows(self, text: str) -> None:
        """按关键词过滤左侧供应商列表。"""
        query = text.strip().lower()
        for key, row in self._rows.items():
            row.setVisible(not query or query in key.lower())

    def _ensure_selection(self) -> None:
        """保证选中供应商有效；切换选中项时配置卡恢复默认收起。"""
        if not self._providers:
            self._selected = ""
            self._config_dirty = False
            self._collapse_config()
            return
        keys = [str(item.get("provider_id")) for item in self._providers]
        if self._selected not in keys:
            self._selected = keys[0]
            # 选中项变了：上一家供应商的未保存修改不再有意义。
            self._config_dirty = False
            for key, row in self._rows.items():
                row.set_selected(key == self._selected)
            self._collapse_config()

    def _select(self, key: str) -> None:
        """切换选中的供应商。"""
        if key == self._selected:
            return
        self._selected = key
        # 用户主动切换：丢弃上一家供应商的未保存修改。
        self._config_dirty = False
        for other, row in self._rows.items():
            row.set_selected(other == key)
        self._collapse_config()
        self._render_config()
        self._render_models()

    def _collapse_config(self) -> None:
        """配置卡默认收起，需要时由用户展开编辑。"""
        self.config_card.set_expanded(False, animated=False)

    # -------------------------------------------------------------- 右侧渲染
    def _selected_provider(self) -> dict[str, Any] | None:
        """当前选中的供应商。"""
        for item in self._providers:
            if str(item.get("provider_id")) == self._selected:
                return item
        return None

    def _models_of(self, provider_id: str) -> list[dict[str, Any]]:
        """指定供应商下的模型。"""
        return [item for item in self._models if str(item.get("provider_id")) == provider_id]

    def _model_by_id(self, model_id: str) -> dict[str, Any] | None:
        """按 model_id 查找模型。"""
        for item in self._models:
            if str(item.get("model_id")) == model_id:
                return item
        return None

    def _render_config(self) -> None:
        """把选中供应商渲染到配置卡（只读信息 + 表单回填）。"""
        self._render_config_header()
        self._apply_config_form()

    def _render_config_header(self) -> None:
        """更新配置卡的只读信息：标题、密钥徽章、告警与占位提示。"""
        provider = self._selected_provider()
        if provider is None:
            self.config_card.set_title("供应商配置")
            self.config_badge.hide()
            self.config_summary.setText("")
            self.alert.hide()
            self.api_key.setPlaceholderText("请先创建供应商")
            self.delete_button.hide()
            return
        name = str(provider.get("name") or self._selected)
        self.config_card.set_title(f"{name} · 供应商配置")
        badge_text, badge_tone = _key_status(provider)
        self.config_badge.set_status(badge_text, badge_tone)
        self.config_badge.show()
        self.config_summary.setText(f"{len(self._models_of(self._selected))} 个模型")
        self.alert.setVisible(not provider.get("has_api_key"))
        hint = str(provider.get("api_key_hint") or "").strip()
        self.api_key.setPlaceholderText(
            f"已配置 {hint}，留空保持不变" if hint else "本地服务可留空"
        )
        self.delete_button.setVisible(True)

    def _apply_config_form(self) -> None:
        """把选中供应商的连接参数写回表单；回填期间不触发未保存标记。"""
        provider = self._selected_provider()
        self._applying = True
        try:
            if provider is None:
                self.base_url.clear()
                self.api_key.setText("")
                return
            self.base_url.setText(str(provider.get("base_url") or ""))
            self.timeout.setValue(float(provider.get("timeout_seconds") or 30.0))
            self.enabled.setChecked(bool(provider.get("enabled", True)))
            # 密钥只回填占位提示：粘贴的新 Key 在保存前不能被自动刷新清掉。
            self.api_key.setText("")
        finally:
            self._applying = False

    def _render_models(self) -> None:
        """渲染选中供应商下的模型卡片列表。"""
        models = self._models_of(self._selected)
        while self._model_rows.count():
            entry = self._model_rows.takeAt(0)
            widget = entry.widget() if entry is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._model_cards.clear()

        for item in models:
            model_id = str(item.get("model_id"))
            name_label = QLabel(str(item.get("model_name") or model_id))
            name_label.setObjectName("StructuredTitle")
            alias = str(item.get("display_name") or "--")
            alias_label = QLabel(f"展示名: {alias}")
            alias_label.setObjectName("Muted")

            status_text = _model_status(item)
            status_tone = (
                "success"
                if item.get("is_default") and item.get("enabled", True)
                else ("neutral" if item.get("enabled", True) else "warning")
            )
            status_badge = StatusBadge(status_text, status_tone)

            max_tokens = item.get("max_tokens")
            max_label = QLabel(f"{int(max_tokens):,}" if max_tokens else "--")
            temperature_label = QLabel(str(item.get("temperature") or "--"))
            tokens_label = QLabel(f"{self._model_tokens(item):,}")

            actions = InlineActionsCell(
                [
                    InlineAction("编辑", key=f"edit|{model_id}"),
                    InlineAction("查看日志", key=f"logs|{model_id}"),
                    InlineAction("测试", key=f"test|{model_id}"),
                    InlineAction(
                        "设为默认",
                        key=f"default|{model_id}",
                        enabled=not item.get("is_default"),
                    ),
                    InlineAction("删除", key=f"delete|{model_id}", tone="danger"),
                ]
            )
            actions.action_triggered.connect(self._on_model_action)

            card = StructuredRowCard(
                [name_label, alias_label],
                [status_badge],
                [
                    RowColumn("最大 Tokens", max_label),
                    RowColumn("采样温度", temperature_label),
                    RowColumn("累计 Tokens", tokens_label),
                ],
                actions,
                actions_width=260,
            )
            self._model_rows.addWidget(card)
            self._model_cards[model_id] = card
        self.models_empty.setVisible(not models)
        self.models_badge.set_status(f"{len(models)} 个模型", "neutral")
        self.models_card.set_title("模型列表")

    def _model_tokens(self, model: dict[str, Any]) -> int:
        """读取模型累计 Token。"""
        for item in self._token_stats.get("models", []):
            if str(item.get("model_id")) == str(model.get("model_id")):
                return int(item.get("total_tokens") or 0)
        return 0

    def _render_token_stats(self, _value: str) -> None:
        """渲染总计/模型、每日与每月 Token 统计。"""
        stats = self._token_stats if isinstance(self._token_stats, dict) else {}
        total = stats.get("total") if isinstance(stats.get("total"), dict) else {}
        self.token_summary.setText(
            f"累计 {int(total.get('total_tokens', 0)):,} Tokens · "
            f"输入 {int(total.get('prompt_tokens', 0)):,} · 输出 {int(total.get('completion_tokens', 0)):,}"
        )
        tab = self.token_tabs.current
        # 默认只展示当前周期（每天→当月，每月→今年），历史数据等查询条件上线后再放开；
        # 与 ai_logs 页一致：后端按 UTC strftime 归桶，这里也用 UTC 前缀匹配。
        now = datetime.now(UTC)
        if tab == "每天":
            prefix = f"{now:%Y-%m}"
            rows = [
                [
                    item.get("date"),
                    item.get("prompt_tokens"),
                    item.get("completion_tokens"),
                    item.get("total_tokens"),
                    item.get("calls"),
                ]
                for item in stats.get("daily", [])
                if str(item.get("date") or "").startswith(prefix)
            ]
        elif tab == "每月":
            prefix = f"{now:%Y}"
            rows = [
                [
                    item.get("month"),
                    item.get("prompt_tokens"),
                    item.get("completion_tokens"),
                    item.get("total_tokens"),
                    item.get("calls"),
                ]
                for item in stats.get("monthly", [])
                if str(item.get("month") or "").startswith(prefix)
            ]
        else:
            models = [
                [
                    str(
                        next(
                            (
                                model.get("label") or model.get("model_name")
                                for model in self._models
                                if str(model.get("model_id")) == str(stat.get("model_id"))
                            ),
                            stat.get("model") or "历史未关联模型",
                        )
                    ),
                    stat.get("prompt_tokens"),
                    stat.get("completion_tokens"),
                    stat.get("total_tokens"),
                    stat.get("calls"),
                ]
                for stat in stats.get("models", [])
            ]
            models.append(
                [
                    "总计",
                    total.get("prompt_tokens", 0),
                    total.get("completion_tokens", 0),
                    total.get("total_tokens", 0),
                    total.get("calls", 0),
                ]
            )
            rows = models
        self.token_table.set_rows(rows)
        self.token_table.set_empty_state("暂无 Token 消耗", "Agent 调用模型后自动统计")

    def _render_tasks(self, *, keep_selection: bool = False) -> None:
        """渲染任务与模型的绑定关系。

        Args:
            keep_selection: 为 ``True`` 时只更新徽章，保留用户未保存的下拉选择
                与比较基线；自动刷新或保存前的迟到响应不得冲掉未保存的选择。

        Note:
            任务绑定卡片与页面自动刷新同频。绑定数据与可选模型都未变化时
            跳过重建，避免刷新冲掉尚未保存的选择。
        """
        bindings: dict[str, str] = {}
        for item in self._tasks:
            code = str(item.get("task"))
            model_id = item.get("model_id")
            bindings[code] = str(model_id) if model_id else ""
        bound = sum(1 for value in bindings.values() if value)
        self.tasks_badge.set_status(f"{bound}/{len(self.task_combos)} 已绑定", "neutral")
        if keep_selection:
            return
        self._task_bindings = bindings
        usable_models = [
            model
            for model in self._models
            if model.get("enabled", True) and model.get("provider_enabled", True)
        ]
        signature: tuple[Any, ...] = (
            tuple(sorted(bindings.items())),
            tuple(str(model.get("model_id")) for model in usable_models),
        )
        if signature == self._task_signature:
            return
        self._task_signature = signature
        for code, combo in self.task_combos.items():
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("跟随默认模型", "")
            for model in usable_models:
                label = str(model.get("label") or model.get("model_name") or "")
                provider_name = str(model.get("provider_name") or "")
                text = f"{label} · {provider_name}" if provider_name else label
                combo.addItem(text, str(model.get("model_id")))
            current = self._task_bindings.get(code, "")
            index = combo.findData(current)
            combo.setCurrentIndex(index if index >= 0 else 0)
            combo.blockSignals(False)

    def _render_tables(self, data: dict[str, Any]) -> None:
        """渲染决策记录与工具调用表。"""
        decisions = data.get("decisions") if isinstance(data.get("decisions"), list) else []
        self.decisions.set_rows(
            [
                [
                    time_text(item.get("created_at_ms")),
                    item.get("symbol"),
                    item.get("account_label") or "--",
                    self._decision_model_text(item),
                    code_label(AGENT_ACTION, item.get("action")),
                    code_label(DIRECTION, item.get("direction")),
                    item.get("confidence"),
                    item.get("strategy_id") or "",
                    str(item.get("reason", ""))[:120],
                ]
                for item in decisions
                if isinstance(item, dict)
            ]
        )
        tools = data.get("tools") if isinstance(data.get("tools"), list) else []
        self.tools.set_rows(
            [
                [
                    time_text(item.get("created_at_ms")),
                    item.get("tool_name"),
                    code_label(TOOL_STATUS, item.get("status")),
                    str(item.get("arguments", ""))[:100],
                    str(item.get("error", ""))[:100],
                ]
                for item in tools
                if isinstance(item, dict)
            ]
        )

    def _decision_model_text(self, item: dict[str, Any]) -> str:
        """决策记录的模型展示名：优先按模型 ID 取当前配置的名称。

        Args:
            item: 单条决策记录。

        Returns:
            模型展示名；历史记录没有模型信息时返回占位符。
        """
        model_id = str(item.get("model_id") or "")
        if model_id:
            model = self._model_by_id(model_id)
            if model is not None:
                return str(
                    model.get("label")
                    or model.get("display_name")
                    or model.get("model_name")
                    or model_id
                )
        return str(item.get("model") or "--")

    # ------------------------------------------------------------------ 操作
    def add_provider(self) -> None:
        """新增供应商。"""
        dialog = AIProviderDialog(self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        result = self.context.call("save_ai_provider", dialog.payload())
        if not isinstance(result, dict):
            error(self, "保存失败", self.context.last_error_exc or self.context.last_error)
            return
        show_toast(self, "供应商已保存", self.context.theme.tokens, level="success")
        self.refresh()

    def delete_provider(self) -> None:
        """删除当前选中的供应商。"""
        provider = self._selected_provider()
        if provider is None:
            return
        name = str(provider.get("name") or self._selected)
        if not confirm(
            self,
            "删除供应商",
            f"将删除 {name} 及其下属模型与任务绑定，确认？",
            danger=True,
        ):
            return
        result = self.context.call("delete_ai_provider", self._selected)
        if not isinstance(result, dict):
            error(self, "删除失败", self.context.last_error_exc or self.context.last_error)
            return
        show_toast(self, "供应商已删除", self.context.theme.tokens, level="success")
        self.refresh()

    def save_config(self) -> None:
        """保存供应商连接参数。"""
        provider = self._selected_provider()
        if provider is None:
            return
        payload: dict[str, Any] = {
            "provider_id": self._selected,
            "name": provider.get("name"),
            # 协议类型由系统固定为 OpenAI 兼容，历史值不再生效。
            "provider_type": "openai_compatible",
            "base_url": self.base_url.text().strip(),
            "timeout_seconds": self.timeout.value(),
            "enabled": self.enabled.isChecked(),
            "extra": _extra_of(provider),
        }
        api_key = self.api_key.text().strip()
        if api_key:
            payload["api_key"] = api_key
        provider_id = self._selected
        self.save_config_button.set_loading(True, "保存中...")

        def done(result: Any) -> None:
            self.save_config_button.set_loading(False)
            if not isinstance(result, dict):
                error(self, "保存失败", "后台未返回有效的供应商数据")
                return
            self._config_dirty = False
            self._saved_at_ms = utc_now_ms()
            self.config_hint.setText("已保存，正在刷新…")
            show_toast(self, "供应商配置已保存", self.context.theme.tokens, level="success")
            self._collapse_config()
            self.refresh()

        def failed(message: str) -> None:
            self.save_config_button.set_loading(False)
            error(self, "保存失败", message)

        self.context.fetch_async(
            lambda client: client.update_ai_provider(provider_id, payload), done, failed
        )

    def add_model(self) -> None:
        """为当前供应商新增模型。"""
        provider = self._selected_provider()
        if provider is None:
            return
        dialog = AIModelDialog(
            self,
            provider_id=self._selected,
            provider_name=str(provider.get("name") or ""),
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        result = self.context.call("save_ai_model", dialog.payload())
        if not isinstance(result, dict):
            error(self, "保存失败", self.context.last_error_exc or self.context.last_error)
            return
        show_toast(self, "模型已保存", self.context.theme.tokens, level="success")
        self.refresh()

    def edit_model(self, model_id: str) -> None:
        """编辑指定模型。"""
        model = self._model_by_id(model_id)
        if model is None:
            return
        provider = self._selected_provider()
        dialog = AIModelDialog(
            self,
            provider_id=str(model.get("provider_id") or self._selected),
            provider_name=str(provider.get("name") or "") if provider else "",
            model=model,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        result = self.context.call("update_ai_model", model_id, dialog.payload())
        if not isinstance(result, dict):
            error(self, "保存失败", self.context.last_error_exc or self.context.last_error)
            return
        show_toast(self, "模型已保存", self.context.theme.tokens, level="success")
        self.refresh()

    def set_default_model(self, model_id: str) -> None:
        """把指定模型设为默认模型。"""
        result = self.context.call("set_default_ai_model", model_id)
        if not isinstance(result, dict):
            error(self, "设置失败", self.context.last_error_exc or self.context.last_error)
            return
        show_toast(self, "默认模型已更新", self.context.theme.tokens, level="success")
        self.refresh()

    def delete_model(self, model_id: str) -> None:
        """删除指定模型。"""
        model = self._model_by_id(model_id)
        if model is None:
            return
        name = str(model.get("label") or model.get("model_name") or model_id)
        if not confirm(
            self,
            "删除模型",
            f"将删除模型 {name}，绑定到它的任务会回退到默认模型。确认？",
            danger=True,
        ):
            return
        result = self.context.call("delete_ai_model", model_id)
        if not isinstance(result, dict):
            error(self, "删除失败", self.context.last_error_exc or self.context.last_error)
            return
        show_toast(self, "模型已删除", self.context.theme.tokens, level="success")
        self.refresh()

    def test_model(self, model_id: str) -> None:
        """对单个模型发一次最小请求，结果在页面上方中间提示。

        真实请求可能耗时数秒，走后台线程避免阻塞界面；
        输入框里未保存的修改不参与测试，测试的是已保存的供应商 + 模型组合。
        """
        model = self._model_by_id(model_id)
        if model is None:
            return
        # 提示里优先用展示名称，与模型列表保持一致，避免出现原始 model_name。
        name = str(
            model.get("label") or model.get("display_name") or model.get("model_name") or model_id
        )

        def done(result: Any) -> None:
            payload = result if isinstance(result, dict) else {}
            ok = bool(payload.get("ok"))
            message = str(payload.get("message") or ("测试通过" if ok else "测试失败"))
            show_toast(
                self,
                f"{name}：{message}",
                self.context.theme.tokens,
                level="success" if ok else "error",
            )

        def failed(message: str) -> None:
            show_toast(self, f"{name}：{message}", self.context.theme.tokens, level="error")

        self.context.fetch_async(lambda client: client.test_ai_model(model_id), done, failed)

    def _on_model_action(self, key: str) -> None:
        """处理模型表格的行内动作。"""
        action, _, model_id = key.partition("|")
        if action == "edit":
            self.edit_model(model_id)
        elif action == "logs":
            self.view_model_logs(model_id)
        elif action == "test":
            self.test_model(model_id)
        elif action == "default":
            self.set_default_model(model_id)
        elif action == "delete":
            self.delete_model(model_id)

    def view_model_logs(self, model_id: str) -> None:
        """后台读取并展示模型调用日志。"""
        model = self._model_by_id(model_id)
        if model is None:
            return

        def done(logs: Any) -> None:
            AIModelLogsDialog(self, model, logs if isinstance(logs, list) else []).exec()

        def failed(message: str) -> None:
            error(self, "日志加载失败", message)

        self.context.fetch_async(lambda client: client.ai_model_logs(model_id), done, failed)

    def save_task_bindings(self) -> None:
        """保存任务与模型的绑定关系。"""
        changes: list[tuple[str, str | None]] = []
        for code, combo in self.task_combos.items():
            model_id = str(combo.currentData() or "")
            if model_id == self._task_bindings.get(code, ""):
                continue
            changes.append((code, model_id or None))
        if not changes:
            # 选择已回到基线：没有待保存内容，恢复自动刷新回填。
            self._tasks_dirty = False
            self.tasks_hint.setText("绑定没有变化。")
            return
        self.save_tasks_button.set_loading(True, "保存中...")

        def fetch(client: BackendApiClient) -> int:
            for code, model_id in changes:
                client.bind_ai_task(code, model_id)
            return len(changes)

        def done(_count: Any) -> None:
            self.save_tasks_button.set_loading(False)
            self._tasks_dirty = False
            self._saved_at_ms = utc_now_ms()
            self.tasks_hint.setText("已保存，正在刷新…")
            show_toast(self, "任务绑定已保存", self.context.theme.tokens, level="success")
            self.refresh()

        def failed(message: str) -> None:
            self.save_tasks_button.set_loading(False)
            error(self, "保存失败", message)

        self.context.fetch_async(fetch, done, failed)

    def test_provider(self) -> None:
        """对当前供应商下的所有模型逐一发最小请求，结果在页面上方中间提示。

        只看 Agent 配置状态会误报“连通正常”（Agent 可能未重载或网关凭据
        已失效），因此和单模型测试走同一套真实请求，只是跑全部模型。
        """
        provider = self._selected_provider()
        if provider is None:
            return
        provider_id = str(provider.get("provider_id") or self._selected)
        name = str(provider.get("name") or provider_id)
        self.test_button.set_loading(True, "测试中...")
        self.config_hint.setText("正在逐个测试模型…")

        def done(result: Any) -> None:
            self.test_button.set_loading(False)
            payload = result if isinstance(result, dict) else {}
            ok = bool(payload.get("ok"))
            message = str(payload.get("message") or ("测试通过" if ok else "测试失败"))
            self.config_hint.setText(message)
            show_toast(
                self,
                f"{name}：{message}",
                self.context.theme.tokens,
                level="success" if ok else "error",
            )

        def failed(message: str) -> None:
            self.test_button.set_loading(False)
            self.config_hint.setText(message)
            show_toast(self, f"{name}：{message}", self.context.theme.tokens, level="error")

        self.context.fetch_async(lambda client: client.test_ai_provider(provider_id), done, failed)

    def save_agent_config(self) -> None:
        """保存 Agent 配置。"""
        symbols = self._agent_symbol_values(self.agent_symbol_tags.values())
        removed = [symbol for symbol in symbols if symbol not in self._available_agent_symbols]
        if removed:
            self.agent_hint.setText(f"请先删除已移除的币种：{'、'.join(removed)}")
            return
        payload = {
            "enabled": self.agent_enabled.isChecked(),
            "interval_seconds": self.agent_interval.value(),
            "symbols": symbols,
            "max_tool_calls": self.agent_max_tools.value(),
            "trade_mode": self.agent_trade_mode.currentData(),
        }
        self.save_agent_button.set_loading(True, "保存中...")

        def done(result: Any) -> None:
            self.save_agent_button.set_loading(False)
            if not isinstance(result, dict):
                error(self, "保存失败", "后台未返回有效的 Agent 配置")
                return
            self._agent_dirty = False
            self._saved_at_ms = utc_now_ms()
            self.agent_hint.setText("已保存，正在刷新…")
            show_toast(self, "Agent 配置已保存", self.context.theme.tokens, level="success")
            self.refresh()

        def failed(message: str) -> None:
            self.save_agent_button.set_loading(False)
            error(self, "保存失败", message)

        self.context.fetch_async(lambda client: client.update_agent_config(payload), done, failed)

    def run_agent(self) -> None:
        """手动触发 Agent；模型分析耗时较长，走后台并显示加载态。"""
        self.run_button.set_loading(True, "分析中...")

        def done(result: Any) -> None:
            self.run_button.set_loading(False)
            if not isinstance(result, dict):
                self.agent_hint.setText("后台未返回有效的运行结果")
                return
            show_toast(
                self,
                f"Agent 已运行：{result.get('status')}",
                self.context.theme.tokens,
                level="success",
            )
            self.refresh()

        def failed(message: str) -> None:
            self.run_button.set_loading(False)
            self.agent_hint.setText(message or "运行失败")

        self.context.fetch_async(lambda client: client.run_agent(), done, failed)

    def _switch_agent_tab(self, value: str) -> None:
        """切换 Agent 面板的页签。"""
        index = {"Agent 配置": 0, "决策记录": 1, "工具调用": 2}.get(value, 0)
        self.agent_stack.setCurrentIndex(index)

    def _copy_api_key(self) -> None:
        """复制输入框中的 API Key。"""
        text = self.api_key.text().strip()
        if text:
            QGuiApplication.clipboard().setText(text)

    def _toggle_key_visible(self, visible: bool) -> None:
        """切换 API Key 的显隐。"""
        self.api_key.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self.key_toggle.setText("隐藏" if visible else "显示")

    def _refresh_with_loading(self) -> None:
        """刷新期间按钮与模型区遮罩同时进入加载态。"""
        self.refresh_button.set_loading(True)
        self.overlay.show_overlay("正在刷新模型配置…")
        self.refresh()

    def _finish_refresh_loading(self) -> None:
        """结束刷新加载态。"""
        self.refresh_button.set_loading(False)
        self.overlay.hide_overlay()

    def _on_data(self, data: Any) -> None:
        """数据回来后结束加载态。"""
        self._finish_refresh_loading()
        super()._on_data(data)

    def _on_error(self, message: str) -> None:
        """失败也要结束加载态，避免遮罩卡住。"""
        self._finish_refresh_loading()
        super()._on_error(message)

    def _apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后刷新自绘开关。"""
        self.agent_enabled.set_tokens(tokens)


__all__ = ["AiPage"]
