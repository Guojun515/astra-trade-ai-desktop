"""Agent 配置页面：运行与绑定、提示词与 Skill 与工具/MCP 扩展容器。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.common.domain.agent import AgentTradeMode
from astra_trade.common.utils.symbols import DEFAULT_EXCHANGE_SYMBOLS
from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.api.chat_api import ChatApiClient
from astra_trade.desktop.components.common.alert_banner import AlertBanner
from astra_trade.desktop.components.common.combo import ComboBox
from astra_trade.desktop.components.common.confirm_dialog import error
from astra_trade.desktop.components.common.forms import Field, FieldGrid, ToggleSwitch
from astra_trade.desktop.components.common.loading import LoadingButton
from astra_trade.desktop.components.common.master_list import MasterListItem
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.segmented_control import SegmentedControl
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.tag_input import TagInput
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.components.common.underline_tabs import UnderlineTabs
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.views.base import BasePage
from astra_trade.desktop.views.config.agent_config.agent_sentiment_tab import AgentSentimentTab
from astra_trade.desktop.views.config.agent_config.memory_dialog import (
    MEMORY_CATEGORY_LABELS,
    MemoryEditorDialog,
)

_TAB_NAMES = ("运行与绑定", "提示词与 Skill", "工具与 MCP", "舆情与数据源")


_AGENT_PROMPTS: tuple[tuple[str, str, str, str, str, str], ...] = ()
_TRADE_MODES = (
    (AgentTradeMode.AUTO.value, "自动选择"),
    (AgentTradeMode.DIRECT.value, "直接交易"),
    (AgentTradeMode.GRID.value, "网格交易"),
)
_MCP_TRANSPORT_LABELS = {
    "stdio": "本地命令（stdio）",
    "streamable_http": "远程 HTTP（Streamable）",
}

_BUILTIN_TOOLS = (
    ("get_market_data", "读取实时行情快照", "只读"),
    ("get_kline", "读取 K 线历史", "只读"),
    ("get_position", "读取当前持仓", "只读"),
    ("get_account_info", "读取账户权益与保证金", "只读"),
    ("get_derivatives_sentiment", "读取 HTX 衍生品情绪指标", "只读"),
    ("create_strategy", "创建交易策略（受风控约束）", "写操作"),
    ("update_strategy", "调整运行中策略参数", "写操作"),
    ("close_position", "请求平仓或提前止损", "写操作"),
)


def _http_error_detail(exc: Exception) -> str:
    """尽量从 ``httpx.HTTPStatusError`` 响应体提取后端 JSON ``detail`` 信息。"""
    response = getattr(exc, "response", None)
    if response is not None:
        try:
            body = response.json()
            if isinstance(body, dict) and body.get("detail"):
                return str(body["detail"])
        except Exception:
            pass
    return str(exc)


class AgentConfigPage(BasePage):
    """Agent 底层能力配置：调度参数、任务模型绑定、Skill 模板与 MCP 工具。"""

    account_scoped = False

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建 Agent 配置页面。"""
        super().__init__(
            "Agent 配置",
            "管理调度参数、任务模型绑定、提示词与 Skill 及 MCP 工具。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._agent_config: dict[str, Any] = {}
        self._setup_config: dict[str, Any] = {}
        self._tasks: list[dict[str, Any]] = []
        self._models: list[dict[str, Any]] = []
        self._task_combos: dict[str, ComboBox] = {}
        self._prompt_items: dict[str, MasterListItem] = {}
        self._available_symbols: list[str] = []
        self._symbol_combo_items: list[str] | None = None
        self._applying = False
        self._agent_dirty = False
        self._tasks_dirty = False

        # 页头仅保留刷新：自动调度开关归位至「调度参数配置」卡片内 ----------------
        refresh = LoadingButton("刷新", self, color=tokens.muted)
        refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh.setIcon(make_icon("refresh", tokens.muted, size=15))
        refresh.setIconSize(QSize(15, 15))
        refresh.clicked.connect(self._refresh_with_loading)
        self.register_refresh_button(refresh)
        self.add_header_action(refresh)

        self.tabs = UnderlineTabs(list(_TAB_NAMES), self)
        self.tabs.changed.connect(self._switch_tab)
        self.content.addWidget(self.tabs)

        self.stack = QStackedWidget(self)
        self.content.addWidget(self.stack, 1)

        self._build_runtime_tab()
        self._build_skill_tab()
        self._build_mcp_tab()
        self._build_sentiment_tab()
        self._sync_stack_size_policies(0)

    def _build_runtime_tab(self) -> None:
        """构建页签 1：运行与绑定（调度参数 + 任务模型绑定）。"""
        tab = QWidget(self.stack)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(14)

        # 上卡：调度参数配置
        self.schedule_panel = Panel(
            "调度参数配置",
            "控制自动分析开关、间隔、交易模式与监控币种",
            tab,
        )
        auto_tip = (
            "控制 Agent 后台定时自动分析循环（修改后点击「保存调度配置」生效）；"
            "关闭时仍可在「AI Agent」页手动点击「立即分析」"
        )
        toggle_wrap = QWidget(self.schedule_panel)
        toggle_layout = QHBoxLayout(toggle_wrap)
        toggle_layout.setContentsMargins(0, 0, 0, 0)
        toggle_layout.setSpacing(8)
        auto_lbl = QLabel("自动调度", toggle_wrap)
        auto_lbl.setObjectName("Muted")
        auto_lbl.setToolTip(auto_tip)
        self.enabled_toggle = ToggleSwitch(self.context.theme.tokens, toggle_wrap)
        self.enabled_toggle.setToolTip(auto_tip)
        self.enabled_toggle.toggled.connect(self._mark_agent_dirty)
        toggle_layout.addWidget(auto_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        toggle_layout.addWidget(self.enabled_toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        self.schedule_panel.add_header_action(toggle_wrap)

        grid = FieldGrid(columns=3, parent=self.schedule_panel)
        self.interval_seconds = QSpinBox(self.schedule_panel)
        self.interval_seconds.setRange(10, 86400)
        self.interval_seconds.setValue(300)
        self.interval_seconds.setSuffix(" 秒")
        self.interval_seconds.setFixedHeight(36)
        self.trade_mode = ComboBox(self.schedule_panel)
        self.trade_mode.setFixedHeight(36)
        for code, label in _TRADE_MODES:
            self.trade_mode.addItem(label, code)
        self.max_tool_calls = QSpinBox(self.schedule_panel)
        self.max_tool_calls.setRange(1, 50)
        self.max_tool_calls.setValue(8)
        self.max_tool_calls.setSuffix(" 次")
        self.max_tool_calls.setFixedHeight(36)
        grid.add(Field("分析间隔", self.interval_seconds, width=0, parent=self.schedule_panel))
        grid.add(Field("交易模式", self.trade_mode, width=0, parent=self.schedule_panel))
        grid.add(
            Field("每次调用工具上限", self.max_tool_calls, width=0, parent=self.schedule_panel)
        )
        self.schedule_panel.add_widget(grid)

        symbol_editor = QWidget(self.schedule_panel)
        symbol_layout = QVBoxLayout(symbol_editor)
        symbol_layout.setContentsMargins(0, 0, 0, 0)
        symbol_layout.setSpacing(6)
        self.symbols_input = TagInput(
            symbol_editor,
            empty_text="尚未选择监控交易对，请从下方添加",
            max_height=68,
        )
        self.symbols_input.setToolTip("Agent 每轮分析监控的交易对；点击胶囊可移除，保存配置后生效")
        symbol_layout.addWidget(self.symbols_input)

        symbol_row = QHBoxLayout()
        symbol_row.setContentsMargins(0, 0, 0, 0)
        symbol_row.setSpacing(8)
        self.symbol_combo = ComboBox(symbol_editor)
        self.symbol_combo.setMinimumWidth(200)
        self.symbol_combo.setFixedHeight(36)
        self.add_symbol_btn = QPushButton("添加", symbol_editor)
        self.add_symbol_btn.setFixedHeight(36)
        self.add_symbol_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_symbol_btn.clicked.connect(self._add_symbol)
        self.add_all_symbols_btn = QPushButton("全部添加", symbol_editor)
        self.add_all_symbols_btn.setObjectName("Ghost")
        self.add_all_symbols_btn.setFixedHeight(36)
        self.add_all_symbols_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_all_symbols_btn.clicked.connect(self._add_all_symbols)
        symbol_row.addWidget(self.symbol_combo, 1)
        symbol_row.addWidget(self.add_symbol_btn)
        symbol_row.addWidget(self.add_all_symbols_btn)
        symbol_layout.addLayout(symbol_row)
        self.schedule_panel.add_widget(
            Field("监控交易对", symbol_editor, width=0, parent=self.schedule_panel)
        )

        sched_footer = QHBoxLayout()
        sched_footer.setContentsMargins(0, 0, 0, 0)
        self.schedule_hint = QLabel("修改后点击保存立即生效", self.schedule_panel)
        self.schedule_hint.setObjectName("Muted")
        sched_footer.addWidget(self.schedule_hint, 1)
        self.save_sched_btn = LoadingButton(
            "保存调度配置", self.schedule_panel, color=self.context.theme.tokens.on_accent
        )
        self.save_sched_btn.setObjectName("Primary")
        self.save_sched_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_sched_btn.clicked.connect(self.save_agent_config)
        sched_footer.addWidget(self.save_sched_btn)
        self.schedule_panel.add_layout(sched_footer)
        layout.addWidget(self.schedule_panel)

        # 中卡：机会发现与扫盘配置（控制规则扫描模式、日内/波段/中长线周期与硬闸门门槛）
        self.setup_panel = Panel(
            "机会发现与扫盘配置",
            "控制确定性形态扫描模式与扫盘周期预设；记录与 12 项闸门明细在「交易 → 机会信号」查看",
            tab,
        )
        setup_grid = FieldGrid(columns=3, parent=self.setup_panel)
        self.setup_mode_combo = ComboBox(self.setup_panel)
        self.setup_mode_combo.setFixedHeight(36)
        self.setup_mode_combo.addItem("影子观察 (shadow)", "shadow")
        self.setup_mode_combo.addItem("实盘复核 (live)", "live")
        self.setup_mode_combo.addItem("关闭 (off)", "off")
        setup_grid.add(
            Field("机会引擎模式", self.setup_mode_combo, width=0, parent=self.setup_panel)
        )

        self.setup_profile_combo = ComboBox(self.setup_panel)
        self.setup_profile_combo.setFixedHeight(36)
        self.setup_profile_combo.addItem("波段 (1d/4h/1h)", "swing")
        self.setup_profile_combo.addItem("日内 (4h/1h/15m)", "intraday")
        self.setup_profile_combo.addItem("中长线 (1w/1d/4h)", "position")
        setup_grid.add(
            Field("扫盘周期预设", self.setup_profile_combo, width=0, parent=self.setup_panel)
        )

        self.setup_min_score = QSpinBox(self.setup_panel)
        self.setup_min_score.setRange(0, 100)
        self.setup_min_score.setValue(60)
        self.setup_min_score.setFixedHeight(36)
        setup_grid.add(
            Field("最低准入评分", self.setup_min_score, width=0, parent=self.setup_panel)
        )

        self.setup_min_rr = QDoubleSpinBox(self.setup_panel)
        self.setup_min_rr.setRange(1.0, 10.0)
        self.setup_min_rr.setSingleStep(0.1)
        self.setup_min_rr.setValue(2.0)
        self.setup_min_rr.setFixedHeight(36)
        setup_grid.add(Field("最低扣费净 RR", self.setup_min_rr, width=0, parent=self.setup_panel))

        self.setup_max_same_dir = QSpinBox(self.setup_panel)
        self.setup_max_same_dir.setRange(1, 10)
        self.setup_max_same_dir.setValue(2)
        self.setup_max_same_dir.setFixedHeight(36)
        setup_grid.add(
            Field("同向并发上限", self.setup_max_same_dir, width=0, parent=self.setup_panel)
        )

        self.setup_min_headroom_r = QDoubleSpinBox(self.setup_panel)
        self.setup_min_headroom_r.setRange(0.5, 5.0)
        self.setup_min_headroom_r.setDecimals(2)
        self.setup_min_headroom_r.setSingleStep(0.1)
        self.setup_min_headroom_r.setValue(1.5)
        self.setup_min_headroom_r.setSuffix(" R")
        self.setup_min_headroom_r.setFixedHeight(36)
        setup_grid.add(
            Field("前方结构空间 (G6)", self.setup_min_headroom_r, width=0, parent=self.setup_panel)
        )
        self.setup_panel.add_widget(setup_grid)

        setup_footer = QHBoxLayout()
        setup_footer.setContentsMargins(0, 0, 0, 0)
        self.setup_hint = QLabel(
            "默认波段影子模式（仅记录信号，禁止旧链路追单开仓）", self.setup_panel
        )
        self.setup_hint.setObjectName("Muted")
        setup_footer.addWidget(self.setup_hint, 1)
        self.save_setup_btn = LoadingButton(
            "保存扫盘配置", self.setup_panel, color=self.context.theme.tokens.on_accent
        )
        self.save_setup_btn.setObjectName("Primary")
        self.save_setup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_setup_btn.clicked.connect(self.save_setup_config)
        setup_footer.addWidget(self.save_setup_btn)
        self.setup_panel.add_layout(setup_footer)
        layout.addWidget(self.setup_panel)

        # 下卡：任务模型绑定
        self.tasks_panel = Panel(
            "任务模型绑定",
            "为不同 Agent 阶段分配对应大模型，留空则回退全局默认模型",
            tab,
        )
        self.no_model_banner = AlertBanner(
            "尚未配置可用模型，请先前往「模型配置」添加供应商与模型。",
            "warning",
            self.tasks_panel,
        )
        self.no_model_banner.hide()
        self.tasks_panel.add_widget(self.no_model_banner)

        self._tasks_rows_layout = QVBoxLayout()
        self._tasks_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._tasks_rows_layout.setSpacing(10)
        self.tasks_panel.add_layout(self._tasks_rows_layout)

        tasks_footer = QHBoxLayout()
        tasks_footer.setContentsMargins(0, 4, 0, 0)
        tasks_footer.setSpacing(12)
        self.tasks_hint = QLabel("绑定变更保存后对下次 Agent 运行生效", self.tasks_panel)
        self.tasks_hint.setObjectName("Muted")
        tasks_footer.addWidget(self.tasks_hint, 1)
        goto_llm = QPushButton("管理模型供应商 →", self.tasks_panel)
        goto_llm.setObjectName("LinkButton")
        goto_llm.setCursor(Qt.CursorShape.PointingHandCursor)
        goto_llm.clicked.connect(lambda: self.navigation_requested.emit("llm"))
        self.save_tasks_btn = LoadingButton(
            "保存绑定", self.tasks_panel, color=self.context.theme.tokens.on_accent
        )
        self.save_tasks_btn.setObjectName("Primary")
        self.save_tasks_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_tasks_btn.clicked.connect(self.save_task_bindings)
        tasks_footer.addWidget(goto_llm)
        tasks_footer.addWidget(self.save_tasks_btn)
        self.tasks_panel.add_layout(tasks_footer)
        layout.addWidget(self.tasks_panel)

        # 对话设置（低频全局项：权限档位直接在对话顶栏切换，默认询问）
        self.chat_settings_panel = Panel(
            "对话设置",
            "管理预算、频率上限、数据保留天数与隐私脱敏（权限档位可在对话顶栏直接切换）",
            tab,
        )
        chat_grid = FieldGrid(columns=3, parent=self.chat_settings_panel)
        self.chat_max_tool_calls = QSpinBox(self.chat_settings_panel)
        self.chat_max_tool_calls.setRange(0, 2_147_483_647)
        self.chat_max_tool_calls.setSpecialValueText("0（不限制）")
        self.chat_max_tool_calls.setValue(12)
        self.chat_max_tool_calls.setSuffix(" 次")
        self.chat_max_tool_calls.setToolTip("每轮允许的最大工具调用次数，0 表示不限制")
        self.chat_max_tool_calls.setFixedHeight(36)
        self.chat_max_l3_hour = QSpinBox(self.chat_settings_panel)
        self.chat_max_l3_hour.setRange(0, 2_147_483_647)
        self.chat_max_l3_hour.setSpecialValueText("0（不限制）")
        self.chat_max_l3_hour.setValue(10)
        self.chat_max_l3_hour.setSuffix(" 次/时")
        self.chat_max_l3_hour.setToolTip("单会话每小时 L3 提案上限，0 表示不限制")
        self.chat_max_l3_hour.setFixedHeight(36)
        self.chat_daily_tokens = QSpinBox(self.chat_settings_panel)
        self.chat_daily_tokens.setRange(0, 2_147_483_647)
        self.chat_daily_tokens.setSpecialValueText("0（不限制）")
        self.chat_daily_tokens.setSingleStep(10_000)
        self.chat_daily_tokens.setValue(0)
        self.chat_daily_tokens.setToolTip("每日 Token 预算上限，0 表示不限制")
        self.chat_daily_tokens.setFixedHeight(36)
        chat_grid.add(
            Field(
                "每轮工具调用上限",
                self.chat_max_tool_calls,
                width=0,
                parent=self.chat_settings_panel,
            )
        )
        chat_grid.add(
            Field("每小时 L3 上限", self.chat_max_l3_hour, width=0, parent=self.chat_settings_panel)
        )
        chat_grid.add(
            Field(
                "每日 Token 预算", self.chat_daily_tokens, width=0, parent=self.chat_settings_panel
            )
        )
        self.chat_settings_panel.add_widget(chat_grid)

        privacy_row = QHBoxLayout()
        privacy_row.setContentsMargins(0, 4, 0, 0)
        privacy_row.setSpacing(12)
        self.chat_local_only_toggle = ToggleSwitch(
            self.context.theme.tokens, self.chat_settings_panel
        )
        self.chat_mask_amounts_toggle = ToggleSwitch(
            self.context.theme.tokens, self.chat_settings_panel
        )
        privacy_row.addWidget(QLabel("仅允许本地模型", self.chat_settings_panel))
        privacy_row.addWidget(self.chat_local_only_toggle)
        privacy_row.addWidget(QLabel("云端金额脱敏", self.chat_settings_panel))
        privacy_row.addWidget(self.chat_mask_amounts_toggle)
        privacy_row.addStretch(1)
        self.save_chat_settings_btn = LoadingButton(
            "保存对话设置",
            self.chat_settings_panel,
            color=self.context.theme.tokens.on_accent,
        )
        self.save_chat_settings_btn.setObjectName("Primary")
        self.save_chat_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_chat_settings_btn.clicked.connect(self.save_chat_settings)
        privacy_row.addWidget(self.save_chat_settings_btn)
        self.chat_settings_panel.add_layout(privacy_row)
        layout.addWidget(self.chat_settings_panel)

        # 用户长期记忆管理（偏好、输出格式与交易习惯，每次对话自动注入系统提示词）
        self.memory_panel = Panel(
            "记忆管理",
            "管理全局或账户级的长期偏好与输出规则，每次对话自动注入系统提示词（不能覆盖 L4 安全底线）",
            tab,
        )
        mem_top = QHBoxLayout()
        mem_top.setContentsMargins(0, 0, 0, 0)
        self.memory_summary_label = QLabel("已保存记忆：0 条", self.memory_panel)
        self.memory_summary_label.setObjectName("Muted")
        mem_top.addWidget(self.memory_summary_label)
        mem_top.addStretch(1)
        self.add_memory_btn = QPushButton("+ 新增记忆", self.memory_panel)
        self.add_memory_btn.setObjectName("Primary")
        self.add_memory_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_memory_btn.clicked.connect(self._add_memory)
        mem_top.addWidget(self.add_memory_btn)
        self.memory_panel.add_layout(mem_top)

        self._memories: list[dict[str, Any]] = []
        self._memory_list_layout = QVBoxLayout()
        self._memory_list_layout.setContentsMargins(0, 4, 0, 0)
        self._memory_list_layout.setSpacing(6)
        self.memory_panel.add_layout(self._memory_list_layout)
        layout.addWidget(self.memory_panel)
        layout.addStretch(1)

        self.interval_seconds.valueChanged.connect(self._mark_agent_dirty)
        self.trade_mode.currentIndexChanged.connect(self._mark_agent_dirty)
        self.max_tool_calls.valueChanged.connect(self._mark_agent_dirty)
        self.symbols_input.changed.connect(self._mark_agent_dirty)
        self.stack.addWidget(tab)

    def _build_skill_tab(self) -> None:
        """构建页签 2：提示词与 Skill（与「工具与 MCP」保持统一的顶部切换布局）。"""
        tab = QWidget(self.stack)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(12)

        outer_panel = Panel(
            "提示词与 Skill",
            "管理当前 Agent 生效的系统提示词与已安装的声明式 Skill 包",
            tab,
        )
        seg = SegmentedControl(["系统提示词", "已安装 Skill"], outer_panel)
        outer_panel.add_header_action(seg)

        sub_stack = QStackedWidget(outer_panel)
        seg.changed.connect(lambda val: sub_stack.setCurrentIndex(0 if val == "系统提示词" else 1))

        # 子视图 0：系统提示词（左列表 + 右编辑器，全高自适应）
        prompt_view = QWidget(sub_stack)
        row = QHBoxLayout(prompt_view)
        row.setContentsMargins(0, 6, 0, 0)
        row.setSpacing(14)

        left = QFrame(prompt_view)
        left.setObjectName("SubCard")
        left.setFixedWidth(300)
        left.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(10, 10, 10, 10)
        left_layout.setSpacing(8)
        prompt_scroll = QScrollArea(left)
        prompt_scroll.setWidgetResizable(True)
        prompt_scroll.setFrameShape(QFrame.Shape.NoFrame)
        prompt_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        prompt_list_box = QWidget(prompt_scroll)
        self._prompt_list_box = prompt_list_box
        prompt_list_layout = QVBoxLayout(prompt_list_box)
        self._prompt_list_layout = prompt_list_layout
        prompt_list_layout.setContentsMargins(0, 0, 4, 0)
        prompt_list_layout.setSpacing(6)
        prompt_list_layout.addStretch(1)
        prompt_scroll.setWidget(prompt_list_box)
        left_layout.addWidget(prompt_scroll, 1)
        row.addWidget(left)

        self.prompt_panel = Panel("提示词内容", "", prompt_view)
        self.prompt_panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.prompt_panel.subtitle_label.setWordWrap(True)
        self._prompt_records: dict[str, dict[str, Any]] = {}
        self._current_prompt_key = ""
        self.edit_prompt_btn = QPushButton("编辑", self.prompt_panel)
        self.edit_prompt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_prompt_btn.clicked.connect(self._toggle_prompt_edit)
        self.save_prompt_btn = QPushButton("保存覆盖", self.prompt_panel)
        self.save_prompt_btn.setObjectName("Primary")
        self.save_prompt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_prompt_btn.clicked.connect(self._save_prompt_override)
        self.save_prompt_btn.hide()
        self.reset_prompt_btn = QPushButton("恢复默认", self.prompt_panel)
        self.reset_prompt_btn.setObjectName("Ghost")
        self.reset_prompt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_prompt_btn.clicked.connect(self._reset_prompt_override)
        self.preview_prompt_btn = QPushButton("组合预览", self.prompt_panel)
        self.preview_prompt_btn.setObjectName("Ghost")
        self.preview_prompt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_prompt_btn.clicked.connect(self._preview_composed_prompt)
        self.copy_prompt_btn = QPushButton("复制", self.prompt_panel)
        self.copy_prompt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_prompt_btn.clicked.connect(self._copy_prompt)
        self.prompt_panel.add_header_action(self.edit_prompt_btn)
        self.prompt_panel.add_header_action(self.save_prompt_btn)
        self.prompt_panel.add_header_action(self.reset_prompt_btn)
        self.prompt_panel.add_header_action(self.preview_prompt_btn)
        self.prompt_panel.add_header_action(self.copy_prompt_btn)
        self.prompt_editor = QPlainTextEdit(self.prompt_panel)
        self.prompt_editor.setReadOnly(True)
        self.prompt_panel.add_widget(self.prompt_editor, 1)
        row.addWidget(self.prompt_panel, 1)
        sub_stack.addWidget(prompt_view)

        # 子视图 1：已安装 Skill（与「外部 MCP 服务」完全对称的全宽管理布局）
        skill_view = QWidget(sub_stack)
        s_layout = QVBoxLayout(skill_view)
        s_layout.setContentsMargins(0, 6, 0, 0)
        s_layout.setSpacing(10)
        s_layout.addWidget(
            AlertBanner(
                "新导入的 Skill 默认处于停用状态；启用后可在「AI Agent」对话输入框按会话勾选激活。",
                "info",
                skill_view,
            )
        )
        skill_bar = QHBoxLayout()
        skill_bar.setContentsMargins(0, 0, 0, 0)
        skill_bar.setSpacing(8)
        self.skill_summary_label = QLabel("已安装 Skill：0 个", skill_view)
        self.skill_summary_label.setObjectName("Muted")
        self.browse_skill_btn = QPushButton("市场索引", skill_view)
        self.browse_skill_btn.setObjectName("Ghost")
        self.browse_skill_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_skill_btn.clicked.connect(self._browse_skill_market)
        self.import_skill_btn = LoadingButton(
            "导入本地 Skill…",
            skill_view,
            color=self.context.theme.tokens.on_accent,
        )
        self.import_skill_btn.setObjectName("Primary")
        self.import_skill_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_skill_btn.clicked.connect(self._import_local_skill)
        skill_bar.addWidget(self.skill_summary_label, 1)
        skill_bar.addWidget(self.browse_skill_btn)
        skill_bar.addWidget(self.import_skill_btn)
        s_layout.addLayout(skill_bar)

        self.skill_list_layout = QVBoxLayout()
        self.skill_list_layout.setContentsMargins(0, 4, 0, 0)
        self.skill_list_layout.setSpacing(6)
        s_layout.addLayout(self.skill_list_layout)
        s_layout.addStretch(1)
        sub_stack.addWidget(skill_view)

        outer_panel.add_widget(sub_stack, 1)
        layout.addWidget(outer_panel, 1)
        self.stack.addWidget(tab)

    def _apply_chat_settings(self, data: dict[str, Any]) -> None:
        """将后端返回的对话设置回填到表单控件。"""
        self.chat_max_tool_calls.setValue(max(0, int(data.get("max_tool_calls_per_turn") or 0)))
        self.chat_max_l3_hour.setValue(max(0, int(data.get("max_l3_per_hour") or 0)))
        self.chat_daily_tokens.setValue(max(0, int(data.get("daily_token_budget") or 0)))
        self.chat_local_only_toggle.setChecked(bool(data.get("privacy_local_only")))
        self.chat_mask_amounts_toggle.setChecked(bool(data.get("privacy_mask_amounts")))

    def save_chat_settings(self) -> None:
        """异步保存对话预算、频率与隐私设置到 ``PUT /api/chat/settings``。"""
        if not self.context.token:
            show_toast(
                self,
                "未连接后台服务，无法保存对话设置",
                self.context.theme.tokens,
                level="warning",
            )
            return
        import httpx

        from astra_trade.common.config.settings import get_settings
        from astra_trade.desktop.views.config.agent_config.market_dialogs import _AsyncCall

        payload = {
            "max_tool_calls_per_turn": int(self.chat_max_tool_calls.value()),
            "max_l3_per_hour": int(self.chat_max_l3_hour.value()),
            "daily_token_budget": int(self.chat_daily_tokens.value()),
            "privacy_local_only": bool(self.chat_local_only_toggle.isChecked()),
            "privacy_mask_amounts": bool(self.chat_mask_amounts_toggle.isChecked()),
        }
        base = get_settings().backend_url.rstrip("/")
        hdrs = {"X-Astra-Token": self.context.token}
        self.save_chat_settings_btn.set_loading(True, "保存中…")

        def _do_save() -> dict[str, Any]:
            with httpx.Client(timeout=8.0, trust_env=False) as client:
                resp = client.put(f"{base}/api/chat/settings", headers=hdrs, json=payload)
                resp.raise_for_status()
                body = resp.json()
                return dict(body) if isinstance(body, dict) else {}

        call = _AsyncCall(self, _do_save)
        if not hasattr(self, "_async_calls"):
            self._async_calls = []
        self._async_calls.append(call)

        def _ok(saved: object) -> None:
            if call in self._async_calls:
                self._async_calls.remove(call)
            self.save_chat_settings_btn.set_loading(False)
            if isinstance(saved, dict) and saved:
                self._apply_chat_settings(saved)
            show_toast(self, "对话设置已保存", self.context.theme.tokens, level="success")

        def _err(exc: object) -> None:
            if call in self._async_calls:
                self._async_calls.remove(call)
            self.save_chat_settings_btn.set_loading(False)
            msg = _http_error_detail(exc) if isinstance(exc, Exception) else str(exc)
            error(self, "保存失败", f"对话设置保存失败：{msg}")

        call.finished.connect(_ok)
        call.failed.connect(_err)
        call.start()

    def _select_prompt(self, key: str) -> None:
        """切换左侧提示词项并在右侧展示其完整内容。"""
        selected = self._prompt_records.get(key)
        if selected is None:
            return
        self._current_prompt_key = key
        for item_key, item in self._prompt_items.items():
            item.set_selected(item_key == key)
        self.prompt_panel.title_label.setText(str(selected.get("title") or key))
        self.prompt_panel.set_subtitle(str(selected.get("description") or ""))
        self.prompt_editor.setReadOnly(True)
        self.prompt_editor.setPlainText(str(selected.get("content") or ""))
        locked = bool(selected.get("locked"))
        self.edit_prompt_btn.setEnabled(not locked)
        self.edit_prompt_btn.setText("已锁定" if locked else "编辑")
        self.save_prompt_btn.hide()
        self.reset_prompt_btn.setEnabled(bool(selected.get("customized")) and not locked)
        bar = self.prompt_editor.verticalScrollBar()
        if bar is not None:
            bar.setValue(0)

    def _toggle_prompt_edit(self) -> None:
        """进入或退出提示词编辑模式。"""
        rec = self._prompt_records.get(self._current_prompt_key)
        if rec is None or rec.get("locked"):
            return
        editing = self.prompt_editor.isReadOnly()
        self.prompt_editor.setReadOnly(not editing)
        self.edit_prompt_btn.setText("取消" if editing else "编辑")
        self.save_prompt_btn.setVisible(editing)
        if not editing:
            self.prompt_editor.setPlainText(str(rec.get("content") or ""))

    def _save_prompt_override(self) -> None:
        """保存当前非锁定提示词片段覆盖。"""
        key = self._current_prompt_key
        content = self.prompt_editor.toPlainText()
        self.context.fetch_async(
            lambda client: client.save_agent_prompt(key, content),
            lambda _res: self._on_prompt_saved(key, content),
            lambda msg: show_toast(self, msg, self.context.theme.tokens, level="error"),
        )

    def _on_prompt_saved(self, key: str, content: str) -> None:
        rec = self._prompt_records.get(key)
        if rec is not None:
            rec["content"] = content
            rec["customized"] = True
        self._select_prompt(key)
        show_toast(self, "提示词覆盖已保存", self.context.theme.tokens, level="success")

    def _reset_prompt_override(self) -> None:
        """恢复当前提示词片段为内置默认。"""
        key = self._current_prompt_key
        self.context.fetch_async(
            lambda client: client.reset_agent_prompt(key),
            lambda _res: self._on_prompt_reset(key),
            lambda msg: show_toast(self, msg, self.context.theme.tokens, level="error"),
        )

    def _on_prompt_reset(self, key: str) -> None:
        rec = self._prompt_records.get(key)
        if rec is not None:
            rec["content"] = rec.get("default_content", "")
            rec["customized"] = False
        self._select_prompt(key)
        show_toast(self, "已恢复默认提示词", self.context.theme.tokens, level="success")

    def _preview_composed_prompt(self) -> None:
        """预览默认决策场景下组合出的完整系统提示词。"""
        self.context.fetch_async(
            lambda client: client.preview_agent_prompts(
                target="agent.decision",
                reason="scheduled",
                present_sections=["sentiment"],
            ),
            lambda res: self._show_preview_result(res),
            lambda msg: show_toast(self, msg, self.context.theme.tokens, level="error"),
        )

    def _show_preview_result(self, res: dict[str, Any]) -> None:
        self.prompt_panel.title_label.setText("组合预览（含舆情上下文）")
        self.prompt_panel.set_subtitle(f"Prompt Hash: {res.get('prompt_hash', '')}")
        self.prompt_editor.setReadOnly(True)
        self.prompt_editor.setPlainText(str(res.get("content") or ""))
        self.save_prompt_btn.hide()

    def _copy_prompt(self) -> None:
        """复制当前展示的系统提示词到剪贴板。"""
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.prompt_editor.toPlainText())
        show_toast(self, "已复制提示词", self.context.theme.tokens, level="success")

    def _build_mcp_tab(self) -> None:
        """构建页签 3：工具与 MCP 预留扩展视图。"""
        tab = QWidget(self.stack)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(12)

        panel = Panel("工具与 MCP 服务", "管理内置交易工具开关与外部 MCP Server 接入", tab)
        seg = SegmentedControl(["内置工具", "外部 MCP 服务"], panel)
        panel.add_header_action(seg)

        sub_stack = QStackedWidget(panel)
        seg.changed.connect(lambda val: sub_stack.setCurrentIndex(0 if val == "内置工具" else 1))

        builtin_box = QWidget(sub_stack)
        b_layout = QVBoxLayout(builtin_box)
        b_layout.setContentsMargins(0, 6, 0, 0)
        b_layout.setSpacing(8)
        for tool_name, desc, perm in _BUILTIN_TOOLS:
            line = QHBoxLayout()
            line.setContentsMargins(4, 4, 4, 4)
            name_lbl = QLabel(f"{tool_name}  ·  {desc}", builtin_box)
            line.addWidget(name_lbl, 1)
            line.addWidget(
                StatusBadge(perm, "warning" if perm == "写操作" else "info", builtin_box)
            )
            line.addWidget(StatusBadge("已内置", "success", builtin_box))
            b_layout.addLayout(line)
        b_layout.addStretch(1)
        sub_stack.addWidget(builtin_box)

        ext_box = QWidget(sub_stack)
        e_layout = QVBoxLayout(ext_box)
        e_layout.setContentsMargins(0, 6, 0, 0)
        e_layout.setSpacing(8)
        e_layout.addWidget(
            AlertBanner(
                "外部 MCP 工具默认仅对对话模式开放，新工具默认询问确认，且永远不可进入交易写白名单。",
                "info",
                ext_box,
            )
        )
        form_row = QHBoxLayout()
        form_row.setContentsMargins(0, 0, 0, 0)
        form_row.setSpacing(8)
        from PySide6.QtWidgets import QLineEdit

        self.mcp_name_input = QLineEdit(ext_box)
        self.mcp_name_input.setPlaceholderText("MCP 名称（如 Notion）")
        self.mcp_transport_combo = ComboBox(ext_box)
        self.mcp_transport_combo.addItem(_MCP_TRANSPORT_LABELS["stdio"], "stdio")
        self.mcp_transport_combo.addItem(
            _MCP_TRANSPORT_LABELS["streamable_http"], "streamable_http"
        )
        self.mcp_endpoint_input = QLineEdit(ext_box)
        self.mcp_endpoint_input.setPlaceholderText("启动命令（如 npx notion-mcp）")
        self.mcp_transport_combo.currentIndexChanged.connect(
            lambda _i: self.mcp_endpoint_input.setPlaceholderText(
                "HTTP 服务地址（如 https://mcp.example.com）"
                if self.mcp_transport_combo.currentData() == "streamable_http"
                else "启动命令（如 npx notion-mcp）"
            )
        )
        self.add_mcp_btn = LoadingButton(
            "添加工具源",
            ext_box,
            color=self.context.theme.tokens.on_accent,
        )
        self.add_mcp_btn.setObjectName("Primary")
        self.add_mcp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_mcp_btn.clicked.connect(self._add_mcp_source)
        self.browse_mcp_btn = QPushButton("官方 Registry", ext_box)
        self.browse_mcp_btn.setObjectName("Ghost")
        self.browse_mcp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_mcp_btn.clicked.connect(self._browse_mcp_registry)
        form_row.addWidget(self.mcp_name_input, 1)
        form_row.addWidget(self.mcp_transport_combo)
        form_row.addWidget(self.mcp_endpoint_input, 2)
        form_row.addWidget(self.add_mcp_btn)
        form_row.addWidget(self.browse_mcp_btn)
        e_layout.addLayout(form_row)
        self.mcp_list_layout = QVBoxLayout()
        self.mcp_list_layout.setContentsMargins(0, 4, 0, 0)
        self.mcp_list_layout.setSpacing(6)
        e_layout.addLayout(self.mcp_list_layout)
        e_layout.addStretch(1)
        sub_stack.addWidget(ext_box)

        panel.add_widget(sub_stack, 1)
        layout.addWidget(panel, 1)
        self.stack.addWidget(tab)

    def _import_local_skill(self) -> None:
        """选择本地 Skill 目录或 zip 包，异步导入并立即刷新已安装列表。"""
        if not self.context.token:
            show_toast(
                self, "未连接后台服务，无法导入 Skill", self.context.theme.tokens, level="warning"
            )
            return
        import httpx
        from PySide6.QtWidgets import QFileDialog

        from astra_trade.common.config.settings import get_settings
        from astra_trade.desktop.views.config.agent_config.market_dialogs import _AsyncCall

        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 Skill 压缩包（.zip）",
            "",
            "Skill 包 (*.zip);;所有文件 (*.*)",
        )
        if not path:
            return
        base = get_settings().backend_url.rstrip("/")
        hdrs = {"X-Astra-Token": self.context.token}
        self.import_skill_btn.set_loading(True, "导入中…")

        def _do_import() -> list[dict[str, Any]] | None:
            with httpx.Client(timeout=15.0, trust_env=False) as client:
                resp = client.post(
                    f"{base}/api/skills/import",
                    headers=hdrs,
                    json={"source_path": path},
                )
                resp.raise_for_status()
                r_list = client.get(f"{base}/api/skills", headers=hdrs)
                if r_list.is_success and isinstance(r_list.json(), list):
                    return list(r_list.json())
            return None

        call = _AsyncCall(self, _do_import)
        if not hasattr(self, "_async_calls"):
            self._async_calls: list[Any] = []
        self._async_calls.append(call)

        def _ok(skills: object) -> None:
            if call in self._async_calls:
                self._async_calls.remove(call)
            self.import_skill_btn.set_loading(False)
            if isinstance(skills, list):
                self._render_skills_list(skills)
            else:
                self.refresh(force=True)
            show_toast(self, "Skill 已导入（默认停用）", self.context.theme.tokens, level="success")

        def _err(exc: object) -> None:
            if call in self._async_calls:
                self._async_calls.remove(call)
            self.import_skill_btn.set_loading(False)
            msg = _http_error_detail(exc) if isinstance(exc, Exception) else str(exc)
            error(self, "导入失败", f"Skill 导入失败：{msg}")

        call.finished.connect(_ok)
        call.failed.connect(_err)
        call.start()

    def _add_mcp_source(self) -> None:
        """异步提交新增外部 MCP 工具源并立即刷新列表。"""
        if not self.context.token:
            show_toast(
                self, "未连接后台服务，无法添加工具源", self.context.theme.tokens, level="warning"
            )
            return
        name = self.mcp_name_input.text().strip()
        target = self.mcp_endpoint_input.text().strip()
        transport = str(self.mcp_transport_combo.currentData() or "stdio")
        if not name or not target:
            show_toast(
                self, "请填写 MCP 名称与命令/URL", self.context.theme.tokens, level="warning"
            )
            return
        import httpx

        from astra_trade.common.config.settings import get_settings
        from astra_trade.desktop.views.config.agent_config.market_dialogs import _AsyncCall

        base = get_settings().backend_url.rstrip("/")
        hdrs = {"X-Astra-Token": self.context.token}
        payload: dict[str, Any] = {
            "name": name,
            "kind": "mcp",
            "transport": transport,
            "endpoint": target if transport == "streamable_http" else "",
            "command": target.split() if transport == "stdio" else [],
        }
        self.add_mcp_btn.set_loading(True, "添加中…")

        def _do_add() -> list[dict[str, Any]] | None:
            with httpx.Client(timeout=10.0, trust_env=False) as client:
                resp = client.post(f"{base}/api/tool-sources", headers=hdrs, json=payload)
                resp.raise_for_status()
                r_list = client.get(f"{base}/api/tool-sources", headers=hdrs)
                if r_list.is_success and isinstance(r_list.json(), list):
                    return list(r_list.json())
            return None

        call = _AsyncCall(self, _do_add)
        if not hasattr(self, "_async_calls"):
            self._async_calls = []
        self._async_calls.append(call)

        def _ok(sources: object) -> None:
            if call in self._async_calls:
                self._async_calls.remove(call)
            self.add_mcp_btn.set_loading(False)
            self.mcp_name_input.clear()
            self.mcp_endpoint_input.clear()
            if isinstance(sources, list):
                self._render_mcp_list(sources)
            else:
                self.refresh(force=True)
            show_toast(self, "已添加外部 MCP 工具源", self.context.theme.tokens, level="success")

        def _err(exc: object) -> None:
            if call in self._async_calls:
                self._async_calls.remove(call)
            self.add_mcp_btn.set_loading(False)
            msg = _http_error_detail(exc) if isinstance(exc, Exception) else str(exc)
            error(self, "添加失败", f"添加 MCP 工具源失败：{msg}")

        call.finished.connect(_ok)
        call.failed.connect(_err)
        call.start()

    def _browse_skill_market(self) -> None:
        """打开可视化 Skill 市场浏览与一键安装弹窗。"""
        if not self.context.token:
            show_toast(
                self, "未连接后台服务，无法浏览市场", self.context.theme.tokens, level="warning"
            )
            return
        from astra_trade.desktop.views.config.agent_config.market_dialogs import (
            SkillMarketDialog,
        )

        dlg = SkillMarketDialog(
            token=self.context.token,
            tokens=self.context.theme.tokens,
            installed_names=getattr(self, "_installed_skill_names", set()),
            parent=self,
        )
        dlg.exec()
        if dlg.did_install:
            self.refresh(force=True)

    def _browse_mcp_registry(self) -> None:
        """打开可视化官方 MCP Registry 浏览与添加弹窗。"""
        if not self.context.token:
            show_toast(
                self,
                "未连接后台服务，无法浏览 Registry",
                self.context.theme.tokens,
                level="warning",
            )
            return
        from astra_trade.desktop.views.config.agent_config.market_dialogs import (
            McpRegistryDialog,
        )

        dlg = McpRegistryDialog(
            token=self.context.token,
            tokens=self.context.theme.tokens,
            existing_names=getattr(self, "_mcp_source_names", set()),
            parent=self,
        )
        dlg.exec()
        if dlg.did_add:
            self.refresh(force=True)

    def _build_sentiment_tab(self) -> None:
        """构建页签 4：免费舆情与数据源配置。"""
        self.sentiment_tab = AgentSentimentTab(self.context, self.stack)
        self.stack.addWidget(self.sentiment_tab)

    def select_tab(self, name: str) -> None:
        """程序化切换到指定页签。"""
        self.tabs.set_current(name, emit=True)

    def _sync_stack_size_policies(self, active_index: int) -> None:
        """只按当前页签计算高度，切页时重置滚动条并消除高页签残留空白。"""
        for idx in range(self.stack.count()):
            widget = self.stack.widget(idx)
            if widget is None:
                continue
            policy = (
                QSizePolicy.Policy.Expanding if idx == active_index else QSizePolicy.Policy.Ignored
            )
            widget.setSizePolicy(policy, policy)
            widget.updateGeometry()
        self.stack.updateGeometry()
        self.stack.adjustSize()
        if self.content.parentWidget() is not None:
            self.content.parentWidget().updateGeometry()
        bar = self._scroll.verticalScrollBar()
        if bar is not None:
            bar.setValue(0)

    def _switch_tab(self, name: str) -> None:
        """按页签名称切换。"""
        if name in _TAB_NAMES:
            idx = _TAB_NAMES.index(name)
            self.stack.setCurrentIndex(idx)
            self._sync_stack_size_policies(idx)

    def _mark_agent_dirty(self, *_args: Any) -> None:
        """标记调度表单未保存。"""
        if self._applying:
            return
        self._agent_dirty = True
        self.schedule_hint.setText("有未保存的修改，请点击「保存调度配置」")

    def _mark_tasks_dirty(self, *_args: Any) -> None:
        """标记任务绑定未保存。"""
        if self._applying:
            return
        self._tasks_dirty = True
        self.tasks_hint.setText("有未保存的绑定修改，请点击「保存绑定」")

    def fetch_data(self, client: BackendApiClient) -> dict[str, Any]:
        """后台读取 Agent 配置、任务清单、可用模型、交易所可用币种与舆情数据源。"""
        try:
            intel_sources = client.intel_sources()
        except Exception:
            intel_sources = []
        try:
            prompts = client.agent_prompts()
        except Exception:
            prompts = []
        try:
            setup_cfg = client.setup_config()
        except Exception:
            setup_cfg = {}
        skills: list[dict[str, Any]] = []
        tool_sources: list[dict[str, Any]] = []
        chat_settings: dict[str, Any] = {}
        memories: list[dict[str, Any]] = []
        if self.context.token:
            import httpx

            from astra_trade.common.config.settings import get_settings

            base = get_settings().backend_url.rstrip("/")
            hdrs = {"X-Astra-Token": self.context.token}
            try:
                with httpx.Client(timeout=5.0, trust_env=False) as http:
                    r_sk = http.get(f"{base}/api/skills", headers=hdrs)
                    if r_sk.is_success and isinstance(r_sk.json(), list):
                        skills = list(r_sk.json())
                    r_ts = http.get(f"{base}/api/tool-sources", headers=hdrs)
                    if r_ts.is_success and isinstance(r_ts.json(), list):
                        tool_sources = list(r_ts.json())
                    r_cs = http.get(f"{base}/api/chat/settings", headers=hdrs)
                    if r_cs.is_success and isinstance(r_cs.json(), dict):
                        chat_settings = dict(r_cs.json())
                    r_mem = http.get(f"{base}/api/chat/memories", headers=hdrs)
                    if r_mem.is_success and isinstance(r_mem.json(), list):
                        memories = list(r_mem.json())
            except Exception:
                pass
        return {
            "agent_config": client.agent_config(),
            "setup_config": setup_cfg,
            "tasks": client.ai_tasks(),
            "models": client.ai_models(),
            "exchanges": client.exchanges(),
            "intel_sources": intel_sources,
            "prompts": prompts,
            "skills": skills,
            "tool_sources": tool_sources,
            "chat_settings": chat_settings,
            "memories": memories,
        }

    def apply_data(self, data: Any) -> None:
        """回填调度表单、可用币种下拉、任务模型绑定与舆情数据源。"""
        if not isinstance(data, dict):
            return
        cfg = data.get("agent_config")
        self._agent_config = cfg if isinstance(cfg, dict) else {}
        scfg = data.get("setup_config")
        if isinstance(scfg, dict) and scfg:
            self._setup_config = scfg
            self._apply_setup_form()
        self._tasks = [item for item in (data.get("tasks") or []) if isinstance(item, dict)]
        self._models = [item for item in (data.get("models") or []) if isinstance(item, dict)]
        exchanges = [item for item in (data.get("exchanges") or []) if isinstance(item, dict)]
        self._available_symbols = self._extract_available_symbols(exchanges)
        self._sync_symbol_combo()
        self.no_model_banner.setVisible(len(self._models) == 0)
        if not self._agent_dirty:
            self._apply_agent_form()
        if not self._tasks_dirty:
            self._render_tasks()
        intel_sources = data.get("intel_sources")
        if isinstance(intel_sources, list) and intel_sources:
            self.sentiment_tab._apply_sources(intel_sources)
        prompts = data.get("prompts")
        if isinstance(prompts, list) and prompts:
            self._apply_prompts(prompts)
        if "skills" in data and isinstance(data["skills"], list):
            self._render_skills_list(data["skills"])
        if "tool_sources" in data and isinstance(data["tool_sources"], list):
            self._render_mcp_list(data["tool_sources"])
        chat_settings = data.get("chat_settings")
        if isinstance(chat_settings, dict) and chat_settings:
            self._apply_chat_settings(chat_settings)
        if "memories" in data and isinstance(data["memories"], list):
            self._render_memories_list(data["memories"])

    def _memory_client(self) -> ChatApiClient | None:
        if not self.context.token:
            return None
        from astra_trade.common.config.settings import get_settings

        return ChatApiClient(get_settings().backend_url, self.context.token)

    def _reload_memories(self) -> None:
        cli = self._memory_client()
        if cli is None:
            return
        try:
            self._render_memories_list(cli.list_memories())
        except Exception as exc:
            show_toast(
                self,
                f"刷新记忆列表失败：{_http_error_detail(exc)}",
                self.context.theme.tokens,
                level="error",
            )

    def _render_memories_list(self, items: list[dict[str, Any]]) -> None:
        self._memories = [dict(it) for it in items if isinstance(it, dict)]
        while self._memory_list_layout.count():
            it = self._memory_list_layout.takeAt(0)
            if it and it.widget() is not None:
                it.widget().deleteLater()
        enabled_cnt = sum(1 for m in self._memories if m.get("enabled", True))
        self.memory_summary_label.setText(
            f"已保存记忆：{len(self._memories)} 条（启用 {enabled_cnt} 条）"
        )
        if not self._memories:
            empty = QLabel(
                "暂无自定义记忆。点击右上角「+ 新增记忆」即可添加常用币种、输出格式或分析偏好。",
                self.memory_panel,
            )
            empty.setObjectName("Muted")
            self._memory_list_layout.addWidget(empty)
            return
        for mem in self._memories:
            mid = str(mem.get("memory_id") or "")
            card = QFrame(self.memory_panel)
            card.setObjectName("SubCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(12, 8, 12, 8)
            row.setSpacing(10)

            cat_code = str(mem.get("category") or "preference")
            cat_label = MEMORY_CATEGORY_LABELS.get(cat_code, cat_code)
            row.addWidget(StatusBadge(cat_label, "info", card))

            scope = str(mem.get("scope") or "global")
            scope_text = "账户级" if scope == "account" else "全局"
            row.addWidget(StatusBadge(scope_text, "neutral", card))

            content_lbl = QLabel(str(mem.get("content") or ""), card)
            content_lbl.setWordWrap(True)
            row.addWidget(content_lbl, 1)

            toggle = ToggleSwitch(self.context.theme.tokens, card)
            toggle.setChecked(bool(mem.get("enabled", True)))
            toggle.toggled.connect(
                lambda checked, mem_id=mid: self._toggle_memory(mem_id, bool(checked))
            )
            row.addWidget(toggle)

            edit_btn = QPushButton("编辑", card)
            edit_btn.setObjectName("Ghost")
            edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            edit_btn.clicked.connect(lambda _=False, item=dict(mem): self._edit_memory(item))
            row.addWidget(edit_btn)

            del_btn = QPushButton("删除", card)
            del_btn.setObjectName("Ghost")
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.clicked.connect(lambda _=False, mem_id=mid: self._delete_memory(mem_id))
            row.addWidget(del_btn)
            self._memory_list_layout.addWidget(card)

    def _add_memory(self) -> None:
        cli = self._memory_client()
        if cli is None:
            show_toast(self, "未连接后台服务", self.context.theme.tokens, level="warning")
            return
        dlg = MemoryEditorDialog(
            account_id=self.context.account_id,
            account_label=self.context.account_scope(),
            parent=self,
        )
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        try:
            cli.create_memory(dlg.payload())
            self._reload_memories()
            show_toast(self, "已新增记忆", self.context.theme.tokens, level="success")
        except Exception as exc:
            show_toast(
                self,
                f"新增记忆失败：{_http_error_detail(exc)}",
                self.context.theme.tokens,
                level="error",
            )

    def _edit_memory(self, memory: dict[str, Any]) -> None:
        cli = self._memory_client()
        mid = str(memory.get("memory_id") or "")
        if cli is None or not mid:
            return
        dlg = MemoryEditorDialog(
            memory=memory,
            account_id=self.context.account_id,
            account_label=self.context.account_scope(),
            parent=self,
        )
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        try:
            cli.update_memory(mid, dlg.payload())
            self._reload_memories()
            show_toast(self, "已更新记忆", self.context.theme.tokens, level="success")
        except Exception as exc:
            show_toast(
                self,
                f"更新记忆失败：{_http_error_detail(exc)}",
                self.context.theme.tokens,
                level="error",
            )

    def _toggle_memory(self, memory_id: str, enabled: bool) -> None:
        cli = self._memory_client()
        if cli is None or not memory_id:
            return
        try:
            cli.update_memory(memory_id, {"enabled": enabled})
            self._reload_memories()
        except Exception as exc:
            show_toast(
                self,
                f"更新记忆状态失败：{_http_error_detail(exc)}",
                self.context.theme.tokens,
                level="error",
            )
            self._reload_memories()

    def _delete_memory(self, memory_id: str) -> None:
        cli = self._memory_client()
        if cli is None or not memory_id:
            return
        from PySide6.QtWidgets import QMessageBox

        if (
            QMessageBox.question(
                self,
                "删除记忆",
                "确认删除这条记忆？删除后后续对话将不再注入该偏好。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        try:
            cli.delete_memory(memory_id)
            self._reload_memories()
            show_toast(self, "已删除记忆", self.context.theme.tokens, level="success")
        except Exception as exc:
            show_toast(
                self,
                f"删除记忆失败：{_http_error_detail(exc)}",
                self.context.theme.tokens,
                level="error",
            )

    def _render_skills_list(self, items: list[dict[str, Any]]) -> None:
        self._installed_skill_names = {
            str(it.get("name") or "") for it in items if isinstance(it, dict) and it.get("name")
        }
        while self.skill_list_layout.count():
            it = self.skill_list_layout.takeAt(0)
            if it and it.widget() is not None:
                it.widget().deleteLater()
        self.skill_summary_label.setText(f"已安装 Skill：{len(items)} 个")
        if not items:
            empty = QLabel(
                "暂无已安装的 Skill，可通过右侧「市场索引」或「导入本地 Skill…」添加。", self
            )
            empty.setObjectName("Muted")
            self.skill_list_layout.addWidget(empty)
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("skill_id") or "")
            name = str(item.get("name") or sid)
            ver = str(item.get("version") or "").strip()
            risk = str(item.get("max_risk_level") or "L1").strip().upper()
            raw_desc = str(item.get("description") or "").strip()
            flat_desc = " ".join(raw_desc.split())
            summary = flat_desc if len(flat_desc) <= 160 else f"{flat_desc[:159]}…"
            enabled = bool(item.get("enabled"))

            row = QFrame(self)
            row.setObjectName("SubCard")
            r_layout = QHBoxLayout(row)
            r_layout.setContentsMargins(14, 11, 14, 11)
            r_layout.setSpacing(12)

            info = QVBoxLayout()
            info.setContentsMargins(0, 0, 0, 0)
            info.setSpacing(4)
            title_row = QHBoxLayout()
            title_row.setContentsMargins(0, 0, 0, 0)
            title_row.setSpacing(6)
            name_lbl = QLabel(name, row)
            name_lbl.setObjectName("CardTitle")
            title_row.addWidget(name_lbl)
            if ver:
                title_row.addWidget(StatusBadge(f"v{ver}", "neutral", row))
            if risk:
                title_row.addWidget(StatusBadge(risk, "info", row))
            title_row.addStretch(1)
            info.addLayout(title_row)
            if summary:
                desc_lbl = QLabel(summary, row)
                desc_lbl.setObjectName("Muted")
                desc_lbl.setWordWrap(True)
                desc_lbl.setToolTip(raw_desc)
                info.addWidget(desc_lbl)
            r_layout.addLayout(info, 1)

            r_layout.addWidget(
                StatusBadge(
                    "已启用" if enabled else "已停用",
                    "success" if enabled else "neutral",
                    row,
                )
            )
            toggle = ToggleSwitch(self.context.theme.tokens, row)
            toggle.setChecked(enabled)
            toggle.toggled.connect(lambda state, k=sid: self._toggle_skill_enabled(k, state))
            r_layout.addWidget(toggle)
            del_btn = QPushButton("删除", row)
            del_btn.setObjectName("Ghost")
            del_btn.setProperty("tone", "danger")
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.clicked.connect(lambda _c=False, k=sid, n=name: self._delete_skill(k, n))
            r_layout.addWidget(del_btn)
            self.skill_list_layout.addWidget(row)

    def _delete_skill(self, skill_id: str, name: str) -> None:
        if not skill_id or not self.context.token:
            return
        from PySide6.QtWidgets import QMessageBox

        reply = QMessageBox.question(
            self,
            "删除 Skill",
            f"确认卸载并删除「{name}」？本地文件也会一并移除。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        import httpx

        from astra_trade.common.config.settings import get_settings

        try:
            with httpx.Client(timeout=5.0, trust_env=False) as http:
                resp = http.delete(
                    f"{get_settings().backend_url.rstrip('/')}/api/skills/{skill_id}",
                    headers={"X-Astra-Token": self.context.token},
                )
                resp.raise_for_status()
            show_toast(self, f"已删除 Skill：{name}", self.context.theme.tokens, level="success")
            self.refresh(force=True)
        except Exception as exc:
            error(self, "删除失败", f"删除 Skill 失败：{_http_error_detail(exc)}")

    def _toggle_skill_enabled(self, skill_id: str, enabled: bool) -> None:
        if not skill_id or not self.context.token:
            return
        import httpx

        from astra_trade.common.config.settings import get_settings

        try:
            with httpx.Client(timeout=5.0, trust_env=False) as http:
                resp = http.put(
                    f"{get_settings().backend_url.rstrip('/')}/api/skills/{skill_id}",
                    headers={"X-Astra-Token": self.context.token},
                    json={"enabled": bool(enabled)},
                )
                resp.raise_for_status()
            show_toast(
                self,
                "已启用 Skill" if enabled else "已停用 Skill",
                self.context.theme.tokens,
                level="success",
            )
            self.refresh(force=True)
        except Exception as exc:
            error(self, "操作失败", f"切换 Skill 状态失败：{_http_error_detail(exc)}")

    def _render_mcp_list(self, items: list[dict[str, Any]]) -> None:
        self._mcp_source_names = {
            str(it.get("name") or "") for it in items if isinstance(it, dict) and it.get("name")
        }
        while self.mcp_list_layout.count():
            it = self.mcp_list_layout.takeAt(0)
            if it and it.widget() is not None:
                it.widget().deleteLater()
        if not items:
            empty = QLabel("暂无已配置的外部 MCP 工具源。", self)
            empty.setObjectName("Muted")
            self.mcp_list_layout.addWidget(empty)
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            source_id = str(item.get("source_id") or "")
            name = str(item.get("name") or source_id or "MCP")
            kind = str(item.get("kind") or "mcp")
            is_builtin = source_id == "builtin" or name == "builtin" or kind == "builtin"
            transport = str(item.get("transport") or "stdio")
            transport_label = _MCP_TRANSPORT_LABELS.get(transport, transport)
            endpoint = str(item.get("endpoint") or " ".join(item.get("command") or ()))
            enabled = bool(item.get("enabled", True))
            row = QFrame(self)
            row.setObjectName("SubCard")
            r_layout = QHBoxLayout(row)
            r_layout.setContentsMargins(14, 10, 14, 10)
            r_layout.setSpacing(12)
            info = QVBoxLayout()
            info.setContentsMargins(0, 0, 0, 0)
            info.setSpacing(3)
            t_row = QHBoxLayout()
            t_row.setSpacing(6)
            name_lbl = QLabel(name, row)
            name_lbl.setObjectName("CardTitle")
            t_row.addWidget(name_lbl)
            t_row.addWidget(StatusBadge(transport_label, "neutral", row))
            t_row.addStretch(1)
            info.addLayout(t_row)
            if endpoint:
                ep_lbl = QLabel(endpoint, row)
                ep_lbl.setObjectName("Muted")
                ep_lbl.setWordWrap(True)
                info.addWidget(ep_lbl)
            r_layout.addLayout(info, 1)
            if is_builtin:
                r_layout.addWidget(StatusBadge("已启用", "success", row))
                r_layout.addWidget(StatusBadge("内置", "neutral", row))
            else:
                r_layout.addWidget(
                    StatusBadge(
                        "已启用" if enabled else "已停用", "success" if enabled else "neutral", row
                    )
                )
                if source_id:
                    snapshot = dict(item)
                    toggle = ToggleSwitch(self.context.theme.tokens, row)
                    toggle.setChecked(enabled)
                    toggle.toggled.connect(
                        lambda state, src=snapshot: self._toggle_mcp_enabled(src, state)
                    )
                    r_layout.addWidget(toggle)
                    del_btn = QPushButton("删除", row)
                    del_btn.setObjectName("Ghost")
                    del_btn.setProperty("tone", "danger")
                    del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    del_btn.clicked.connect(
                        lambda _c=False, k=source_id, n=name: self._delete_mcp_source(k, n)
                    )
                    r_layout.addWidget(del_btn)
            self.mcp_list_layout.addWidget(row)

    def _toggle_mcp_enabled(self, item: dict[str, Any], enabled: bool) -> None:
        """异步切换外部 MCP 工具源启用/停用状态并立即刷新列表。"""
        source_id = str(item.get("source_id") or "")
        name = str(item.get("name") or "").strip()
        if not source_id or not name or not self.context.token:
            return
        import httpx

        from astra_trade.common.config.settings import get_settings
        from astra_trade.desktop.views.config.agent_config.market_dialogs import _AsyncCall

        raw_cmd = item.get("command")
        command = [str(c) for c in raw_cmd] if isinstance(raw_cmd, list) else []
        payload: dict[str, Any] = {
            "source_id": source_id,
            "name": name,
            "kind": str(item.get("kind") or "mcp"),
            "transport": str(item.get("transport") or "stdio"),
            "endpoint": str(item.get("endpoint") or ""),
            "command": command,
            "enabled": bool(enabled),
        }
        base = get_settings().backend_url.rstrip("/")
        hdrs = {"X-Astra-Token": self.context.token}

        def _do_toggle() -> list[dict[str, Any]] | None:
            with httpx.Client(timeout=10.0, trust_env=False) as client:
                resp = client.post(f"{base}/api/tool-sources", headers=hdrs, json=payload)
                resp.raise_for_status()
                r_list = client.get(f"{base}/api/tool-sources", headers=hdrs)
                if r_list.is_success and isinstance(r_list.json(), list):
                    return list(r_list.json())
            return None

        call = _AsyncCall(self, _do_toggle)
        if not hasattr(self, "_async_calls"):
            self._async_calls = []
        self._async_calls.append(call)

        def _ok(sources: object) -> None:
            if call in self._async_calls:
                self._async_calls.remove(call)
            if isinstance(sources, list):
                self._render_mcp_list(sources)
            else:
                self.refresh(force=True)
            show_toast(
                self,
                f"已启用 MCP：{name}" if enabled else f"已停用 MCP：{name}",
                self.context.theme.tokens,
                level="success",
            )

        def _err(exc: object) -> None:
            if call in self._async_calls:
                self._async_calls.remove(call)
            msg = _http_error_detail(exc) if isinstance(exc, Exception) else str(exc)
            error(self, "操作失败", f"切换 MCP 状态失败：{msg}")
            self.refresh(force=True)

        call.finished.connect(_ok)
        call.failed.connect(_err)
        call.start()

    def _delete_mcp_source(self, source_id: str, name: str) -> None:
        """确认后异步删除外部 MCP 工具源并立即刷新列表。"""
        if not source_id or not self.context.token:
            return
        from PySide6.QtWidgets import QMessageBox

        reply = QMessageBox.question(
            self,
            "删除 MCP 工具源",
            f"确认删除「{name}」？关联的工具授权记录也会一并移除。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        import httpx

        from astra_trade.common.config.settings import get_settings
        from astra_trade.desktop.views.config.agent_config.market_dialogs import _AsyncCall

        base = get_settings().backend_url.rstrip("/")
        hdrs = {"X-Astra-Token": self.context.token}

        def _do_delete() -> list[dict[str, Any]] | None:
            with httpx.Client(timeout=10.0, trust_env=False) as client:
                resp = client.delete(f"{base}/api/tool-sources/{source_id}", headers=hdrs)
                resp.raise_for_status()
                r_list = client.get(f"{base}/api/tool-sources", headers=hdrs)
                if r_list.is_success and isinstance(r_list.json(), list):
                    return list(r_list.json())
            return None

        call = _AsyncCall(self, _do_delete)
        if not hasattr(self, "_async_calls"):
            self._async_calls = []
        self._async_calls.append(call)

        def _ok(sources: object) -> None:
            if call in self._async_calls:
                self._async_calls.remove(call)
            if isinstance(sources, list):
                self._render_mcp_list(sources)
            else:
                self.refresh(force=True)
            show_toast(self, f"已删除 MCP：{name}", self.context.theme.tokens, level="success")

        def _err(exc: object) -> None:
            if call in self._async_calls:
                self._async_calls.remove(call)
            msg = _http_error_detail(exc) if isinstance(exc, Exception) else str(exc)
            error(self, "删除失败", f"删除 MCP 工具源失败：{msg}")

        call.finished.connect(_ok)
        call.failed.connect(_err)
        call.start()

    def _apply_prompts(self, items: list[dict[str, Any]]) -> None:
        """根据后端提示词接口数据重建或同步提示词列表。"""
        valid = [item for item in items if isinstance(item, dict) and item.get("key")]
        if not valid:
            return
        keys = [str(item.get("key") or "") for item in valid]
        if not self._prompt_items or set(keys) != set(self._prompt_items):
            self._rebuild_prompt_items(valid)
        else:
            self._sync_prompts(valid)

    def _rebuild_prompt_items(self, items: list[dict[str, Any]]) -> None:
        """首次加载时根据 API 返回构建左侧提示词列表与记录。"""
        for old in list(self._prompt_items.values()):
            old.setParent(None)
            old.deleteLater()
        self._prompt_items.clear()
        self._prompt_records.clear()
        layout = self._prompt_list_layout
        insert_at = max(layout.count() - 1, 0)
        for item in items:
            key = str(item.get("key") or "")
            title = str(item.get("title") or key)
            locked = bool(item.get("locked"))
            conditional = str(item.get("when") or "always") != "always"
            badge = "系统锁定" if locked else ("条件触发" if conditional else "运行中")
            tone = "warning" if locked else ("info" if conditional else "success")
            widget = MasterListItem(key, title, self._prompt_list_box)
            widget.setMinimumHeight(44)
            widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
            widget.title_label.setStyleSheet("font-size: 12px; font-weight: 600;")
            widget.title_label.setWordWrap(True)
            widget.setToolTip(f"{title} ({key})")
            widget.set_status(badge, tone)
            widget.clicked.connect(self._select_prompt)
            layout.insertWidget(insert_at, widget)
            insert_at += 1
            self._prompt_items[key] = widget
            content = str(item.get("content") or "")
            self._prompt_records[key] = {
                "key": key,
                "title": title,
                "description": str(item.get("description") or ""),
                "content": content,
                "default_content": str(item.get("default_content") or content),
                "locked": locked,
                "customized": bool(item.get("customized")),
                "version": int(item.get("version") or 1),
            }
        if self._prompt_records:
            first_key = next(iter(self._prompt_records))
            self._current_prompt_key = first_key
            self._select_prompt(first_key)

    def _sync_prompts(self, items: list[dict[str, Any]]) -> None:
        """同步后端返回的提示词覆盖状态与版本号。"""
        for item in items:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or "")
            rec = self._prompt_records.get(key)
            if rec is None:
                continue
            rec["content"] = str(item.get("content") or rec.get("content") or "")
            rec["default_content"] = str(
                item.get("default_content") or rec.get("default_content") or ""
            )
            rec["customized"] = bool(item.get("customized"))
            rec["version"] = int(item.get("version") or 1)
            widget = self._prompt_items.get(key)
            if widget is not None:
                title = str(item.get("title") or rec.get("title") or key)
                rec["title"] = title
                widget.setToolTip(f"{title} ({key})")
                locked = bool(item.get("locked"))
                conditional = str(item.get("when") or "always") != "always"
                badge = "系统锁定" if locked else ("条件触发" if conditional else "运行中")
                tone = "warning" if locked else ("info" if conditional else "success")
                widget.set_status(badge, tone)
        if self._current_prompt_key and self.prompt_editor.isReadOnly():
            self._select_prompt(self._current_prompt_key)

    def _extract_available_symbols(self, exchanges: list[dict[str, Any]]) -> list[str]:
        """从当前关联或默认交易所提取可选交易对，缺失时回退上下文或默认列表。"""
        selected = next(
            (
                item
                for item in exchanges
                if int(item.get("exchange_id") or 0) == self.context.exchange_id
            ),
            None,
        )
        if selected is None:
            selected = next((item for item in exchanges if item.get("is_default")), None)
        if selected is None and exchanges:
            selected = exchanges[0]
        raw = selected.get("symbols") if isinstance(selected, dict) else None
        candidates = self._normalized_symbols(raw if isinstance(raw, list) else [])
        if candidates:
            return candidates
        ctx_symbols = self._normalized_symbols(list(self.context.symbols))
        return ctx_symbols or list(DEFAULT_EXCHANGE_SYMBOLS)

    def _sync_symbol_combo(self) -> None:
        """同步交易对下拉可选项；列表未变时不重建，避免打断选择。"""
        if self._symbol_combo_items == self._available_symbols:
            return
        self._symbol_combo_items = list(self._available_symbols)
        self.symbol_combo.clear()
        self.symbol_combo.addItems(self._symbol_combo_items)
        has_items = bool(self._symbol_combo_items)
        self.symbol_combo.setEnabled(has_items)
        self.add_symbol_btn.setEnabled(has_items)
        self.add_all_symbols_btn.setEnabled(has_items)

    @staticmethod
    def _normalized_symbols(symbols: list[Any]) -> list[str]:
        """去重并规范化交易对编码顺序。"""
        result: list[str] = []
        seen: set[str] = set()
        for item in symbols:
            text = str(item).strip().upper()
            if text and text not in seen:
                seen.add(text)
                result.append(text)
        return result

    def _add_symbol(self) -> None:
        """将下拉选中的交易对加入监控列表。"""
        symbol = self.symbol_combo.currentText().strip().upper()
        if not symbol:
            self.schedule_hint.setText("请选择要添加的交易对")
            return
        if self._available_symbols and symbol not in self._available_symbols:
            self.schedule_hint.setText("只能添加交易所已配置的交易对")
            return
        if not self.symbols_input.add_value(symbol):
            self.schedule_hint.setText(f"{symbol} 已在监控列表中")
            return
        self.schedule_hint.setText(f"已添加 {symbol}，请点击「保存调度配置」生效")

    def _add_all_symbols(self) -> None:
        """一键补齐当前交易所配置的全部交易对。"""
        added = 0
        for symbol in self._available_symbols:
            if self.symbols_input.add_value(symbol):
                added += 1
        if added > 0:
            self.schedule_hint.setText(f"已补齐 {added} 个交易对，请点击「保存调度配置」生效")
        else:
            self.schedule_hint.setText("全部可用交易对均已在监控列表中")

    def _apply_agent_form(self) -> None:
        """同步调度表单值。"""
        self._applying = True
        self.enabled_toggle.setChecked(bool(self._agent_config.get("enabled")))
        self.interval_seconds.setValue(int(self._agent_config.get("interval_seconds") or 300))
        trade_mode = AgentTradeMode.normalize(self._agent_config.get("trade_mode")).value
        idx = self.trade_mode.findData(trade_mode)
        self.trade_mode.setCurrentIndex(max(idx, 0))
        self.max_tool_calls.setValue(int(self._agent_config.get("max_tool_calls") or 8))
        raw_symbols = self._agent_config.get("symbols") or []
        values = self._normalized_symbols(raw_symbols if isinstance(raw_symbols, list) else [])
        available = set(self._available_symbols)
        invalid = {s for s in values if available and s not in available}
        self.symbols_input.set_values(values, invalid=invalid)
        self.schedule_hint.setText("修改后点击保存立即生效")
        self._applying = False

    def _render_tasks(self) -> None:
        """重建任务模型绑定下拉行。"""
        self._applying = True
        self._task_combos.clear()
        while self._tasks_rows_layout.count():
            child = self._tasks_rows_layout.takeAt(0)
            item_layout = child.layout() if child is not None else None
            if item_layout is not None:
                while item_layout.count():
                    w = item_layout.takeAt(0).widget()
                    if w is not None:
                        w.deleteLater()
            elif child is not None and child.widget() is not None:
                child.widget().deleteLater()

        for task_item in self._tasks:
            task_key = str(task_item.get("task") or "")
            task_label = str(task_item.get("label") or task_key)
            current_mid = str(task_item.get("model_id") or "")
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(12)
            lbl = QLabel(task_label, self.tasks_panel)
            lbl.setFixedWidth(180)
            combo = ComboBox(self.tasks_panel)
            combo.addItem("跟随全局默认模型", "")
            for m in self._models:
                if not m.get("enabled", True) or not m.get("provider_enabled", True):
                    continue
                mid = str(m.get("model_id") or "")
                if not mid:
                    continue
                text = str(m.get("label") or m.get("model_name") or mid)
                combo.addItem(text, mid)
            combo.setCurrentIndex(max(combo.findData(current_mid), 0))
            combo.currentIndexChanged.connect(self._mark_tasks_dirty)
            row.addWidget(lbl)
            row.addWidget(combo, 1)
            self._tasks_rows_layout.addLayout(row)
            self._task_combos[task_key] = combo
        self.tasks_hint.setText("仅展示已启用模型的选项；保存后立即对后续调用生效")
        self._applying = False

    def _apply_setup_form(self) -> None:
        """回填机会发现与扫盘配置表单。"""
        mode = str(self._setup_config.get("mode") or "shadow")
        m_idx = self.setup_mode_combo.findData(mode)
        if m_idx >= 0:
            self.setup_mode_combo.setCurrentIndex(m_idx)
        prof = str(self._setup_config.get("scan_profile") or "swing")
        p_idx = self.setup_profile_combo.findData(prof)
        if p_idx >= 0:
            self.setup_profile_combo.setCurrentIndex(p_idx)
        if self._setup_config.get("min_score") is not None:
            self.setup_min_score.setValue(int(self._setup_config["min_score"]))
        if self._setup_config.get("min_rr") is not None:
            self.setup_min_rr.setValue(float(self._setup_config["min_rr"]))
        if self._setup_config.get("max_same_direction") is not None:
            self.setup_max_same_dir.setValue(int(self._setup_config["max_same_direction"]))
        gate_ov = self._setup_config.get("gate_overrides")
        headroom = gate_ov.get("min_headroom_r") if isinstance(gate_ov, dict) else None
        self.setup_min_headroom_r.setValue(float(headroom) if headroom not in (None, "") else 1.50)

    def save_setup_config(self) -> None:
        """保存机会发现与扫盘预设配置。"""
        profile_tfs = {
            "intraday": ("4h", "1h", "15m"),
            "swing": ("1d", "4h", "1h"),
            "position": ("1w", "1d", "4h"),
        }
        prof = str(self.setup_profile_combo.currentData() or "swing")
        trend_tf, struct_tf, trig_tf = profile_tfs.get(prof, ("1d", "4h", "1h"))
        existing_ov = self._setup_config.get("gate_overrides")
        merged_ov = dict(existing_ov) if isinstance(existing_ov, dict) else {}
        merged_ov["min_headroom_r"] = round(float(self.setup_min_headroom_r.value()), 2)
        payload = {
            "mode": str(self.setup_mode_combo.currentData() or "shadow"),
            "scan_profile": prof,
            "trend_timeframe": trend_tf,
            "structure_timeframe": struct_tf,
            "trigger_timeframe": trig_tf,
            "min_score": int(self.setup_min_score.value()),
            "min_rr": f"{self.setup_min_rr.value():.2f}",
            "max_same_direction": int(self.setup_max_same_dir.value()),
            "gate_overrides": merged_ov,
        }
        self.save_setup_btn.set_loading(True)

        def done(result: Any) -> None:
            self.save_setup_btn.set_loading(False)
            if isinstance(result, dict):
                self._setup_config = result
                self._apply_setup_form()
            show_toast(self, "扫盘与机会发现配置已保存", self.context.theme.tokens, level="success")

        def failed(message: str) -> None:
            self.save_setup_btn.set_loading(False)
            show_toast(self, f"保存失败: {message}", self.context.theme.tokens, level="error")

        self.context.fetch_async(lambda client: client.update_setup_config(payload), done, failed)

    def save_agent_config(self) -> None:
        """保存 Agent 调度配置。"""
        symbols = self._normalized_symbols(self.symbols_input.values())
        if not symbols:
            self.schedule_hint.setText("请至少保留一个监控交易对")
            show_toast(self, "请至少保留一个监控交易对", self.context.theme.tokens, level="warning")
            return
        if self._available_symbols:
            available = set(self._available_symbols)
            removed = [s for s in symbols if s not in available]
            if removed:
                msg = f"请先移除交易所中已不存在的交易对：{'、'.join(removed)}"
                self.schedule_hint.setText(msg)
                show_toast(self, msg, self.context.theme.tokens, level="warning")
                return

        payload = {
            **self._agent_config,
            "enabled": self.enabled_toggle.isChecked(),
            "interval_seconds": self.interval_seconds.value(),
            "trade_mode": str(self.trade_mode.currentData() or AgentTradeMode.AUTO.value),
            "max_tool_calls": self.max_tool_calls.value(),
            "symbols": symbols,
        }
        self.save_sched_btn.set_loading(True, "保存中...")

        def done(result: Any) -> None:
            self.save_sched_btn.set_loading(False)
            if not isinstance(result, dict):
                error(self, "保存失败", "后台未返回有效调度配置")
                return
            self._agent_config = result
            self._agent_dirty = False
            self.schedule_hint.setText("调度配置已保存")
            show_toast(self, "Agent 调度配置已保存", self.context.theme.tokens, level="success")
            self.refresh(force=True)

        def failed(message: str) -> None:
            self.save_sched_btn.set_loading(False)
            error(self, "保存失败", message or "请求失败")

        self.context.fetch_async(lambda client: client.update_agent_config(payload), done, failed)

    def save_task_bindings(self) -> None:
        """保存全部任务模型绑定。"""
        bindings = [
            (task_key, str(combo.currentData() or "") or None)
            for task_key, combo in self._task_combos.items()
        ]
        self.save_tasks_btn.set_loading(True, "保存中...")

        def fetch(client: BackendApiClient) -> int:
            for task_key, model_id in bindings:
                client.bind_ai_task(task_key, model_id)
            return len(bindings)

        def done(_count: Any) -> None:
            self.save_tasks_btn.set_loading(False)
            self._tasks_dirty = False
            self.tasks_hint.setText("任务模型绑定已保存")
            show_toast(self, "任务模型绑定已保存", self.context.theme.tokens, level="success")
            self.refresh(force=True)

        def failed(message: str) -> None:
            self.save_tasks_btn.set_loading(False)
            error(self, "保存绑定失败", message or "请求失败")

        self.context.fetch_async(fetch, done, failed)


__all__ = ["AgentConfigPage"]
