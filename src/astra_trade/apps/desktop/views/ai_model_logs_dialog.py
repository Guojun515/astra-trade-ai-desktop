"""模型调用日志弹窗。"""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from astra_trade.apps.desktop.viewmodels.formatting import time_text
from astra_trade.apps.desktop.widgets.data_table import Column, DataTable


class AIModelLogsDialog(QDialog):
    """展示模型调用列表与单次调用的完整入参、结果。"""

    def __init__(self, parent: QWidget, model: dict[str, Any], logs: list[dict[str, Any]]) -> None:
        """创建日志弹窗。"""
        super().__init__(parent)
        name = str(model.get("label") or model.get("model_name") or model.get("model_id") or "")
        self.setWindowTitle(f"{name} · 调用日志")
        self.resize(1000, 650)
        self._logs = logs
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)
        hint = QLabel(
            f"共 {len(logs)} 条调用记录（最多最近 100 条），包含每次请求的入参与模型结果。", self
        )
        hint.setObjectName("Muted")
        layout.addWidget(hint)
        self.table = DataTable(
            [
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=145),
                Column("账户", resize=QHeaderView.ResizeMode.Fixed, width=160),
                Column("任务", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("模型", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("状态", resize=QHeaderView.ResizeMode.Fixed, width=70),
                Column("输入 Token", resize=QHeaderView.ResizeMode.Fixed, width=95),
                Column("输出 Token", resize=QHeaderView.ResizeMode.Fixed, width=95),
                Column("耗时", resize=QHeaderView.ResizeMode.Fixed, width=80),
            ],
            self,
            sortable=False,
            compact=True,
        )
        self.table.set_rows(
            [
                [
                    time_text(item.get("created_at_ms")),
                    item.get("account_label") or "--",
                    item.get("task"),
                    item.get("model"),
                    "成功" if item.get("status") == "ok" else "失败",
                    item.get("prompt_tokens", 0),
                    item.get("completion_tokens", 0),
                    f"{item.get('latency_ms', 0)} ms",
                ]
                for item in logs
            ]
        )
        self.table.set_empty_state("暂无调用日志", "Agent 使用该模型运行后自动记录")
        self.table.cellClicked.connect(self._show_detail)
        layout.addWidget(self.table, 1)
        self.detail = QPlainTextEdit(self)
        self.detail.setObjectName("MessageDetail")
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("点击一条记录查看完整入参与结果…")
        self.detail.setFixedHeight(170)
        layout.addWidget(self.detail)
        footer = QHBoxLayout()
        footer.addStretch(1)
        close = QPushButton("关闭", self)
        close.setObjectName("Primary")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        layout.addLayout(footer)
        if logs:
            self.table.selectRow(0)
            self._show_detail(0, 0)

    def _show_detail(self, row: int, _column: int) -> None:
        """显示选中调用的完整 JSON 详情。"""
        if not 0 <= row < len(self._logs):
            return
        item = self._logs[row]
        detail = {
            "call_id": item.get("call_id"),
            "execution_id": item.get("execution_id"),
            "账户": item.get("account_label"),
            "exchange_id": item.get("exchange_id"),
            "account_id": item.get("account_id"),
            "model": item.get("model"),
            "status": item.get("status"),
            "request": item.get("request"),
            "response": item.get("response"),
            "error": item.get("error"),
            "prompt_tokens": item.get("prompt_tokens"),
            "completion_tokens": item.get("completion_tokens"),
        }
        self.detail.setPlainText(json.dumps(detail, ensure_ascii=False, indent=2, default=str))


__all__ = ["AIModelLogsDialog"]
