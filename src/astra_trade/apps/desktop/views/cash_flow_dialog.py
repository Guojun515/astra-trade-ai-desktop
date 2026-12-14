"""账户资金流水弹窗。"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from astra_trade.apps.desktop.viewmodels.formatting import decimal_text, time_text
from astra_trade.apps.desktop.widgets.data_table import Column, DataTable

# 流水方向的中文文案；新增方向时只需在此登记。
FLOW_TYPE: dict[str, str] = {"deposit": "充入", "withdraw": "划出"}


class CashFlowDialog(QDialog):
    """展示账户的资金流水，用于核对本金与余额。"""

    def __init__(
        self,
        parent: QWidget,
        account_name: str,
        flows: list[dict[str, Any]],
        *,
        balance: object = None,
    ) -> None:
        """创建资金流水弹窗。

        Args:
            parent: 父控件。
            account_name: 账户展示名称。
            flows: 流水列表，按时间倒序。
            balance: 当前模拟资金余额。
        """
        super().__init__(parent)
        self.setWindowTitle(f"{account_name} · 资金流水")
        self.resize(760, 520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)
        hint = QLabel(
            f"共 {len(flows)} 笔资金划转，当前模拟资金 {decimal_text(balance)} USDT。"
            "充入 / 划出不计入盈亏，仅改变本金。",
            self,
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.table = DataTable(
            [
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=145),
                Column("方向", resize=QHeaderView.ResizeMode.Fixed, width=70),
                Column("金额 (USDT)", resize=QHeaderView.ResizeMode.Stretch),
                Column("划转后余额 (USDT)", resize=QHeaderView.ResizeMode.Stretch),
                Column("备注", resize=QHeaderView.ResizeMode.Stretch),
            ],
            self,
            sortable=False,
            compact=True,
        )
        self.table.set_rows(
            [
                [
                    time_text(item.get("created_at_ms")),
                    FLOW_TYPE.get(str(item.get("flow_type")), str(item.get("flow_type") or "--")),
                    decimal_text(item.get("amount")),
                    decimal_text(item.get("balance_after")),
                    item.get("remark") or "--",
                ]
                for item in flows
            ]
        )
        self.table.set_empty_state("暂无资金流水", "充入模拟资金后自动记录，可用于核对本金")
        layout.addWidget(self.table, 1)
        footer = QHBoxLayout()
        footer.addStretch(1)
        close = QPushButton("关闭", self)
        close.setObjectName("Primary")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        layout.addLayout(footer)


__all__ = ["FLOW_TYPE", "CashFlowDialog"]
