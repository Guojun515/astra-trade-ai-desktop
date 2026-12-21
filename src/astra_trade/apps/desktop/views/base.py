"""页面基类。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from astra_trade.apps.desktop.services.api_client import SupervisorApiClient
from astra_trade.apps.desktop.viewmodels.context import DesktopContext
from astra_trade.apps.desktop.widgets.empty_state import EmptyStateWidget
from astra_trade.apps.desktop.widgets.loading import LoadingButton


class BasePage(QWidget):
    """带标题、说明、页头操作与内容区的页面。

    Attributes:
        account_scoped: 是否跟随顶部栏账户作用域。业务菜单为 ``True``，
            交易所/大模型/系统设置等全局配置页置为 ``False``。
        requires_account: 是否必须有可用账户。业务菜单为 ``True``，
            没有交易所账户时整页显示空态，不做任何取数。
    """

    navigation_requested = Signal(str)
    account_scoped: ClassVar[bool] = True
    requires_account: ClassVar[bool] = False

    def __init__(
        self,
        title: str,
        description: str,
        context: DesktopContext,
        parent: QWidget | None = None,
    ) -> None:
        """创建页面。"""
        super().__init__(parent)
        self.setObjectName("Page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.context = context
        self.title = title
        self._loading = False
        self._refresh_seq: int = 0
        # 页头「刷新」等加载按钮：数据回来后统一恢复常态。
        self._refresh_buttons: list[LoadingButton] = []
        self._base_description = description
        self._account_scope = ""
        # 业务页在“没有任何可用账户”时进入空态，跳过后台取数。
        self._blocked = False
        self._pending_theme_update: tuple[Any, Callable[[Any], None]] | None = None
        self.page_layout = QVBoxLayout(self)
        self.page_layout.setContentsMargins(24, 20, 24, 18)
        self.page_layout.setSpacing(14)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(12)
        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(2)
        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("PageTitle")
        self.description_label = QLabel(description, self)
        self.description_label.setObjectName("PageDescription")
        title_column.addWidget(self.title_label)
        title_column.addWidget(self.description_label)
        header.addLayout(title_column, 1)
        self.actions_layout = QHBoxLayout()
        self.actions_layout.setContentsMargins(0, 0, 0, 0)
        self.actions_layout.setSpacing(8)
        self.actions_layout.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        header.addLayout(self.actions_layout)
        self.page_layout.addLayout(header)

        self.error_label = QLabel("", self)
        self.error_label.setObjectName("ErrorBanner")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        self.page_layout.addWidget(self.error_label)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content_widget = QWidget(self._scroll)
        content_widget.setObjectName("PageContent")
        self.content = QVBoxLayout(content_widget)
        self.content.setContentsMargins(0, 4, 0, 0)
        self.content.setSpacing(14)
        self._scroll.setWidget(content_widget)
        self.page_layout.addWidget(self._scroll, 1)

        # 业务页空态：没有交易所账户时替代内容区，引导去配置。
        self.trading_required = EmptyStateWidget(
            "尚未配置交易所账户",
            "请先在「交易所管理」中新增交易所与账户；业务页面会按所选账户加载数据。",
            self,
            action_text="去配置交易所",
        )
        self.trading_required.action_clicked.connect(
            lambda: self.navigation_requested.emit("exchange")
        )
        self.trading_required.hide()
        self.page_layout.insertWidget(2, self.trading_required, 1)
        self._apply_availability()

    def showEvent(self, event: Any) -> None:
        """页面重新可见时补做隐藏期间延后的主题刷新。"""
        super().showEvent(event)
        pending = self._pending_theme_update
        if pending is not None:
            self._pending_theme_update = None
            tokens, callback = pending
            callback(tokens)

    def _run_theme_update(self, tokens: Any, callback: Callable[[Any], None]) -> None:
        """页面可见时立即刷新主题；不可见时只记录最后一次刷新，避免切主题卡顿。"""
        if self.isVisible():
            self._pending_theme_update = None
            callback(tokens)
            return
        self._pending_theme_update = (tokens, callback)

    def add_header_action(self, widget: QWidget) -> None:
        """在页头右侧添加操作控件。"""
        self.actions_layout.addWidget(
            widget,
            0,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
        )
        # 子类在构造后才添加页头操作，空态下需要同步隐藏。
        if self._blocked:
            widget.hide()

    def current_account_id(self) -> int:
        """当前顶部栏选中的账户 ID；未配置账户时返回 0。"""
        return int(self.context.account_id)

    def account_args(self) -> dict[str, int]:
        """账户查询参数：仅选中账户时附带 ``account_id``。

        Returns:
            可直接解包给 API 客户端的关键字参数。

        Note:
            未选账户时返回空字典，保持与旧版接口完全一致的调用形态，
            避免把 ``account_id=None`` 传给不支持账户维度的端点。
        """
        account_id = self.current_account_id()
        return {"account_id": account_id} if account_id > 0 else {}

    def account_ready(self) -> bool:
        """是否已选中可用账户。"""
        return self.current_account_id() > 0

    def _apply_availability(self) -> bool:
        """按可用账户切换空态与内容区。

        Returns:
            ``True`` 表示当前被空态拦截，调用方应跳过后台取数。
        """
        if not self.requires_account:
            return False
        blocked = not self.account_ready()
        if blocked != self._blocked:
            self._blocked = blocked
            self.trading_required.setVisible(blocked)
            self._scroll.setVisible(not blocked)
            # 空态下页头操作也隐藏，避免在无账户时发起写入操作。
            for index in range(self.actions_layout.count()):
                item = self.actions_layout.itemAt(index)
                widget = item.widget() if item is not None else None
                if widget is not None:
                    widget.setVisible(not blocked)
        return blocked

    def set_account_scope(self, scope: str) -> None:
        """同步账户作用域：更新页头说明并通知子类。

        Args:
            scope: 形如 ``HTX · 合约 · 主账户`` 的作用域文案。

        Note:
            全局配置页（``account_scoped = False``）直接返回；作用域未变化时
            仍会校准空态，但不会重复触发子类回调。从无账户变为有账户时
            主动刷新一次，避免用户还要手动点刷新。
        """
        if not self.account_scoped:
            return
        changed = scope != self._account_scope
        if changed:
            self._account_scope = scope
            self.description_label.setText(f"{self._base_description} · 当前账户：{scope}")
        # 必须先校准空态再通知子类：子类回调要读最新的 ``_blocked``
        # （例如行情页据此启动实时流），顺序颠倒会让它拿到上一个账户的旧状态，
        # 从而把实时流当成「无账户」直接停掉，之后再没有机会重启。
        was_blocked = self._blocked
        blocked = self._apply_availability()
        if changed:
            self.on_account_scope_changed()
        if was_blocked and not blocked:
            self.refresh()

    def on_account_scope_changed(self) -> None:
        """账户作用域变化后的钩子；子类可在此清理缓存或重置状态。"""
        return None

    def register_refresh_button(self, button: LoadingButton) -> None:
        """登记刷新按钮；刷新完成或失败后自动恢复。"""
        if button not in self._refresh_buttons:
            self._refresh_buttons.append(button)

    def _refresh_with_loading(self) -> None:
        """刷新按钮进入加载态后再发起后台请求。"""
        if self._apply_availability():
            return
        for button in self._refresh_buttons:
            button.set_loading(True)
        self.refresh(force=True)

    def _stop_refresh_loading(self) -> None:
        """恢复所有刷新按钮的常态。"""
        for button in self._refresh_buttons:
            button.set_loading(False)

    def refresh(self, *, force: bool = False) -> None:
        """异步刷新页面；未配置账户时显示空态且不取数。

        Args:
            force: 为 ``True`` 时忽略在途状态，递增请求序号并发起新请求，
                早先在途请求的过期响应将被自动丢弃。
        """
        if self._apply_availability():
            self._refresh_seq += 1
            self._loading = False
            self.error_label.hide()
            return
        if self._loading and not force:
            return
        self._loading = True
        self._refresh_seq += 1
        seq = self._refresh_seq

        def _handle_data(data: Any) -> None:
            if seq != self._refresh_seq:
                return
            self._on_data(data)

        def _handle_error(message: str) -> None:
            if seq != self._refresh_seq:
                return
            self._on_error(message)

        self.context.fetch_async(self.fetch_data, _handle_data, _handle_error)

    def fetch_data(self, client: SupervisorApiClient) -> Any:
        """在后台线程读取页面数据；子类覆盖。"""
        return None

    def apply_data(self, data: Any) -> None:
        """在主线程更新界面；子类覆盖。"""
        return None

    def _on_data(self, data: Any) -> None:
        """成功回调。"""
        self._loading = False
        self._stop_refresh_loading()
        self.error_label.hide()
        self.apply_data(data)

    def _on_error(self, message: str) -> None:
        """失败回调。"""
        self._loading = False
        self._stop_refresh_loading()
        self.error_label.setText(message)
        self.error_label.show()


__all__ = ["BasePage"]
