"""策略详情抽屉（对话框形式）。"""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.theme.tokens import ThemeTokens
from astra_trade.desktop.viewmodels.formatting import decimal_text, time_text
from astra_trade.desktop.viewmodels.labels import (
    AGENT_ACTION,
    DIRECTION,
    EVENT_TYPE,
    PROCESS_STATE,
    STRATEGY_MODE,
    STRATEGY_SOURCE,
    STRATEGY_STATUS,
    TAKE_PROFIT_MODE,
    code_label,
)
from astra_trade.desktop.widgets.data_table import Column, DataTable
from astra_trade.desktop.widgets.forms import dialog_header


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
        self.resize(780, 540)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        dialog_header(
            layout,
            str(detail.get("name") or "策略详情"),
            f"{detail.get('symbol')} · "
            f"{code_label(STRATEGY_MODE, detail.get('mode'))} · "
            f"状态 {code_label(STRATEGY_STATUS, detail.get('status'))} · "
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
        params = QTextEdit(self)
        params.setReadOnly(True)
        params.setText(
            json.dumps(
                {
                    "strategy_id": detail.get("strategy_id"),
                    "agent_monitored": _agent_monitored(detail),
                    "take_profit_mode": _take_profit_mode(detail),
                    "source": source,
                    "source_execution_id": detail.get("source_execution_id"),
                    "source_decision_id": detail.get("source_decision_id"),
                    "created_at_ms": detail.get("created_at_ms"),
                    "updated_at_ms": detail.get("updated_at_ms"),
                    "direct": detail.get("direct"),
                    "grid": detail.get("grid"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        tabs.addTab(params, "参数")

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
                    code_label(STRATEGY_STATUS, item.get("status")),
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
