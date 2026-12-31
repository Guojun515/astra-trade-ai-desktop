"""顶部全局状态栏。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)

from astra_trade.desktop.components.common.combo import ComboBox
from astra_trade.desktop.components.common.status_dot import StatusDot
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.styles.tokens import ThemeTokens
from astra_trade.desktop.utils.error_formatter import format_error_text
from astra_trade.desktop.utils.labels import PROCESS_NAME, account_type_label


class TopStatusBar(QFrame):
    """进程状态、账户切换与全局停止。"""

    global_stop_clicked = Signal()
    emergency_close_clicked = Signal()
    notifications_clicked = Signal()
    account_switched = Signal(int)
    status_clicked = Signal(str)

    def __init__(self, tokens: ThemeTokens, parent: QWidget | None = None) -> None:
        """创建顶部栏。"""
        super().__init__(parent)
        self.setObjectName("TopBar")
        self.setFixedHeight(54)
        self._tokens = tokens
        self._account_ids: list[int] = []
        self._account_items: list[dict[str, Any]] = []

        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 8, 20, 8)
        layout.setSpacing(10)

        self._crumb_section = QLabel("总览", self)
        self._crumb_section.setObjectName("BreadcrumbMuted")
        self._crumb_sep = QLabel("/", self)
        self._crumb_sep.setObjectName("BreadcrumbMuted")
        self._crumb_page = QLabel("仪表盘", self)
        self._crumb_page.setObjectName("BreadcrumbCurrent")
        layout.addWidget(self._crumb_section)
        layout.addWidget(self._crumb_sep)
        layout.addWidget(self._crumb_page)
        layout.addWidget(self._divider(20))

        # 状态灯说明随悬停提示展示；前三个是后台服务，HTX 是交易所连接状态。
        self.backend_dot = StatusDot(
            PROCESS_NAME["backend"],
            tokens,
            self,
            description="后台核心服务：统一管理配置、行情与策略调度",
        )
        self.agent_dot = StatusDot(
            PROCESS_NAME["agent"],
            tokens,
            self,
            description="AI 研判服务：大模型分析与策略决策",
        )
        self.worker_dot = StatusDot(
            PROCESS_NAME["worker"],
            tokens,
            self,
            description="交易执行服务：下单、持仓与止损监控",
        )
        self.htx_dot = StatusDot(
            "HTX", tokens, self, description="交易所连接状态：已配置 HTX 凭证即可连接"
        )
        for key, dot in (
            ("backend", self.backend_dot),
            ("agent", self.agent_dot),
            ("worker", self.worker_dot),
            ("htx", self.htx_dot),
        ):
            dot.setCursor(Qt.CursorShape.PointingHandCursor)
            dot.mousePressEvent = self._make_dot_click(key)  # type: ignore[method-assign]
            layout.addWidget(dot)
        layout.addStretch(1)

        self.env_badge = QLabel("", self)
        self.env_badge.setObjectName("EnvBadge")
        self.env_badge.setFixedHeight(24)
        self.env_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.env_badge.hide()
        layout.addWidget(self.env_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self.scope_label = QLabel("", self)
        self.scope_label.setObjectName("Muted")
        self.scope_label.setToolTip("当前账户作用域：业务菜单与行情均按此账户联动")
        self.scope_label.hide()
        layout.addWidget(self.scope_label)

        self.account_combo = ComboBox(self)
        self.account_combo.setFixedWidth(220)
        self.account_combo.setToolTip("切换交易账户")
        self.account_combo.addItem("未配置账户", 0)
        self.account_combo.setEnabled(False)
        self.account_combo.currentIndexChanged.connect(self._on_account_index_changed)
        layout.addWidget(self.account_combo)
        layout.addWidget(self._divider(20))

        self.notify_button = QPushButton(self)
        self.notify_button.setObjectName("IconButton")
        self.notify_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.notify_button.setIcon(
            make_icon("bell", tokens.muted, size=17, selected_color=tokens.text)
        )
        self.notify_button.setIconSize(QSize(17, 17))
        self.notify_button.setToolTip("通知")
        self.notify_button.clicked.connect(self.notifications_clicked.emit)
        layout.addWidget(self.notify_button)

        self.emergency_close_button = QPushButton("一键全平", self)
        self.emergency_close_button.setObjectName("Ghost")
        self.emergency_close_button.setMinimumHeight(32)
        self.emergency_close_button.setToolTip(
            "撤销全部未成交挂单并市价平掉当前账户全部持仓（需二次确认）"
        )
        self.emergency_close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.emergency_close_button.clicked.connect(self.emergency_close_clicked.emit)
        layout.addWidget(self.emergency_close_button)

        self.stop_button = QPushButton("全局停止", self)
        self.stop_button.setObjectName("Danger")
        self.stop_button.setMinimumHeight(32)
        self.stop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_button.clicked.connect(self.global_stop_clicked.emit)
        layout.addWidget(self.stop_button)

    def _make_dot_click(self, key: str) -> Any:
        """为状态胶囊生成点击处理函数，点击后跳转对应运维或配置页。"""

        def _handler(event: Any) -> None:
            if event.button() == Qt.MouseButton.LeftButton:
                self.status_clicked.emit(key)
                event.accept()

        return _handler

    def set_breadcrumb(self, section: str, title: str) -> None:
        """更新顶部栏左侧面包屑。"""
        self._crumb_section.setText(section)
        self._crumb_page.setText(title)

    def set_environment(self, demo: bool | None) -> None:
        """更新账户旁的「实盘 / 模拟盘」显性徽章。"""
        if demo is None:
            self.env_badge.hide()
            return
        self.env_badge.setText("模拟盘" if demo else "实盘")
        self.env_badge.setProperty("env", "demo" if demo else "live")
        self.env_badge.style().unpolish(self.env_badge)
        self.env_badge.style().polish(self.env_badge)
        self.env_badge.show()

    def _divider(self, height: int) -> QFrame:
        """竖分割线。"""
        line = QFrame(self)
        line.setObjectName("Divider")
        line.setFixedSize(1, height)
        return line

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后刷新图标与状态色。"""
        self._tokens = tokens
        self.notify_button.setIcon(
            make_icon("bell", tokens.muted, size=17, selected_color=tokens.text)
        )
        for dot in (self.backend_dot, self.agent_dot, self.worker_dot, self.htx_dot):
            dot.apply_theme(tokens)

    def set_statuses(
        self,
        *,
        backend: str = "offline",
        agent: str = "offline",
        worker: str = "offline",
        htx: str = "offline",
    ) -> None:
        """更新各状态灯。"""
        self.backend_dot.set_status(backend)
        self.agent_dot.set_status(agent)
        self.worker_dot.set_status(worker)
        self.htx_dot.set_status(htx)

    def set_accounts(self, items: list[dict[str, Any]]) -> None:
        """重建分组下拉；未启用或未配置凭证的账户不会出现在列表中。"""
        self.account_combo.blockSignals(True)
        self.account_combo.clear()
        self._account_ids = []
        self._account_items = []

        if not items:
            self.account_combo.addItem("未配置账户", 0)
            self.account_combo.setEnabled(False)
            self.account_combo.blockSignals(False)
            return

        self.account_combo.setEnabled(True)
        selected_index = -1
        groups: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            title = str(item.get("exchange_name") or item.get("exchange_no") or "交易所")
            groups.setdefault(title, []).append(item)

        for title, entries in groups.items():
            self._add_group_header(title)
            for item in entries:
                label, tip = self._account_label(item)
                index = self.account_combo.count()
                self.account_combo.addItem(label, int(item.get("account_id") or 0))
                if tip:
                    self.account_combo.setItemData(index, tip, Qt.ItemDataRole.ToolTipRole)
                self._account_ids.append(int(item.get("account_id") or 0))
                self._account_items.append(item)
                if (item.get("exchange_is_default") and item.get("is_default")) or (
                    selected_index < 0 and item.get("is_default")
                ):
                    selected_index = index

        if selected_index < 0:
            selected_index = 1 if self.account_combo.count() > 1 else 0
        self.account_combo.setCurrentIndex(selected_index)
        self.account_combo.blockSignals(False)

    def _add_group_header(self, title: str) -> None:
        """插入不可选中的交易所分组标题。"""
        self.account_combo.addItem(title, -1)
        # 分组标题也占用一个下拉索引，用 0 占位保持 _account_ids 与索引对齐。
        self._account_ids.append(0)
        # 标题项没有账户信息，占位空字典保证下标与下拉项一一对应。
        self._account_items.append({})
        model = self.account_combo.model()
        item = model.item(self.account_combo.count() - 1) if hasattr(model, "item") else None
        if item is not None:
            item.setEnabled(False)

    @staticmethod
    def _account_label(item: dict[str, Any]) -> tuple[str, str]:
        """账户下拉项文案与悬浮提示。

        Returns:
            ``(展示文案, 悬浮提示)``。

        Note:
            所属交易所已由分组标题表达，下拉项只写账户本身，不再加
            ``"  - "`` 这类前缀；新建账户的名称默认等于账户编码
            （如 ``htx-1-futures``），此时只展示账户类型。
        """
        type_text = account_type_label(item.get("account_type"), demo=bool(item.get("demo")))
        name = str(item.get("account_name") or "")
        code = str(item.get("account_code") or "")
        tip = f"{code or name} · {type_text}" if (code or name) else type_text
        if name and name != code:
            return f"{name} · {type_text}", tip
        return type_text, tip

    def current_account_id(self) -> int:
        """当前选中的账户 ID。"""
        data = self.account_combo.currentData()
        return int(data) if isinstance(data, int) else 0

    def current_account(self) -> dict[str, Any]:
        """当前选中账户的完整信息；未配置账户时返回空字典。"""
        index = self.account_combo.currentIndex()
        if index < 0 or index >= len(self._account_items):
            return {}
        return dict(self._account_items[index])

    def select_account(self, account_id: int) -> None:
        """按账户 ID 同步下拉选中项，不触发切换信号。"""
        if account_id <= 0 or account_id not in self._account_ids:
            return
        index = self._account_ids.index(account_id)
        self.account_combo.blockSignals(True)
        self.account_combo.setCurrentIndex(index)
        self.account_combo.blockSignals(False)

    def set_scope(self, text: str) -> None:
        """更新顶部栏的账户作用域文案。"""
        self.scope_label.setText(text)
        self.scope_label.setVisible(bool(text))
        # 下拉收起时只写着账户（类型/名称），交易所靠左侧文案与悬浮提示补齐。
        self.account_combo.setToolTip(f"切换交易账户（当前：{text}）" if text else "切换交易账户")

    def _on_account_index_changed(self, index: int) -> None:
        """用户手动切换账户时发出信号。"""
        if index < 0 or index >= len(self._account_ids):
            return
        account_id = self._account_ids[index]
        if account_id > 0:
            self.account_switched.emit(account_id)

    def set_notification_count(self, count: int) -> None:
        """更新通知铃铛的未读数量提示。"""
        if count > 0:
            self.notify_button.setText(str(min(count, 99)))
            self.notify_button.setToolTip(f"通知（{count} 条告警记录，点击查看）")
        else:
            self.notify_button.setText("")
            self.notify_button.setToolTip("通知（暂无新告警）")

    def set_kill_switch(self, enabled: bool) -> None:
        """同步全局停止按钮文字与状态。"""
        self.stop_button.setText("恢复新开仓" if enabled else "全局停止")
        self.stop_button.setObjectName("Danger" if not enabled else "Primary")
        self.stop_button.style().unpolish(self.stop_button)
        self.stop_button.style().polish(self.stop_button)

    def set_status_reason(self, name: str, reason: str) -> None:
        """更新指定状态灯悬停提示中的原因行。

        Args:
            name: ``backend`` / ``agent`` / ``worker`` / ``htx``。
            reason: 人话原因；空串表示清除。
        """
        dot = getattr(self, f"{name}_dot", None)
        if dot is not None:
            dot.set_reason(reason)

    def show_disconnected(self, reason: str = "") -> None:
        """后台不可用状态；原因写入各灯悬停提示。"""
        self.set_statuses(
            backend="error",
            agent="offline",
            worker="offline",
            htx="offline",
        )
        if reason:
            text, _ = format_error_text(reason)
            tip = f"无法连接后台：{text or reason}"
        else:
            tip = "无法连接后台服务"
        for name in ("backend", "agent", "worker", "htx"):
            self.set_status_reason(name, tip)


__all__ = ["TopStatusBar"]
