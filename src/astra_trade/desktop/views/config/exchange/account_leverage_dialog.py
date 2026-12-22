"""账户合约杠杆设置对话框。

杠杆是「账户 × 合约」级别的交易所设置，本对话框负责收集期望值并区分
「只保存」与「保存并同步到交易所」两种动作；是否需要强制覆盖持仓由用户勾选。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.common.data_table import Column, DataTable
from astra_trade.desktop.components.common.forms import dialog_header
from astra_trade.desktop.styles.tokens import ThemeTokens

_SYNC_LABELS = {
    "synced": "已同步",
    "pending": "待同步",
    "failed": "同步失败",
    "skipped": "已跳过",
}


class AccountLeverageDialog(QDialog):
    """账户-合约杠杆配置。"""

    def __init__(
        self,
        account: dict[str, Any],
        payload: dict[str, Any],
        tokens: ThemeTokens,
        parent: QWidget | None = None,
    ) -> None:
        """创建对话框。

        Args:
            account: 账户行数据，用于标题与模拟盘判断。
            payload: 杠杆接口返回，含 ``items`` 与账户模式。
            tokens: 主题令牌。
            parent: 父控件。
        """
        super().__init__(parent)
        self._account = account or {}
        self._tokens = tokens
        self._payload = payload if isinstance(payload, dict) else {}
        self._spins: dict[str, QSpinBox] = {}
        self._row_index: dict[str, int] = {}
        self.sync_requested = False
        self.force = False
        title = str(
            self._account.get("account_name") or self._account.get("account_code") or "账户"
        )
        self.setWindowTitle(f"合约杠杆 · {title}")
        self.resize(680, 540)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        dialog_header(
            layout,
            f"合约杠杆 · {title}",
            "杠杆是账户 × 合约级别的交易所设置；策略创建、启动与风控校验都以这里的"
            "期望值为准，点「保存并同步」才会写入交易所。",
            self,
        )
        layout.addWidget(self._mode_label())
        if self._trading_blocked():
            hint = QLabel("当前账户未开启「允许交易」，同步会被拒绝；请先在账户设置里开启。", self)
            hint.setObjectName("FieldError")
            hint.setWordWrap(True)
            layout.addWidget(hint)
        # 交易所当前值是后台异步回填的，避免打开弹窗前阻塞在多次 REST 查询上。
        self.refresh_hint = QLabel("正在读取交易所当前杠杆…", self)
        self.refresh_hint.setObjectName("Muted")
        self.refresh_hint.setWordWrap(True)
        layout.addWidget(self.refresh_hint)

        bulk_row = QHBoxLayout()
        bulk_row.setSpacing(8)
        self.bulk = QSpinBox(self)
        self.bulk.setRange(1, 125)
        self.bulk.setValue(3)
        self.bulk.setSuffix(" x")
        bulk_button = QPushButton("应用到全部", self)
        bulk_button.setCursor(Qt.CursorShape.PointingHandCursor)
        bulk_button.clicked.connect(self._apply_bulk)
        bulk_row.addWidget(QLabel("统一设置", self))
        bulk_row.addWidget(self.bulk)
        bulk_row.addWidget(bulk_button)
        bulk_row.addStretch(1)
        layout.addLayout(bulk_row)

        self.table = DataTable(
            [
                Column("交易对", resize=QHeaderView.ResizeMode.Fixed, width=160),
                Column("交易所当前", resize=QHeaderView.ResizeMode.Fixed, width=110),
                Column("期望杠杆", resize=QHeaderView.ResizeMode.Fixed, width=120),
                Column("状态"),
            ],
            self,
            sortable=False,
            row_height=36,
        )
        layout.addWidget(self.table, 1)

        footer = QHBoxLayout()
        self.force_check = QCheckBox("允许有持仓时修改（会改变强平价）", self)
        footer.addWidget(self.force_check)
        footer.addStretch(1)
        cancel = QPushButton("取消", self)
        cancel.clicked.connect(self.reject)
        self.save_button = QPushButton("保存", self)
        self.save_button.clicked.connect(self._accept_save)
        self.sync_button = QPushButton("保存并同步到交易所", self)
        self.sync_button.setObjectName("Primary")
        self.sync_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sync_button.clicked.connect(self._accept_sync)
        footer.addWidget(cancel)
        footer.addWidget(self.save_button)
        footer.addWidget(self.sync_button)
        layout.addLayout(footer)
        # 按钮创建后再渲染，空交易对时需要禁用保存/同步。
        self._render_rows()

    # ------------------------------------------------------------------ 数据
    def items(self) -> list[dict[str, Any]]:
        """收集当前表格里的期望杠杆。"""
        return [
            {"symbol": symbol, "lever_rate": spin.value()} for symbol, spin in self._spins.items()
        ]

    # ------------------------------------------------------------------ 渲染
    def _mode_label(self) -> QLabel:
        """保证金与持仓模式说明。"""
        margin_mode = str(self._payload.get("margin_mode") or "cross").upper()
        position_mode = (
            "双向持仓" if self._payload.get("position_mode") == "dual_side" else "单向持仓"
        )
        label = QLabel(f"保证金模式 {margin_mode} · {position_mode}", self)
        label.setObjectName("Muted")
        return label

    def _trading_blocked(self) -> bool:
        """实盘账户未开启允许交易时无法下发。"""
        if self._account.get("demo"):
            return False
        return self._payload.get("trading_enabled") is False

    def _render_rows(self) -> None:
        """渲染交易对行并在「期望杠杆」列嵌入输入框。"""
        raw_items = self._payload.get("items")
        if isinstance(raw_items, list):
            items = [item for item in raw_items if isinstance(item, dict)]
        else:
            items = []
        self._row_index = {}
        rows = [
            [
                item.get("symbol"),
                _actual_text(item),
                "",
                _status_text(item),
            ]
            for item in items
        ]
        self.table.set_rows(rows)
        for index, item in enumerate(items):
            symbol = str(item.get("symbol") or "").upper()
            self._row_index[symbol] = index
            spin = QSpinBox(self.table)
            spin.setRange(1, 125)
            spin.setValue(int(item.get("lever_rate") or 3))
            spin.setSuffix(" x")
            self._spins[symbol] = spin
            self.table.set_cell_widget(index, 2, spin, text=str(spin.value()))
            status_item = self.table.item(index, 3)
            if status_item is not None:
                status_item.setToolTip(str(item.get("sync_message") or ""))
        if not rows:
            self.table.set_empty_state("暂无交易对", "先在交易所配置里添加交易对，再回来设置杠杆")
            self.save_button.setEnabled(False)
            self.sync_button.setEnabled(False)
            self.refresh_hint.setText("暂无交易对可读取")

    def apply_actuals(self, payload: dict[str, Any]) -> None:
        """后台刷新返回后只更新「交易所当前」列，不重建整张表。"""
        raw_items = payload.get("items")
        items = raw_items if isinstance(raw_items, list) else []
        error = ""
        for item in items:
            if not isinstance(item, dict):
                continue
            symbol = str(item.get("symbol") or "").upper()
            index = self._row_index.get(symbol)
            if index is not None:
                cell = self.table.item(index, 1)
                if cell is not None:
                    cell.setText(_actual_text(item))
            message = str(item.get("actual_error") or "").strip()
            if message and not error:
                error = message
        if error:
            self.refresh_hint.setText(f"交易所杠杆刷新失败：{error}")
            return
        self.refresh_hint.setText("交易所当前杠杆已刷新")

    def apply_refresh_error(self, message: str) -> None:
        """后台刷新失败时提示；期望值仍可保存。"""
        self.refresh_hint.setText(f"交易所杠杆刷新失败：{message}")

    def _apply_bulk(self) -> None:
        """把统一设置的值写入每一行。"""
        value = self.bulk.value()
        for spin in self._spins.values():
            spin.setValue(value)

    def _accept_save(self) -> None:
        """只保存期望值。"""
        self.sync_requested = False
        self.force = False
        super().accept()

    def _accept_sync(self) -> None:
        """保存并下发交易所。"""
        self.sync_requested = True
        self.force = self.force_check.isChecked()
        super().accept()


def _actual_text(item: dict[str, Any]) -> str:
    """交易所当前杠杆；读取失败时给出占位符。"""
    actual = item.get("actual_lever_rate")
    if actual is None:
        return "—"
    return f"{int(actual)} x"


def _status_text(item: dict[str, Any]) -> str:
    """同步状态文案。"""
    status = str(item.get("sync_status") or "pending")
    label = _SYNC_LABELS.get(status, status)
    message = str(item.get("sync_message") or "").strip()
    return f"{label} · {message}" if message else label


__all__ = ["AccountLeverageDialog"]
