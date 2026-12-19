"""主窗口：左侧导航 + 顶部状态栏 + 页面栈。"""

from __future__ import annotations

from typing import Any

from astra_trade.apps.desktop.viewmodels.context import DesktopContext


def create_main_window(context: DesktopContext | None = None) -> Any:
    """创建完整桌面主窗口。

    Args:
        context: UI 上下文；省略时自动读取 Supervisor 令牌。

    Returns:
        配置好导航、状态栏、页面栈与托盘的 Qt 主窗口。
    """
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import (
        QApplication,
        QHBoxLayout,
        QMainWindow,
        QStackedWidget,
        QVBoxLayout,
        QWidget,
    )

    from astra_trade.apps.desktop.services.status_ws import StatusWebSocketThread
    from astra_trade.apps.desktop.theme.app_icon import load_app_icon, set_title_bar_dark
    from astra_trade.apps.desktop.theme.theme_manager import ThemeName
    from astra_trade.apps.desktop.tray import install_tray
    from astra_trade.apps.desktop.utils.error_formatter import format_api_error
    from astra_trade.apps.desktop.viewmodels.context import parse_ui_settings
    from astra_trade.apps.desktop.views.agent_config import AgentConfigPage
    from astra_trade.apps.desktop.views.ai_agent import AiAgentPage
    from astra_trade.apps.desktop.views.ai_logs import AiLogsPage
    from astra_trade.apps.desktop.views.dashboard import DashboardPage
    from astra_trade.apps.desktop.views.exchange import ExchangePage
    from astra_trade.apps.desktop.views.llm import LlmPage
    from astra_trade.apps.desktop.views.market import MarketPage
    from astra_trade.apps.desktop.views.risk import RiskPage
    from astra_trade.apps.desktop.views.settings import SettingsPage
    from astra_trade.apps.desktop.views.signals import SignalsPage
    from astra_trade.apps.desktop.views.strategy import StrategyPage
    from astra_trade.apps.desktop.views.trade_logs import TradeLogsPage
    from astra_trade.apps.desktop.views.trading import TradingPage
    from astra_trade.apps.desktop.widgets.close_dialog import CloseDialog
    from astra_trade.apps.desktop.widgets.confirm_dialog import confirm
    from astra_trade.apps.desktop.widgets.sidebar import Sidebar
    from astra_trade.apps.desktop.widgets.toast import show_toast
    from astra_trade.apps.desktop.widgets.top_status_bar import TopStatusBar

    ui = context or DesktopContext()
    tokens = ui.theme.tokens
    status_loading = False
    status_pending = False
    ui_settings_loaded = False
    sidebar: Any | None = None

    def apply_ui_settings(data: object) -> None:
        """把持久化的 UI 设置同步到运行上下文，并按需纠正主题。"""
        nonlocal ui_settings_loaded
        ui_settings_loaded = True
        parsed = parse_ui_settings(data)
        ui.close_action = parsed["close_action"]
        ui.close_prompt = parsed["close_prompt"]
        ui.tray_notify = parsed["tray_notify"]
        # 盘口配色走广播：已构建的行情页会立即按新方案重绘。
        ui.set_depth_color(parsed["depth_color"])
        ui.set_kline_session_mode(parsed["kline_session_mode"])
        # 导航栏收起状态同样持久化，启动时直接恢复且不回写。
        if sidebar is not None:
            sidebar.set_collapsed(parsed["sidebar_collapsed"])
        # 行情页盘口面板的收起状态同理恢复；save 缺省为假，不会触发回写。
        market_page = pages.get("market")
        if market_page is not None:
            market_page.set_side_collapsed(parsed["market_side_collapsed"])
        if parsed["theme"] != ui.theme.tokens.name:
            ui.theme.set_theme(ThemeName(parsed["theme"]))
            app_instance = QApplication.instance()
            if app_instance is not None:
                ui.theme.apply(app_instance)

    def load_ui_settings_deferred() -> None:
        """后台就绪后补偿加载持久化 UI 设置；失败则在下次状态刷新时重试。"""
        nonlocal ui_settings_loaded
        if ui_settings_loaded:
            return
        ui.fetch_async(
            lambda client: client.ui_settings(),
            apply_ui_settings,
            lambda _message: None,
        )

    page_specs = [
        ("dashboard", "仪表盘", DashboardPage),
        ("market", "行情中心", MarketPage),
        ("signals", "机会信号", SignalsPage),
        ("ai_agent", "AI Agent", AiAgentPage),
        ("strategy", "策略管理", StrategyPage),
        ("trading", "交易管理", TradingPage),
        ("trade_logs", "交易与风控日志", TradeLogsPage),
        ("ai_logs", "模型日志与审计", AiLogsPage),
        ("exchange", "交易所配置", ExchangePage),
        ("llm", "模型配置", LlmPage),
        ("agent_config", "Agent 配置", AgentConfigPage),
        ("risk", "风控配置", RiskPage),
        ("settings", "系统设置", SettingsPage),
    ]
    page_labels = {page_id: label for page_id, label, _ in page_specs}

    class MainWindow(QMainWindow):  # type: ignore[misc]
        """主窗口，负责关闭到托盘与定时刷新。"""

        _tray: Any | None = None
        _quitting: bool = False

        def request_exit(self) -> None:
            """托盘菜单退出入口；需要停止后台。"""
            if self._quitting:
                return
            parent = self if self.isVisible() else None
            if confirm(
                parent,
                "退出程序",
                "退出将停止所有的服务，确认退出？",
                danger=True,
                note="将停止的服务：Supervisor、Agent、Worker（含止损监控）",
            ):
                self._shutdown_and_quit()

        def _shutdown_and_quit(self) -> bool:
            """停止后台进程并退出 UI。"""
            self._quitting = True
            thread = getattr(self, "_ws_thread", None)
            if thread is not None:
                thread.stop()
            context = getattr(self, "_context", None)
            if context is not None:
                if context.connected:
                    context.call("shutdown")
                context.close()
            QApplication.quit()
            return True

        def _save_close_choice(self, action: str, remember: bool) -> None:
            """保存关闭选择，供下次启动和系统设置使用。"""
            context = getattr(self, "_context", None)
            if context is None:
                return
            context.close_action = action
            context.close_prompt = not remember
            context.call(
                "update_ui_settings",
                {
                    "close_action": action,
                    "close_prompt": not remember,
                },
            )

        def closeEvent(self, event: Any) -> None:
            """关闭窗口时按配置提示或直接执行上次选择。"""
            if self._quitting:
                event.accept()
                return

            context = getattr(self, "_context", None)
            can_background = self._tray is not None and self._tray.isVisible()
            default_action = context.close_action if context is not None else "background"
            show_prompt = context.close_prompt if context is not None else True

            if show_prompt:
                decision = CloseDialog.ask(
                    self,
                    can_background=can_background,
                    default_action=default_action,
                )
                if decision is None:
                    event.ignore()
                    return
                self._save_close_choice(decision.action, decision.remember)
                action = decision.action
            else:
                action = default_action

            if action == "background" and can_background:
                event.ignore()
                self.hide()
                should_notify = context.tray_notify if context is not None else True
                if self._tray is not None and should_notify:
                    self._tray.showMessage(
                        "AstraTrade AI",
                        "已最小化到系统托盘，后台继续运行。",
                    )
                return

            if self._shutdown_and_quit():
                event.accept()
            else:
                event.ignore()

    window = MainWindow()
    window.setWindowTitle("AstraTrade AI")
    window.setWindowIcon(load_app_icon())
    window.resize(1600, 900)
    window.setMinimumSize(1280, 800)

    root = QWidget(window)
    root.setObjectName("AppRoot")
    root_layout = QHBoxLayout(root)
    root_layout.setContentsMargins(0, 0, 0, 0)
    root_layout.setSpacing(0)

    sidebar = Sidebar([(item[0], item[1]) for item in page_specs], tokens, root)
    root_layout.addWidget(sidebar)

    right = QWidget(root)
    right.setObjectName("RightPane")
    right_layout = QVBoxLayout(right)
    right_layout.setContentsMargins(0, 0, 0, 0)
    right_layout.setSpacing(0)
    topbar = TopStatusBar(tokens, right)
    right_layout.addWidget(topbar)

    stack = QStackedWidget(right)
    pages: dict[str, Any] = {}
    for page_id, _, page_class in page_specs:
        page = page_class(ui, stack)
        pages[page_id] = page
        stack.addWidget(page)
    right_layout.addWidget(stack, 1)
    root_layout.addWidget(right, 1)
    window.setCentralWidget(root)

    def select_page(page_id: str) -> None:
        """切换页面、更新顶栏面包屑并刷新。"""
        page = pages.get(page_id)
        if page is None:
            return
        stack.setCurrentWidget(page)
        topbar.set_breadcrumb(sidebar.section_of(page_id), page_labels.get(page_id, page_id))
        page.refresh()

    def on_status_clicked(name: str) -> None:
        """顶栏进程/交易所状态灯点击跳转对应管理页面。"""
        if name == "htx":
            sidebar.select("exchange")
            return
        if name in {"supervisor", "agent", "worker"}:
            sidebar.select("settings")
            settings_page = pages.get("settings")
            if settings_page is not None and hasattr(settings_page, "select_tab"):
                settings_page.select_tab("运行维护")

    def sync_account_scope() -> None:
        """把顶部栏选中的账户广播给页面。

        业务页面据此按账户取数，并在页头展示当前账户归属；
        全局配置页（``account_scoped = False``）会自行忽略。
        """
        ui.apply_account(topbar.current_account())
        scope = ui.account_scope()
        # 顶部栏只标交易所作用域：账户本身已由右侧下拉展示，写全量会与下拉重复。
        topbar.set_scope(ui.exchange_scope() if ui.account_id > 0 else "")
        topbar.set_environment(bool(ui.account_demo) if ui.account_id > 0 else None)
        for page in pages.values():
            setter = getattr(page, "set_account_scope", None)
            if setter is not None:
                setter(scope)

    applied_account_id = 0

    def refresh_status(force: bool = False) -> None:
        """异步刷新顶部进程状态，避免阻塞 UI。"""
        nonlocal status_loading, status_pending
        if status_loading:
            if force:
                status_pending = True
            return
        status_loading = True
        status_pending = False
        # 风控状态属于账户级：按当前选中账户取，未选账户时保持旧行为。
        account_id = topbar.current_account_id()
        risk_params = {"account_id": account_id} if account_id > 0 else {}

        def fetch(client: object) -> dict[str, object]:
            result: dict[str, object] = {}
            for key, method in (
                ("status", "status"),
                ("exchange", "exchange_status"),
                ("risk", "risk_config"),
                ("selectable", "selectable_accounts"),
            ):
                kwargs = risk_params if key == "risk" else {}
                try:
                    result[key] = getattr(client, method)(**kwargs)
                except Exception as exc:
                    # 原因会展示到状态灯悬停提示，转成人话而不是异常原文。
                    result[key] = {"error": format_api_error(exc)[0]}
            return result

        def apply(data: object) -> None:
            nonlocal status_loading, status_pending, applied_account_id
            status_loading = False
            if not isinstance(data, dict):
                if status_pending:
                    status_pending = False
                    refresh_status()
                return
            load_ui_settings_deferred()
            supervisor = data.get("status")
            if hasattr(supervisor, "model_dump"):
                supervisor = supervisor.model_dump()
            supervisor = supervisor if isinstance(supervisor, dict) else {}
            raw_processes = supervisor.get("processes")
            # Pydantic 的 tuple 字段在 model_dump() 后仍是 tuple，不能只接受
            # list，否则进程列表会被误判为空，Agent / Worker 永远显示离线。
            processes = list(raw_processes) if isinstance(raw_processes, (list, tuple)) else []
            states = {
                str(item.get("name")): str(item.get("state"))
                for item in processes
                if isinstance(item, dict)
            }
            # status 请求失败时 fetch 会填入 error 字段；此时拿不到进程
            # 列表，灯色应表示“不可达”而不是“已连接但未就绪”。
            status_error = str(supervisor.get("error") or "") if not processes else ""
            exchange = data.get("exchange")
            exchange = exchange if isinstance(exchange, dict) else {}
            risk = data.get("risk")
            risk = risk if isinstance(risk, dict) else {}
            selectable = data.get("selectable")
            selectable = (
                [item for item in selectable if isinstance(item, dict)]
                if isinstance(selectable, list)
                else []
            )
            topbar.set_statuses(
                supervisor=("ok" if processes else "offline" if status_error else "warning"),
                agent=_status(states.get("agent")),
                worker=_status(states.get("worker")),
                htx=("ok" if exchange.get("configured") else "warning"),
            )
            # 读取失败时灯转离线并在悬停展示原因，避免“黄色警告”被误解
            # 为服务仍在运行；成功后清除上一轮的原因。
            tip_reason = f"无法读取后台状态：{status_error}" if status_error else ""
            for name in ("supervisor", "agent", "worker"):
                topbar.set_status_reason(name, tip_reason)
            exchange_error = (
                str(exchange.get("error") or "") if not exchange.get("configured") else ""
            )
            topbar.set_status_reason(
                "htx",
                f"无法读取交易所配置：{exchange_error}" if exchange_error else "",
            )
            topbar.set_accounts(selectable)
            # 下拉重建后选中项即后端正在生效的默认账户，据此校准已应用账户。
            applied_account_id = topbar.current_account_id()
            sync_account_scope()
            sidebar.set_backend_status(
                "ok" if processes else "warning",
                "后台运行中" if processes else "等待后台",
            )
            topbar.set_kill_switch(bool(risk.get("global_stop")))
            if status_pending:
                status_pending = False
                refresh_status()

        def fail(message: str) -> None:
            nonlocal status_loading, status_pending
            status_loading = False
            topbar.show_disconnected(message)
            sidebar.set_backend_status("error", "后台未连接")
            if status_pending:
                status_pending = False
                refresh_status()

        ui.fetch_async(fetch, apply, fail)

    def toggle_global_stop() -> None:
        """全局停止/恢复新开仓（按当前账户）。"""
        account_id = topbar.current_account_id()
        account_args = {"account_id": account_id} if account_id > 0 else {}
        current = ui.call("risk_config", **account_args)
        stopped = bool(current.get("global_stop")) if isinstance(current, dict) else False
        if not stopped and not confirm(
            window,
            "全局停止",
            "停止所有策略的新开仓；撤单、减仓、止损和平仓仍然可用。确认？",
            danger=True,
        ):
            return
        result = ui.call("kill_switch", not stopped, "ui", **account_args)
        if isinstance(result, dict):
            # 提示挂在内容区（stack）上，避免盖住顶部状态栏与账户切换。
            show_toast(
                stack,
                "已恢复新开仓" if stopped else "已全局停止新开仓",
                tokens,
                level="success",
            )
            refresh_status()
        else:
            show_toast(stack, ui.last_error, tokens, level="error")

    def show_notifications() -> None:
        """展示最近一次后台错误。"""
        show_toast(stack, ui.last_error or "暂无新通知", tokens)

    def refresh_current(force: bool = False) -> None:
        """刷新当前页面。

        Args:
            force: 手动刷新时为 ``True``，忽略页面自身的降频策略。
        """
        page = stack.currentWidget()
        if force and hasattr(page, "force_refresh"):
            page.force_refresh()
            return
        if hasattr(page, "refresh"):
            page.refresh()

    def switch_account(account_id: int) -> None:
        """切换全局默认账户；切换会重建 Worker 运行时。"""
        nonlocal applied_account_id
        if account_id <= 0 or account_id == applied_account_id:
            return
        if not confirm(
            window,
            "切换交易账户",
            "切换后后台会重新加载账户，策略循环与止损监控会短暂中断。确认切换？",
            danger=True,
            note="当前页面数据会立即按新账户刷新",
        ):
            refresh_status()
            return
        result = ui.call("switch_account", account_id)
        if not isinstance(result, dict):
            show_toast(stack, ui.last_error or "切换失败", tokens, level="error")
            refresh_status()
            return
        applied_account_id = account_id
        # 先对齐下拉选中项，再广播作用域，避免同步时用旧选中覆盖新上下文。
        topbar.select_account(account_id)
        sync_account_scope()
        show_toast(stack, "交易账户已切换", tokens, level="success")
        refresh_status()
        refresh_current(force=True)

    sidebar.page_selected.connect(select_page)

    def save_sidebar_collapsed(collapsed: bool) -> None:
        """把导航栏收起状态写入 ui 设置，下次启动直接恢复。"""
        ui.call("update_ui_settings", {"sidebar_collapsed": collapsed})

    sidebar.collapsed_changed.connect(save_sidebar_collapsed)

    def save_market_side_collapsed(collapsed: bool) -> None:
        """把行情页盘口面板收起状态写入 ui 设置，下次启动直接恢复。"""
        ui.call("update_ui_settings", {"market_side_collapsed": collapsed})

    market_page = pages.get("market")
    if market_page is not None:
        market_page.side_collapsed_changed.connect(save_market_side_collapsed)

    for page in pages.values():
        page.navigation_requested.connect(sidebar.select)
    topbar.global_stop_clicked.connect(toggle_global_stop)
    topbar.notifications_clicked.connect(show_notifications)
    topbar.account_switched.connect(switch_account)
    topbar.status_clicked.connect(on_status_clicked)
    # 交易所页账户行的切换动作与顶部栏下拉走同一套确认 + 重载流程。
    exchange_switch = getattr(pages.get("exchange"), "account_switch_requested", None)
    if exchange_switch is not None:
        exchange_switch.connect(switch_account)
    exchange_changed = getattr(pages.get("exchange"), "accounts_changed", None)
    if exchange_changed is not None:
        exchange_changed.connect(lambda: refresh_status(force=True))

    def apply_theme(new_tokens: Any) -> None:
        """主题切换后同步自绘控件颜色与原生标题栏配色。"""
        sidebar.apply_theme(new_tokens)
        topbar.apply_theme(new_tokens)
        # QSS 管不到 DWM 绘制的标题栏，需单独切换明暗。
        set_title_bar_dark(window, getattr(new_tokens, "name", "") == "dark")

    ui.theme.add_listener(apply_theme)

    timer = QTimer(window)
    timer.setInterval(15_000)
    timer.timeout.connect(refresh_status)
    timer.start()

    page_timer = QTimer(window)
    page_timer.setInterval(10_000)
    page_timer.timeout.connect(refresh_current)
    page_timer.start()

    def refresh_dashboard() -> None:
        """仪表盘可见时高频刷新，让余额与盈亏跟随 Worker 快照。"""
        page = stack.currentWidget()
        if page is pages.get("dashboard") and hasattr(page, "refresh"):
            page.refresh()

    dashboard_timer = QTimer(window)
    dashboard_timer.setInterval(5_000)
    dashboard_timer.timeout.connect(refresh_dashboard)
    dashboard_timer.start()

    from astra_trade.libs.common.config import get_settings

    settings = get_settings()
    ws_thread = StatusWebSocketThread(settings.supervisor_url, ui.token)

    def on_ws_event(_: dict[str, object]) -> None:
        """收到状态事件后刷新顶部状态。"""
        refresh_status()

    def on_ws_connection(connected: bool, message: str) -> None:
        """显示 WebSocket 断线状态。"""
        if not connected:
            topbar.show_disconnected(message)
            sidebar.set_backend_status("error", "连接中断")

    ws_thread.event_received.connect(on_ws_event)
    ws_thread.connection_changed.connect(on_ws_connection)
    if ui.token:
        ws_thread.start()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(ws_thread.stop)
            app.aboutToQuit.connect(ui.close)

    from PySide6.QtGui import QKeySequence, QShortcut

    refresh_shortcut = QShortcut(QKeySequence("F5"), window)
    refresh_shortcut.activated.connect(lambda: refresh_current(force=True))
    search_shortcut = QShortcut(QKeySequence("Ctrl+K"), window)
    search_shortcut.activated.connect(lambda: select_page("strategy"))

    sidebar.select("dashboard")
    refresh_status()

    tray = install_tray(window)
    if tray is not None:
        window._tray = tray

    window._pages = pages
    window._sidebar = sidebar
    window._stack = stack
    window._topbar = topbar
    window._context = ui
    window._ws_thread = ws_thread
    # 初始主题不触发监听器，这里按当前令牌显式设置一次标题栏配色。
    set_title_bar_dark(window, tokens.name == "dark")
    return window


def _status(value: object) -> str:
    """把后台状态转换为指示灯状态。"""
    if value is True or value in {"ok", "healthy", "running", "ready"}:
        return "ok"
    if value in {"starting", "degraded", "warning"}:
        return "warning"
    if value in {"error", "failed", "stopped", "offline"}:
        return "error"
    return "offline"


__all__ = ["create_main_window"]
