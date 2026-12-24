"""策略详情抽屉（对话框形式）。"""

from __future__ import annotations

from decimal import InvalidOperation
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.common.utils.money import clean_decimal, format_decimal
from astra_trade.desktop.components.common.data_table import Column, DataTable
from astra_trade.desktop.components.common.forms import (
    Field,
    FieldGrid,
    SectionLabel,
    dialog_header,
)
from astra_trade.desktop.styles.tokens import ThemeTokens
from astra_trade.desktop.utils.formatting import decimal_text, time_text
from astra_trade.desktop.utils.labels import (
    AGENT_ACTION,
    DIRECTION,
    EVENT_TYPE,
    GRID_MODE,
    PROCESS_STATE,
    RECORD_STATUS,
    STRATEGY_MODE,
    STRATEGY_SOURCE,
    STRATEGY_STATUS,
    TAKE_PROFIT_MODE,
    code_label,
)


class StrategyDetailDialog(QDialog):
    """展示策略概览、参数与执行日志。"""

    def __init__(
        self,
        detail: dict[str, Any],
        tokens: ThemeTokens,
        parent: QWidget | None = None,
    ) -> None:
        """创建详情对话框。"""
        super().__init__(parent)
        self.setWindowTitle(f"策略详情 - {detail.get('name', '')}")
        self.resize(780, 600)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        dialog_header(
            layout,
            str(detail.get("name") or "策略详情"),
            f"{detail.get('symbol')} · "
            f"{code_label(STRATEGY_MODE, detail.get('mode'))} · "
            f"状态 {_status_label(detail.get('status'))} · "
            f"预算 {decimal_text(detail.get('budget'))} · "
            f"占用 {decimal_text(detail.get('occupied_notional'))}",
            self,
        )
        source = str(detail.get("source") or "MANUAL")
        code = QLabel(f"策略编码：{detail.get('strategy_id') or '--'}", self)
        code.setWordWrap(True)
        code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        code.setToolTip("与日志、风控事件、AI 决策对账时使用该编码")
        layout.addWidget(code)
        source_text = f"创建来源：{code_label(STRATEGY_SOURCE, source)}"
        source_label = QLabel(source_text, self)
        source_label.setWordWrap(True)
        layout.addWidget(source_label)
        time_label = QLabel(
            f"创建时间：{time_text(detail.get('created_at_ms'))} · "
            f"更新时间：{time_text(detail.get('updated_at_ms'))}",
            self,
        )
        time_label.setWordWrap(True)
        layout.addWidget(time_label)
        if source == "AGENT":
            provenance = QLabel(
                f"运行 ID：{detail.get('source_execution_id') or '--'} · "
                f"决策 ID：{detail.get('source_decision_id') or '--'}",
                self,
            )
            provenance.setWordWrap(True)
            layout.addWidget(provenance)
        take_profit_mode = _take_profit_mode(detail)
        monitored = _agent_monitored(detail)
        status = str(detail.get("status") or "")
        # 已停止的策略不再进入 Agent 监控轮次，仅在展示层标识，不改 Worker 语义。
        monitor_text = (
            "已停止" if status in {"stopped", "stopping"} else ("监控中" if monitored else "未纳入")
        )
        take_profit_label = QLabel(
            f"止盈模式：{code_label(TAKE_PROFIT_MODE, take_profit_mode)} · "
            f"Agent 监控：{monitor_text}",
            self,
        )
        take_profit_label.setWordWrap(True)
        layout.addWidget(take_profit_label)
        health = str(detail.get("health") or "")
        if health:
            health_label = QLabel(
                f"引擎健康：{code_label(PROCESS_STATE, health)} · "
                f"挂单数：{detail.get('open_order_count', 0)} · "
                f"网格代次：{detail.get('generation') or '--'}",
                self,
            )
            health_label.setWordWrap(True)
            layout.addWidget(health_label)
        if detail.get("error"):
            error_label = QLabel(f"错误：{detail['error']}", self)
            error_label.setObjectName("ErrorBanner")
            error_label.setWordWrap(True)
            layout.addWidget(error_label)

        tabs = QTabWidget(self)
        tabs.addTab(
            _build_params_tab(detail, source, take_profit_mode, monitor_text, self),
            "参数",
        )

        decisions = DataTable(
            [
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("动作", resize=QHeaderView.ResizeMode.Fixed, width=90),
                Column("方向", resize=QHeaderView.ResizeMode.Fixed, width=70),
                Column("置信度", resize=QHeaderView.ResizeMode.Fixed, width=80),
                Column("决策依据"),
            ],
            self,
            sortable=False,
        )
        rows = [
            [
                time_text(item.get("created_at_ms")),
                AGENT_ACTION.get(str(item.get("action") or ""), "观察"),
                DIRECTION.get(str(item.get("direction") or ""), "--"),
                _confidence_text(item.get("confidence")),
                item.get("reason") or "--",
            ]
            for item in _decision_rows(detail)
        ]
        decisions.set_rows(rows)
        if not rows:
            decisions.set_empty_state("暂无 AI 决策", "只展示决策记录中明确指向本策略的分析结果")
        tabs.addTab(decisions, "AI 决策")

        executions = DataTable(["时间", "事件", "状态", "消息"], self)
        executions.set_rows(
            [
                [
                    time_text(item.get("created_at_ms")),
                    code_label(EVENT_TYPE, item.get("event_type")),
                    _status_label(item.get("status")),
                    item.get("message"),
                ]
                for item in detail.get("executions", [])
                if isinstance(item, dict)
            ]
        )
        tabs.addTab(executions, "执行日志")
        layout.addWidget(tabs, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = QPushButton("关闭", self)
        close.setDefault(True)
        close.clicked.connect(self.reject)
        buttons.addWidget(close)
        layout.addLayout(buttons)


def _build_params_tab(
    detail: dict[str, Any],
    source: str,
    take_profit_mode: str,
    monitor_text: str,
    parent: QWidget,
) -> QScrollArea:
    """把策略参数构建为分组只读表单，替代原始 JSON 展示。"""
    scroll = QScrollArea(parent)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    container = QWidget(scroll)
    body = QVBoxLayout(container)
    body.setContentsMargins(12, 12, 12, 12)
    body.setSpacing(14)

    grid_cfg = detail.get("grid")
    if isinstance(grid_cfg, dict):
        body.addWidget(SectionLabel("网格参数", container))
        grid_form = FieldGrid(columns=2, parent=container)
        _add_field(
            grid_form,
            "网格模式",
            code_label(GRID_MODE, grid_cfg.get("grid_mode")) or "--",
        )
        grid_count = grid_cfg.get("grid_count")
        _add_field(
            grid_form,
            "网格数量",
            f"{grid_count} 格" if grid_count not in (None, "") else "--",
        )
        _add_field(grid_form, "网格下限", decimal_text(grid_cfg.get("lower_price")), unit="USDT")
        _add_field(grid_form, "网格上限", decimal_text(grid_cfg.get("upper_price")), unit="USDT")
        _add_field(
            grid_form,
            "单格数量",
            _plain_number(grid_cfg.get("quantity_per_grid")),
            unit="张",
        )
        _add_field(
            grid_form,
            "整体止损 ATR 倍数",
            _plain_number(grid_cfg.get("stop_atr_multiplier")),
            unit="×",
        )
        _add_field(
            grid_form,
            "最大名义仓位",
            decimal_text(grid_cfg.get("max_position_amount")),
            unit="USDT",
        )
        body.addWidget(grid_form)

    direct_cfg = detail.get("direct")
    if isinstance(direct_cfg, dict):
        body.addWidget(SectionLabel("直接交易参数", container))
        direct_form = FieldGrid(columns=2, parent=container)
        _add_field(
            direct_form,
            "交易方向",
            code_label(DIRECTION, direct_cfg.get("direction")) or "--",
        )
        _add_field(direct_form, "保证金金额", decimal_text(direct_cfg.get("amount")), unit="USDT")
        leverage = direct_cfg.get("leverage")
        _add_field(
            direct_form,
            "杠杆倍数",
            f"{leverage}×" if leverage not in (None, "") else "--",
        )
        _add_field(
            direct_form,
            "最小下单张数",
            _plain_number(direct_cfg.get("min_volume")),
            unit="张",
        )
        body.addWidget(direct_form)

    config = _strategy_config(detail)
    body.addWidget(SectionLabel("风控与止盈", container))
    risk_form = FieldGrid(columns=2, parent=container)
    _add_field(
        risk_form,
        "止盈模式",
        code_label(TAKE_PROFIT_MODE, take_profit_mode) or "--",
    )
    tp_distance = config.get("take_profit_distance")
    _add_field(
        risk_form,
        "固定止盈距离",
        decimal_text(tp_distance) if tp_distance not in (None, "") else "--",
        unit="USDT" if tp_distance not in (None, "") else "",
    )
    _add_field(risk_form, "Agent 监控", monitor_text)
    _add_field(
        risk_form,
        "强制止损",
        "已开启" if detail.get("stop_loss_enabled", True) else "已关闭",
    )
    body.addWidget(risk_form)

    body.addWidget(SectionLabel("合约规格与元信息", container))
    meta_form = FieldGrid(columns=2, parent=container)
    _add_field(meta_form, "合约面值", _plain_number(config.get("contract_size")))
    _add_field(meta_form, "最小变动价位", _plain_number(config.get("price_tick")))
    _add_field(meta_form, "策略预算", decimal_text(detail.get("budget")), unit="USDT")
    _add_field(meta_form, "创建来源", code_label(STRATEGY_SOURCE, source) or "--")
    _add_field(meta_form, "策略编码", str(detail.get("strategy_id") or "--"), span=2)
    if source == "AGENT" or detail.get("source_execution_id") or detail.get("source_decision_id"):
        _add_field(meta_form, "运行 ID", str(detail.get("source_execution_id") or "--"))
        _add_field(meta_form, "决策 ID", str(detail.get("source_decision_id") or "--"))
    _add_field(meta_form, "创建时间", time_text(detail.get("created_at_ms")))
    _add_field(meta_form, "更新时间", time_text(detail.get("updated_at_ms")))
    body.addWidget(meta_form)
    body.addStretch(1)

    scroll.setWidget(container)
    return scroll


def _readonly_input(value: str, parent: QWidget) -> QLineEdit:
    """创建只读单行输入框用于参数展示与复制。"""
    editor = QLineEdit(parent)
    editor.setText(value)
    editor.setReadOnly(True)
    editor.setCursorPosition(0)
    editor.setToolTip(value)
    return editor


def _add_field(
    grid: FieldGrid,
    label: str,
    value: str,
    *,
    unit: str = "",
    span: int = 1,
) -> None:
    """向表单网格添加一个只读字段。"""
    grid.add(
        Field(label, _readonly_input(value, grid), unit=unit, width=0, parent=grid),
        span=span,
    )


def _status_label(value: Any) -> str:
    """策略与执行记录状态文案；兼容 ``(文案, 语义色)`` 元组映射。"""
    code = "" if value is None else str(value)
    if not code:
        return "--"
    entry = STRATEGY_STATUS.get(code)
    if entry is not None:
        return entry[0]
    return code_label(RECORD_STATUS, code) or code


def _plain_number(value: Any) -> str:
    """清理浮点尾差并按普通十进制展示数值。"""
    if value is None or value == "":
        return "--"
    try:
        return format_decimal(clean_decimal(value))
    except (InvalidOperation, TypeError, ValueError):
        return str(value)


def _decision_rows(detail: dict[str, Any]) -> list[dict[str, Any]]:
    """读取详情里的 AI 决策列表；兼容只带最近一条的旧 Worker。"""
    items = detail.get("ai_decisions")
    if isinstance(items, list):
        return [item for item in items if isinstance(item, dict)]
    latest = detail.get("ai_decision")
    return [latest] if isinstance(latest, dict) else []


def _confidence_text(value: Any) -> str:
    """把置信度转为百分比文本；非法值显示占位符。"""
    try:
        return f"{float(value or 0) * 100:.0f}%"
    except (TypeError, ValueError):
        return "--"


def _strategy_config(detail: dict[str, Any]) -> dict[str, Any]:
    """读取策略的直接交易或网格配置。"""
    direct = detail.get("direct")
    if isinstance(direct, dict):
        return direct
    grid = detail.get("grid")
    if isinstance(grid, dict):
        return grid
    return {}


def _take_profit_mode(detail: dict[str, Any]) -> str:
    """策略止盈模式；缺失时按 NONE 处理。"""
    return str(_strategy_config(detail).get("take_profit_mode") or "NONE").upper()


def _agent_monitored(detail: dict[str, Any]) -> bool:
    """判断策略是否纳入 Agent 监控；优先使用 Worker 显式字段。"""
    explicit = detail.get("agent_monitored")
    if isinstance(explicit, bool):
        return explicit
    return _take_profit_mode(detail) != "NONE"


__all__ = ["StrategyDetailDialog"]
