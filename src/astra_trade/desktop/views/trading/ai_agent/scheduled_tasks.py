"""AI Agent 页面「定时任务」管理弹窗与单任务报告/提案工作区。"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, QTime, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTextBrowser,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

TEMPLATE_LABELS: dict[str, str] = {
    "custom": "自定义（自由编写）",
    "daily_review": "每日交易复盘",
    "factor_health": "因子健康度",
    "param_audit": "参数审计",
    "risk_anomaly": "风控异常检查",
}

TEMPLATE_DEFAULT_PROMPTS: dict[str, str] = {
    "daily_review": (
        "你是 AstraTrade 量化复盘分析师。下面提供的是系统已精确计算好的 JSON 事实快照，"
        "**严禁自行重新计算或编造任何未出现的数字**。\n\n"
        "事实快照：\n${fact_snapshot}\n\n"
        "请输出简洁专业的中文 Markdown 复盘日报，包含：\n"
        "1. 核心绩效概览（净盈亏、手续费占比、胜率、期望 R、回撤）；\n"
        "2. 分币种/分形态/分周期表现归因；\n"
        "3. 异常止损、滑点偏高或闸门频繁拦截点评；\n"
        "4. 若发现明确改进方向，给出结构化参数/闸门调整建议草案（注明证据与风险，不得声称已生效）。"
    ),
    "factor_health": (
        "你是 AstraTrade 量化研究分析师。请仅依据下列 JSON 事实快照解读因子健康度，禁止编造数值。\n\n"
        "事实快照：\n${fact_snapshot}\n\n"
        "请输出中文 Markdown 周报：\n"
        "1. 有效因子 Top 列表（IC / RankIC / IC_IR / 样本量）；\n"
        "2. 衰减或失效因子预警；\n"
        "3. 建议保留、降权、剔除或补充的特征方向（仅作为待审提案）。"
    ),
    "param_audit": (
        "你是 AstraTrade 量化风控与参数顾问。请仅依据下列 JSON 事实快照完成 13 项入场闸门"
        "（#1~#13）与参数体检，禁止修改公共全局参数 `fee_rate`。\n\n"
        "事实快照：\n${fact_snapshot}\n\n"
        "请输出中文 Markdown 体检报告：\n"
        "1. 模拟盘 vs 实盘成交与盈亏偏差；\n"
        "2. 13 项闸门（按重要程度 P0~P3）拦截漏斗分析；\n"
        "3. 可落地的私有参数调整提案（仅建议，待人工确认后自动写入 `gate_config`）。"
    ),
    "risk_anomaly": (
        "你是 AstraTrade 风险监控助手。系统检测到风险/异动事件，请仅依据以下 JSON 事实快照"
        "输出简明应急简报（不超过 300 字），说明触发原因、影响标的、当前风控状态与建议人工核查动作。\n\n"
        "事实快照：\n${fact_snapshot}"
    ),
}

DEFAULT_REPORT_VARIABLES: tuple[dict[str, str], ...] = (
    {
        "key": "fact_snapshot",
        "placeholder": "${fact_snapshot}",
        "label": "完整事实快照",
        "group": "整包快照",
        "description": "一次插入全部已计算的事实快照 JSON（推荐默认使用）",
        "value_type": "json",
    },
    {
        "key": "template_type",
        "placeholder": "${template_type}",
        "label": "报告模板类型",
        "group": "基础上下文",
        "description": "当前定时任务的模板标识（如 daily_review / custom）",
        "value_type": "string",
    },
    {
        "key": "generated_at",
        "placeholder": "${generated_at}",
        "label": "报告生成时间",
        "group": "基础上下文",
        "description": "按任务时区（UTC+8 / UTC）格式化的可读时间",
        "value_type": "string",
    },
    {
        "key": "scope",
        "placeholder": "${scope}",
        "label": "账户作用域",
        "group": "基础上下文",
        "description": "当前任务绑定的交易所 ID 与账户 ID（JSON）",
        "value_type": "json",
    },
    {
        "key": "recent_signals_count",
        "placeholder": "${recent_signals_count}",
        "label": "近期信号样本数",
        "group": "信号与绩效",
        "description": "近期统计窗口内读取到的机会信号总条数",
        "value_type": "number",
    },
    {
        "key": "signals_performance_4h",
        "placeholder": "${signals_performance_4h}",
        "label": "4 小时绩效汇总",
        "group": "信号与绩效",
        "description": "4h 持有窗口的信号胜率、样本量与期望 R（JSON）",
        "value_type": "json",
    },
    {
        "key": "signals_performance_24h",
        "placeholder": "${signals_performance_24h}",
        "label": "24 小时绩效汇总",
        "group": "信号与绩效",
        "description": "24h 持有窗口的信号胜率、样本量与期望 R（JSON）",
        "value_type": "json",
    },
    {
        "key": "gate_reject_funnel",
        "placeholder": "${gate_reject_funnel}",
        "label": "闸门拦截漏斗",
        "group": "闸门与配置",
        "description": "近期各入场闸门的拦截原因与次数分布（JSON）",
        "value_type": "json",
    },
    {
        "key": "gate_configs",
        "placeholder": "${gate_configs}",
        "label": "闸门当前配置",
        "group": "闸门与配置",
        "description": "当前账户 13 项入场闸门的开关与私有参数快照（JSON）",
        "value_type": "json",
    },
)

_TIMEZONE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Asia/Shanghai", "UTC+8"),
    ("UTC", "UTC"),
)

_REPEAT_OPTIONS: tuple[tuple[str, str], ...] = (
    ("daily", "每天"),
    ("weekdays", "工作日"),
    ("weekly", "每周"),
    ("monthly", "每月 1 号"),
    ("hourly", "每小时"),
    ("custom", "自定义 Cron"),
)

_WEEKDAY_OPTIONS: tuple[tuple[str, str], ...] = (
    ("1", "周一"),
    ("2", "周二"),
    ("3", "周三"),
    ("4", "周四"),
    ("5", "周五"),
    ("6", "周六"),
    ("0", "周日"),
)


def _parse_cron_to_ui(cron_expr: str) -> tuple[str, int, int, str]:
    """将常见 5 段 Cron 解析为 ``(repeat, hour, minute, weekday)``，否则回落 ``custom``。"""
    parts = cron_expr.strip().split()
    if len(parts) != 5:
        return "custom", 9, 0, "1"
    minute, hour, dom, mon, dow = parts
    if minute.isdigit() and hour == "*" and dom == "*" and mon == "*" and dow == "*":
        return "hourly", 0, int(minute) % 60, "1"
    if not (minute.isdigit() and hour.isdigit()):
        return "custom", 9, 0, "1"
    h, m = int(hour) % 24, int(minute) % 60
    if dom == "*" and mon == "*" and dow == "*":
        return "daily", h, m, "1"
    if dom == "*" and mon == "*" and dow == "1-5":
        return "weekdays", h, m, "1"
    if dom == "*" and mon == "*" and dow in {"0", "1", "2", "3", "4", "5", "6"}:
        return "weekly", h, m, dow
    if dom == "1" and mon == "*" and dow == "*":
        return "monthly", h, m, "1"
    return "custom", h, m, "1"

_STATUS_LABELS: dict[str, str] = {
    "succeeded": "已完成",
    "running": "执行中",
    "failed": "失败",
}

_PROPOSAL_STATUS_LABELS: dict[str, str] = {
    "pending": "待确认",
    "applied": "已应用",
    "rejected": "已拒绝",
    "rolled_back": "已回滚",
}


def _fmt_ts(ts_ms: int | None) -> str:
    """将 UTC 毫秒时间戳格式化为本地易读时间。"""
    if not ts_ms:
        return "—"
    try:
        return datetime.fromtimestamp(ts_ms / 1000.0).strftime("%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError):
        return "—"


class InsertVariableDialog(QDialog):
    """报告提示词参数选择弹框：支持搜索、分组浏览、单/多选勾选与双击快速插入。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        variables: list[dict[str, Any]] | None = None,
    ) -> None:
        """初始化参数选择弹框；未传入时使用本地默认元数据兜底。"""
        super().__init__(parent)
        self._variables: list[dict[str, str]] = [
            {
                "key": str(v.get("key") or ""),
                "placeholder": str(v.get("placeholder") or f"${{{v.get('key') or ''}}}"),
                "label": str(v.get("label") or v.get("key") or ""),
                "group": str(v.get("group") or "其他"),
                "description": str(v.get("description") or ""),
                "value_type": str(v.get("value_type") or "string"),
            }
            for v in (variables if variables else list(DEFAULT_REPORT_VARIABLES))
            if v.get("key")
        ]
        self._selected_placeholders: list[str] = []
        self._checked_keys: set[str] = set()

        self.setWindowTitle("插入报告参数")
        self.setMinimumSize(540, 440)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("搜索参数名、中文说明或占位符（例如：闸门 / 24h）...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedHeight(34)
        self.search_edit.textChanged.connect(self._rebuild_list)
        root.addWidget(self.search_edit)

        hint = QLabel("勾选一个或多个参数后点击「插入」，或直接双击任意参数立即插入到光标处。", self)
        hint.setObjectName("FieldHint")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.var_list = QListWidget(self)
        self.var_list.setAlternatingRowColors(False)
        self.var_list.itemChanged.connect(self._on_item_changed)
        self.var_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.var_list.currentItemChanged.connect(self._on_current_item_changed)
        root.addWidget(self.var_list, 1)

        self.preview_label = QLabel("待插入：未选择参数（点击确定将插入当前高亮项）", self)
        self.preview_label.setObjectName("FieldHint")
        self.preview_label.setWordWrap(True)
        root.addWidget(self.preview_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok,
            self,
        )
        self.insert_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if self.insert_btn is not None:
            self.insert_btn.setText("插入")
        cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel_btn is not None:
            cancel_btn.setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._rebuild_list("")

    def _rebuild_list(self, query: str) -> None:
        q = query.strip().lower()
        self.var_list.blockSignals(True)
        self.var_list.clear()
        grouped: dict[str, list[dict[str, str]]] = {}
        for var in self._variables:
            haystack = " ".join(
                (var["key"], var["placeholder"], var["label"], var["group"], var["description"])
            ).lower()
            if q and q not in haystack:
                continue
            grouped.setdefault(var["group"], []).append(var)

        first_selectable: QListWidgetItem | None = None
        for group_name, items in grouped.items():
            header = QListWidgetItem(f"── {group_name} ──")
            header.setFlags(Qt.ItemFlag.NoItemFlags)
            header.setData(Qt.ItemDataRole.UserRole, None)
            self.var_list.addItem(header)
            for var in items:
                type_tag = var["value_type"].upper()
                text = f"{var['label']}   {var['placeholder']}   [{type_tag}]\n{var['description']}"
                item = QListWidgetItem(text)
                item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsUserCheckable
                )
                item.setCheckState(
                    Qt.CheckState.Checked
                    if var["key"] in self._checked_keys
                    else Qt.CheckState.Unchecked
                )
                item.setData(Qt.ItemDataRole.UserRole, var["placeholder"])
                item.setData(Qt.ItemDataRole.UserRole + 1, var["key"])
                self.var_list.addItem(item)
                if first_selectable is None:
                    first_selectable = item
        if first_selectable is not None:
            self.var_list.setCurrentItem(first_selectable)
        self.var_list.blockSignals(False)
        self._update_preview()

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        key = item.data(Qt.ItemDataRole.UserRole + 1)
        if not isinstance(key, str) or not key:
            return
        if item.checkState() == Qt.CheckState.Checked:
            self._checked_keys.add(key)
        else:
            self._checked_keys.discard(key)
        self._update_preview()

    def _on_current_item_changed(
        self,
        _current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        self._update_preview()

    def _on_item_double_clicked(self, item: QListWidgetItem) -> None:
        placeholder = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(placeholder, str) and placeholder:
            self._selected_placeholders = [placeholder]
            self.accept()

    def _current_placeholders(self) -> list[str]:
        if self._checked_keys:
            return [v["placeholder"] for v in self._variables if v["key"] in self._checked_keys]
        cur = self.var_list.currentItem()
        if cur is not None:
            ph = cur.data(Qt.ItemDataRole.UserRole)
            if isinstance(ph, str) and ph:
                return [ph]
        return []

    def _update_preview(self) -> None:
        chosen = self._current_placeholders()
        if not chosen:
            self.preview_label.setText("待插入：未找到匹配参数")
            return
        mode = f"已勾选 {len(self._checked_keys)} 项" if self._checked_keys else "当前高亮项"
        self.preview_label.setText(f"待插入（{mode}）：{'  '.join(chosen)}")

    def _on_accept(self) -> None:
        chosen = self._current_placeholders()
        if not chosen:
            QMessageBox.warning(self, "提示", "请先选择要插入的参数。")
            return
        self._selected_placeholders = chosen
        self.accept()

    def selected_placeholders(self) -> list[str]:
        """返回用户确认插入的占位符列表（按定义顺序）。"""
        return list(self._selected_placeholders)


class ScheduledTaskDialog(QDialog):
    """新建或编辑定时任务对话框：支持可视化调度、模板一键填入可编辑提示词与自定义内容。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        task: dict[str, Any] | None = None,
        variables: list[dict[str, Any]] | None = None,
        models: list[dict[str, Any]] | None = None,
    ) -> None:
        """初始化表单；传入 ``task`` 时为编辑模式。"""
        super().__init__(parent)
        self._task = task
        self._variables = variables
        self._models = list(models or [])
        self._initializing = True
        self.setWindowTitle("编辑定时任务" if task else "新建定时任务")
        self.setMinimumWidth(620)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(12)

        # 任务名称
        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText("输入任务名称（例如：每日交易复盘）")
        self.name_edit.setFixedHeight(36)
        root.addWidget(self.name_edit)

        # 大段提示词编辑卡（顶部：模板一键填入 + 只读安全徽章）
        prompt_card = QFrame(self)
        prompt_card.setObjectName("SubCard")
        p_layout = QVBoxLayout(prompt_card)
        p_layout.setContentsMargins(12, 10, 12, 10)
        p_layout.setSpacing(8)

        tpl_bar = QHBoxLayout()
        tpl_bar.setSpacing(8)
        tpl_label = QLabel("模板：", prompt_card)
        self.template_combo = QComboBox(prompt_card)
        for code, label in TEMPLATE_LABELS.items():
            self.template_combo.addItem(label, code)
        self.template_combo.currentIndexChanged.connect(self._on_template_changed)
        tpl_bar.addWidget(tpl_label)
        tpl_bar.addWidget(self.template_combo)
        self.insert_var_btn = QPushButton("+ 插入参数", prompt_card)
        self.insert_var_btn.setObjectName("Ghost")
        self.insert_var_btn.setProperty("compact", "true")
        self.insert_var_btn.setFixedHeight(30)
        self.insert_var_btn.setToolTip("打开参数选择框，将报告占位符插入到提示词光标位置")
        self.insert_var_btn.clicked.connect(self._open_insert_variable_dialog)
        tpl_bar.addWidget(self.insert_var_btn)
        tpl_bar.addStretch(1)

        safety_pill = QLabel("只读分析 · 仅生成提案（≤ L1）", prompt_card)
        safety_pill.setObjectName("MetaPill")
        safety_pill.setToolTip(
            "定时任务在无人值守场景下硬锁定 ≤ L1 权限，不会自动修改线上参数或下单；"
            "生成的提案需人工确认后生效，并支持一键回滚。"
        )
        tpl_bar.addWidget(safety_pill)
        p_layout.addLayout(tpl_bar)

        self.prompt_edit = QPlainTextEdit(prompt_card)
        self.prompt_edit.setPlaceholderText(
            "添加提示词（选择上方内置模板会自动填入，可直接修改；"
            "支持 ${fact_snapshot} 占位符，留空自动附在末尾）"
        )
        self.prompt_edit.setMinimumHeight(220)
        p_layout.addWidget(self.prompt_edit)

        prompt_hint = QLabel(
            "提示：选择内置模板会自动填入提示词框；可点击「+ 插入参数」插入字段占位符；"
            "若正文未包含任何占位符，执行时自动在末尾附带完整事实快照。",
            prompt_card,
        )
        prompt_hint.setWordWrap(True)
        prompt_hint.setObjectName("FieldHint")
        p_layout.addWidget(prompt_hint)
        root.addWidget(prompt_card)

        # 模型选择行（仅展示已启用且所属供应商已启用的模型）
        model_row = QHBoxLayout()
        model_row.setSpacing(8)
        model_lbl = QLabel("模型：", self)
        self.model_combo = QComboBox(self)
        self.model_combo.setFixedHeight(32)
        self.model_combo.addItem("跟随默认模型", "")
        for m in self._models:
            if not m.get("enabled", True) or not m.get("provider_enabled", True):
                continue
            mid = str(m.get("model_id") or "").strip()
            if not mid:
                continue
            label = str(m.get("label") or m.get("display_name") or m.get("model_name") or mid)
            prov = str(m.get("provider_name") or "").strip()
            text = f"{label} · {prov}" if prov else label
            if m.get("is_default"):
                text = f"{text} · 默认"
            self.model_combo.addItem(text, mid)
        model_row.addWidget(model_lbl, 0)
        model_row.addWidget(self.model_combo, 1)
        root.addLayout(model_row)

        # 可视化调度三联行
        sched_row = QHBoxLayout()
        sched_row.setSpacing(8)

        self.repeat_combo = QComboBox(self)
        for code, label in _REPEAT_OPTIONS:
            self.repeat_combo.addItem(f"重复：{label}", code)
        self.repeat_combo.setFixedHeight(32)
        self.repeat_combo.currentIndexChanged.connect(self._sync_schedule_visibility)

        self.weekday_combo = QComboBox(self)
        for code, label in _WEEKDAY_OPTIONS:
            self.weekday_combo.addItem(label, code)
        self.weekday_combo.setFixedHeight(32)

        self.time_edit = QTimeEdit(self)
        self.time_edit.setDisplayFormat("HH:mm")
        self.time_edit.setTime(QTime(9, 0))
        self.time_edit.setMinimumWidth(96)
        self.time_edit.setFixedHeight(32)

        self.tz_combo = QComboBox(self)
        for tz_code, tz_label in _TIMEZONE_OPTIONS:
            self.tz_combo.addItem(tz_label, tz_code)
        self.tz_combo.setMinimumWidth(120)
        self.tz_combo.setFixedHeight(32)
        self.tz_combo.setToolTip("调度时区（与 K 线时间口径一致：UTC+8 / UTC）")

        sched_row.addWidget(self.repeat_combo, 1)
        sched_row.addWidget(self.weekday_combo, 0)
        sched_row.addWidget(self.time_edit, 0)
        sched_row.addWidget(self.tz_combo, 0)
        root.addLayout(sched_row)

        # 自定义 Cron 行（仅 repeat=custom 时显示）
        self.cron_row = QWidget(self)
        cron_layout = QHBoxLayout(self.cron_row)
        cron_layout.setContentsMargins(0, 0, 0, 0)
        cron_layout.setSpacing(8)
        cron_lbl = QLabel("Cron 表达式：", self.cron_row)
        self.cron_edit = QLineEdit(self.cron_row)
        self.cron_edit.setPlaceholderText("0 9 * * *")
        self.cron_edit.setText("0 9 * * *")
        self.cron_edit.setFixedHeight(32)
        cron_layout.addWidget(cron_lbl)
        cron_layout.addWidget(self.cron_edit, 1)
        root.addWidget(self.cron_row)

        # 底部操作行
        footer = QHBoxLayout()
        self.enabled_check = QCheckBox("启用定时自动执行", self)
        self.enabled_check.setChecked(True)
        footer.addWidget(self.enabled_check)
        footer.addStretch(1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save,
            self,
        )
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        if save_btn is not None:
            save_btn.setText("保存" if task else "创建")
        cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel_btn is not None:
            cancel_btn.setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        footer.addWidget(buttons)
        root.addLayout(footer)

        if task is not None:
            self.name_edit.setText(str(task.get("name") or ""))
            tpl = str(task.get("template_type") or "custom")
            idx = self.template_combo.findData(tpl)
            if idx >= 0:
                self.template_combo.setCurrentIndex(idx)
            raw_cron = str(task.get("cron_expr") or "0 9 * * *")
            self.cron_edit.setText(raw_cron)
            repeat, h, m, dow = _parse_cron_to_ui(raw_cron)
            r_idx = self.repeat_combo.findData(repeat)
            if r_idx >= 0:
                self.repeat_combo.setCurrentIndex(r_idx)
            self.time_edit.setTime(QTime(h, m))
            w_idx = self.weekday_combo.findData(dow)
            if w_idx >= 0:
                self.weekday_combo.setCurrentIndex(w_idx)
            tz_val = str(task.get("timezone") or "Asia/Shanghai")
            tz_idx = self.tz_combo.findData(tz_val)
            if tz_idx < 0:
                self.tz_combo.addItem(tz_val, tz_val)
                tz_idx = self.tz_combo.count() - 1
            self.tz_combo.setCurrentIndex(tz_idx)
            saved_mid = str(task.get("model_id") or "").strip()
            m_idx = self.model_combo.findData(saved_mid)
            self.model_combo.setCurrentIndex(m_idx if m_idx >= 0 else 0)
            self.enabled_check.setChecked(bool(task.get("enabled", True)))
            existing_prompt = str(task.get("prompt_override") or "")
            if not existing_prompt and tpl in TEMPLATE_DEFAULT_PROMPTS:
                existing_prompt = TEMPLATE_DEFAULT_PROMPTS[tpl]
            self.prompt_edit.setPlainText(existing_prompt)
        else:
            # 默认选中每日交易复盘并自动填入可编辑提示词
            idx = self.template_combo.findData("daily_review")
            if idx >= 0:
                self.template_combo.setCurrentIndex(idx)
            self.prompt_edit.setPlainText(TEMPLATE_DEFAULT_PROMPTS["daily_review"])

        self._initializing = False
        self._sync_schedule_visibility()

    def _open_insert_variable_dialog(self) -> None:
        """打开参数选择弹框，并将选中占位符插入到提示词光标位置。"""
        dlg = InsertVariableDialog(self, variables=self._variables)
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        self.insert_placeholders(dlg.selected_placeholders())

    def insert_placeholders(self, placeholders: list[str]) -> None:
        """在提示词编辑框当前光标位置插入一个或多个占位符并保持焦点。"""
        items = [p.strip() for p in placeholders if p and p.strip()]
        if not items:
            return
        text = items[0] if len(items) == 1 else "\n".join(items)
        cursor = self.prompt_edit.textCursor()
        cursor.insertText(text)
        self.prompt_edit.setTextCursor(cursor)
        self.prompt_edit.setFocus()

    def _on_template_changed(self) -> None:
        """切换内置模板时自动把模板正文填入提示词框；切回自定义时清空。"""
        if self._initializing:
            return
        tpl = str(self.template_combo.currentData() or "custom")
        if tpl in TEMPLATE_DEFAULT_PROMPTS:
            self.prompt_edit.setPlainText(TEMPLATE_DEFAULT_PROMPTS[tpl])
            if not self.name_edit.text().strip():
                self.name_edit.setText(TEMPLATE_LABELS.get(tpl, ""))
        else:
            self.prompt_edit.clear()

    def _sync_schedule_visibility(self) -> None:
        repeat = str(self.repeat_combo.currentData() or "daily")
        self.weekday_combo.setVisible(repeat == "weekly")
        self.time_edit.setVisible(repeat not in {"hourly", "custom"})
        self.cron_row.setVisible(repeat == "custom")

    def _build_cron_expr(self) -> str:
        repeat = str(self.repeat_combo.currentData() or "daily")
        if repeat == "custom":
            return self.cron_edit.text().strip()
        t = self.time_edit.time()
        h, m = t.hour(), t.minute()
        if repeat == "hourly":
            return f"{m} * * * *"
        if repeat == "weekdays":
            return f"{m} {h} * * 1-5"
        if repeat == "weekly":
            dow = str(self.weekday_combo.currentData() or "1")
            return f"{m} {h} * * {dow}"
        if repeat == "monthly":
            return f"{m} {h} 1 * *"
        return f"{m} {h} * * *"

    def _on_accept(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "提示", "请输入任务名称。")
            return
        if not self._build_cron_expr():
            QMessageBox.warning(self, "提示", "请输入 Cron 表达式。")
            return
        self.accept()

    def payload(self) -> dict[str, Any]:
        """导出符合 ``/api/reports/tasks`` 契约的表单字典。"""
        return {
            "name": self.name_edit.text().strip(),
            "template_type": str(self.template_combo.currentData() or "custom"),
            "model_id": str(self.model_combo.currentData() or ""),
            "cron_expr": self._build_cron_expr(),
            "timezone": str(self.tz_combo.currentData() or "Asia/Shanghai"),
            "enabled": self.enabled_check.isChecked(),
            "prompt_override": self.prompt_edit.toPlainText().strip(),
        }


class ScheduledTaskView(QWidget):
    """右侧「定时任务」详情工作区：独立展示单个任务的执行历史、报告与提案审批。"""

    run_requested = Signal(str)
    edit_requested = Signal(str)
    delete_requested = Signal(str)
    toggle_enabled_requested = Signal(str, bool)
    proposal_decision_requested = Signal(str, str, str)  # run_id, proposal_id, action
    proposal_rollback_requested = Signal(str, str)  # run_id, proposal_id

    def __init__(self, parent: QWidget | None = None) -> None:
        """初始化工作区控件。"""
        super().__init__(parent)
        self._task: dict[str, Any] | None = None
        self._runs: list[dict[str, Any]] = []
        self._active_run_id = ""
        self._snapshot_visible = False
        self._is_running = False
        self._saved_meta_text = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # 空态引导
        self.empty_label = QLabel(
            "暂无定时任务。\n点击左侧「+ 新建任务」创建每日复盘、因子健康度或参数审计任务。",
            self,
        )
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setObjectName("FieldHint")
        layout.addWidget(self.empty_label, 1)

        # 主内容容器
        self.content = QWidget(self)
        c_layout = QVBoxLayout(self.content)
        c_layout.setContentsMargins(0, 0, 0, 0)
        c_layout.setSpacing(8)

        # 头部条
        header = QHBoxLayout()
        header.setSpacing(8)
        self.title_label = QLabel("", self.content)
        self.title_label.setObjectName("SectionTitle")
        self.template_badge = QLabel("", self.content)
        self.template_badge.setObjectName("MetaPill")
        self.model_badge = QLabel("", self.content)
        self.model_badge.setObjectName("MetaPill")
        self.cron_badge = QLabel("", self.content)
        self.cron_badge.setObjectName("MetaPillMono")
        self.enabled_switch = QCheckBox("启用", self.content)
        self.enabled_switch.toggled.connect(self._on_toggle_enabled)

        self.edit_button = QPushButton("编辑", self.content)
        self.edit_button.setObjectName("Ghost")
        self.edit_button.setProperty("compact", "true")
        self.edit_button.setFixedHeight(30)
        self.edit_button.clicked.connect(self._on_edit)

        self.delete_button = QPushButton("删除", self.content)
        self.delete_button.setObjectName("Ghost")
        self.delete_button.setProperty("compact", "true")
        self.delete_button.setFixedHeight(30)
        self.delete_button.clicked.connect(self._on_delete)

        self.run_now_button = QPushButton("立即执行", self.content)
        self.run_now_button.setObjectName("Primary")
        self.run_now_button.setProperty("compact", "true")
        self.run_now_button.setFixedHeight(30)
        self.run_now_button.clicked.connect(self._on_run_now)

        header.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.template_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.model_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.cron_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addStretch(1)
        header.addWidget(self.enabled_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.edit_button, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.delete_button, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.run_now_button, 0, Qt.AlignmentFlag.AlignVCenter)
        c_layout.addLayout(header)

        divider = QFrame(self.content)
        divider.setObjectName("HLine")
        divider.setFixedHeight(1)
        c_layout.addWidget(divider)

        self.loading_bar = QProgressBar(self.content)
        self.loading_bar.setRange(0, 0)
        self.loading_bar.setTextVisible(False)
        self.loading_bar.setFixedHeight(3)
        self.loading_bar.hide()
        c_layout.addWidget(self.loading_bar)

        # 执行历史（左）+ 报告预览与提案（右）
        splitter = QSplitter(Qt.Orientation.Horizontal, self.content)
        splitter.setHandleWidth(6)

        runs_wrap = QWidget(splitter)
        runs_layout = QVBoxLayout(runs_wrap)
        runs_layout.setContentsMargins(0, 0, 0, 0)
        runs_layout.setSpacing(6)
        runs_title = QLabel("执行历史", runs_wrap)
        runs_title.setObjectName("FieldHint")
        self.runs_list = QListWidget(runs_wrap)
        self.runs_list.setMinimumWidth(190)
        self.runs_list.setMaximumWidth(250)
        self.runs_list.currentRowChanged.connect(self._on_run_row_changed)
        runs_layout.addWidget(runs_title)
        runs_layout.addWidget(self.runs_list, 1)
        splitter.addWidget(runs_wrap)

        detail_scroll = QScrollArea(splitter)
        detail_scroll.setWidgetResizable(True)
        detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        detail_body = QWidget(detail_scroll)
        d_layout = QVBoxLayout(detail_body)
        d_layout.setContentsMargins(8, 0, 4, 0)
        d_layout.setSpacing(10)

        meta_row = QHBoxLayout()
        self.run_meta_label = QLabel("暂无执行记录，点击右上角「立即执行」生成首份报告。", detail_body)
        self.run_meta_label.setObjectName("FieldHint")
        self.snapshot_toggle_btn = QPushButton("查看事实快照", detail_body)
        self.snapshot_toggle_btn.setObjectName("LinkButton")
        self.snapshot_toggle_btn.clicked.connect(self._toggle_snapshot)
        self.snapshot_toggle_btn.hide()
        meta_row.addWidget(self.run_meta_label, 1)
        meta_row.addWidget(self.snapshot_toggle_btn, 0)
        d_layout.addLayout(meta_row)

        self.snapshot_view = QPlainTextEdit(detail_body)
        self.snapshot_view.setReadOnly(True)
        self.snapshot_view.setFixedHeight(160)
        self.snapshot_view.hide()
        d_layout.addWidget(self.snapshot_view)

        self.report_browser = QTextBrowser(detail_body)
        self.report_browser.setReadOnly(True)
        self.report_browser.setOpenExternalLinks(True)
        self.report_browser.setMinimumHeight(260)
        d_layout.addWidget(self.report_browser, 1)

        # 提案审批区
        self.proposals_header = QLabel("参数/闸门调整提案", detail_body)
        self.proposals_header.setObjectName("SectionTitle")
        self.proposals_header.hide()
        d_layout.addWidget(self.proposals_header)

        self.proposals_container = QWidget(detail_body)
        self._proposals_layout = QVBoxLayout(self.proposals_container)
        self._proposals_layout.setContentsMargins(0, 0, 0, 0)
        self._proposals_layout.setSpacing(8)
        d_layout.addWidget(self.proposals_container)
        d_layout.addStretch(0)

        detail_scroll.setWidget(detail_body)
        splitter.addWidget(detail_scroll)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        c_layout.addWidget(splitter, 1)

        layout.addWidget(self.content, 1)
        self.content.hide()

    def set_task(
        self,
        task: dict[str, Any] | None,
        runs: list[dict[str, Any]] | None = None,
        *,
        select_run_id: str = "",
        models: list[dict[str, Any]] | None = None,
    ) -> None:
        """切换当前展示的定时任务及其执行历史列表。"""
        self._task = task
        self._runs = list(runs or [])
        if task is None:
            self.content.hide()
            self.empty_label.show()
            return
        self.empty_label.hide()
        self.content.show()

        self.title_label.setText(str(task.get("name") or "未命名任务"))
        tpl = str(task.get("template_type") or "daily_review")
        self.template_badge.setText(TEMPLATE_LABELS.get(tpl, tpl))
        bound_mid = str(task.get("model_id") or "").strip()
        if bound_mid:
            matched = next(
                (m for m in (models or []) if str(m.get("model_id") or "") == bound_mid),
                None,
            )
            if matched is not None:
                m_lbl = str(
                    matched.get("label") or matched.get("model_name") or bound_mid
                ).strip()
            else:
                m_lbl = bound_mid
            self.model_badge.setText(m_lbl)
        else:
            self.model_badge.setText("默认模型")
        self.cron_badge.setText(
            f"{task.get('cron_expr') or '—'} · {task.get('timezone') or 'Asia/Shanghai'}"
        )
        self.enabled_switch.blockSignals(True)
        self.enabled_switch.setChecked(bool(task.get("enabled", True)))
        self.enabled_switch.blockSignals(False)

        self.runs_list.blockSignals(True)
        self.runs_list.clear()
        target_row = 0 if self._runs else -1
        for idx, run in enumerate(self._runs):
            rid = str(run.get("run_id") or "")
            status = _STATUS_LABELS.get(str(run.get("status") or ""), str(run.get("status") or ""))
            src = "手动" if run.get("trigger_source") == "manual" else "定时"
            text = f"{_fmt_ts(run.get('created_at_ms'))} · {src} · {status}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, rid)
            self.runs_list.addItem(item)
            if select_run_id and rid == select_run_id:
                target_row = idx
        self.runs_list.blockSignals(False)
        if target_row >= 0:
            self.runs_list.setCurrentRow(target_row)
            self._render_run(self._runs[target_row])
        else:
            self._render_run(None)

    def _on_run_row_changed(self, row: int) -> None:
        if 0 <= row < len(self._runs):
            self._render_run(self._runs[row])
        else:
            self._render_run(None)

    def _render_run(self, run: dict[str, Any] | None) -> None:
        self._clear_proposals()
        if run is None:
            self._active_run_id = ""
            self._saved_meta_text = "暂无执行记录，点击右上角「立即执行」生成首份报告。"
            self.run_meta_label.setText(
                "正在生成报告，调用 LLM 解读中…" if self._is_running else self._saved_meta_text
            )
            self.snapshot_toggle_btn.hide()
            self.snapshot_view.hide()
            self.report_browser.setMarkdown("")
            self.proposals_header.hide()
            return
        self._active_run_id = str(run.get("run_id") or "")
        status = _STATUS_LABELS.get(str(run.get("status") or ""), str(run.get("status") or ""))
        src = "手动触发" if run.get("trigger_source") == "manual" else "Cron 定时"
        latency = int(run.get("latency_ms") or 0)
        tokens = int(run.get("tokens_used") or 0)
        model = str(run.get("model") or "事实快照渲染")
        self._saved_meta_text = (
            f"{_fmt_ts(run.get('created_at_ms'))} · {src} · {status} · "
            f"{model} · {latency}ms · {tokens} tokens"
        )
        self.run_meta_label.setText(
            "正在生成报告，调用 LLM 解读中…" if self._is_running else self._saved_meta_text
        )
        snap = run.get("fact_snapshot") or {}
        if snap:
            self.snapshot_view.setPlainText(json.dumps(snap, ensure_ascii=False, indent=2))
            self.snapshot_toggle_btn.show()
            self.snapshot_view.setVisible(self._snapshot_visible)
        else:
            self.snapshot_toggle_btn.hide()
            self.snapshot_view.hide()

        summary_md = str(run.get("summary_md") or "").strip()
        if not summary_md and run.get("error"):
            summary_md = f"**执行失败**\n\n```\n{run['error']}\n```"
        self.report_browser.setMarkdown(summary_md)

        proposals = run.get("proposals")
        if isinstance(proposals, list) and proposals:
            self.proposals_header.show()
            for prop in proposals:
                if isinstance(prop, dict):
                    self._add_proposal_card(self._active_run_id, prop)
        else:
            self.proposals_header.hide()

    def _clear_proposals(self) -> None:
        while self._proposals_layout.count():
            child = self._proposals_layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.deleteLater()

    def _add_proposal_card(self, run_id: str, prop: dict[str, Any]) -> None:
        card = QFrame(self.proposals_container)
        card.setObjectName("SubCard")
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(12, 10, 12, 10)
        c_layout.setSpacing(6)

        prop_id = str(prop.get("proposal_id") or "")
        status = str(prop.get("status") or "pending")
        status_text = _PROPOSAL_STATUS_LABELS.get(status, status)
        target = str(prop.get("target") or "")
        gate_code = str(prop.get("gate_code") or "")
        title = f"{target}" + (f" · {gate_code}" if gate_code else "") + f"   [{status_text}]"
        title_lbl = QLabel(title, card)
        title_lbl.setObjectName("CardTitle")
        c_layout.addWidget(title_lbl)

        diff_lines = []
        for diff in prop.get("diff") or []:
            if isinstance(diff, dict):
                diff_lines.append(f"- {diff.get('field')}: {diff.get('old')} → {diff.get('new')}")
        if diff_lines:
            diff_lbl = QLabel("\n".join(diff_lines), card)
            diff_lbl.setObjectName("MonoText")
            diff_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            c_layout.addWidget(diff_lbl)

        reason = str(prop.get("reason") or "").strip()
        if reason:
            reason_lbl = QLabel(f"依据：{reason}", card)
            reason_lbl.setWordWrap(True)
            reason_lbl.setObjectName("FieldHint")
            c_layout.addWidget(reason_lbl)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        if status == "pending":
            reject_btn = QPushButton("拒绝", card)
            reject_btn.setObjectName("Ghost")
            reject_btn.setFixedHeight(28)
            reject_btn.clicked.connect(
                self._make_decision_cb(run_id, prop_id, "reject")
            )
            apply_btn = QPushButton("确认应用", card)
            apply_btn.setObjectName("Primary")
            apply_btn.setFixedHeight(28)
            apply_btn.clicked.connect(
                self._make_decision_cb(run_id, prop_id, "apply")
            )
            btn_row.addWidget(reject_btn)
            btn_row.addWidget(apply_btn)
        elif status == "applied" and prop.get("change_log_id") is not None:
            rb_btn = QPushButton("一键回滚", card)
            rb_btn.setObjectName("Ghost")
            rb_btn.setFixedHeight(28)
            rb_btn.clicked.connect(
                lambda _checked=False, r=run_id, p=prop_id: self.proposal_rollback_requested.emit(
                    r, p
                )
            )
            btn_row.addWidget(rb_btn)
        c_layout.addLayout(btn_row)
        self._proposals_layout.addWidget(card)

    def _make_decision_cb(
        self, run_id: str, prop_id: str, action: str
    ) -> Callable[..., None]:
        def _cb(_checked: bool = False) -> None:
            self.proposal_decision_requested.emit(run_id, prop_id, action)

        return _cb

    def _toggle_snapshot(self) -> None:
        self._snapshot_visible = not self._snapshot_visible
        self.snapshot_view.setVisible(self._snapshot_visible)
        self.snapshot_toggle_btn.setText(
            "隐藏事实快照" if self._snapshot_visible else "查看事实快照"
        )

    def _on_toggle_enabled(self, checked: bool) -> None:
        if self._task is not None:
            self.toggle_enabled_requested.emit(str(self._task["task_id"]), checked)

    def _on_edit(self) -> None:
        if self._task is not None:
            self.edit_requested.emit(str(self._task["task_id"]))

    def _on_delete(self) -> None:
        if self._task is not None:
            self.delete_requested.emit(str(self._task["task_id"]))

    def set_running(self, running: bool) -> None:
        """切换当前任务的执行 loading 状态（禁用重复点击并显示进度条）。"""
        self._is_running = bool(running)
        self.loading_bar.setVisible(self._is_running)
        self.run_now_button.setEnabled(not self._is_running)
        self.run_now_button.setText("执行中…" if self._is_running else "立即执行")
        self.edit_button.setEnabled(not self._is_running)
        self.delete_button.setEnabled(not self._is_running)
        self.enabled_switch.setEnabled(not self._is_running)
        if self._is_running:
            self.run_meta_label.setText("正在生成报告，调用 LLM 解读中…")
        elif self._saved_meta_text:
            self.run_meta_label.setText(self._saved_meta_text)

    def is_running(self) -> bool:
        """返回当前任务是否正处于执行 loading 中。"""
        return self._is_running

    def _on_run_now(self) -> None:
        if self._task is not None and not self._is_running:
            self.run_requested.emit(str(self._task["task_id"]))


__all__ = [
    "DEFAULT_REPORT_VARIABLES",
    "TEMPLATE_LABELS",
    "InsertVariableDialog",
    "ScheduledTaskDialog",
    "ScheduledTaskView",
]
