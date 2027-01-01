"""主窗口：左侧导航 + 顶部状态栏 + 页面栈。"""

from __future__ import annotations

from typing import Any

from astra_trade.desktop.stores.context import DesktopContext


def create_main_window(context: DesktopContext | None = None) -> Any:
    """创建完整桌面主窗口。

    Args:
        context: UI 上下文；省略时自动读取后台服务令牌。

    Returns:
        配置好导航、状态栏、页面栈与托盘的 Qt 主窗口。
    """
    from PySide6.QtCore import QEvent, QObject, Qt, QTimer
    from PySide6.QtWidgets import (
        QApplication,
        QDialog,
        QHBoxLayout,
        QMainWindow,
        QStackedWidget,
        QVBoxLayout,
        QWidget,
    )

    from astra_trade.desktop.api.status_ws import StatusWebSocketThread
    from astra_trade.desktop.components.common.confirm_dialog import confirm
    from astra_trade.desktop.components.common.loading import LoadingOverlay
    from astra_trade.desktop.components.common.toast import show_toast
    from astra_trade.desktop.components.layout.close_dialog import CloseDialog
    from astra_trade.desktop.components.layout.sidebar import Sidebar
    from astra_trade.desktop.components.layout.top_status_bar import TopStatusBar
    from astra_trade.desktop.layouts.tray import install_tray
    from astra_trade.desktop.stores.context import parse_ui_settings
    from astra_trade.desktop.styles.app_icon import load_app_icon, set_title_bar_dark
    from astra_trade.desktop.styles.theme_manager import ThemeName, current_stylesheet
    from astra_trade.desktop.utils.error_formatter import format_api_error
    from astra_trade.desktop.views.audit.ai_logs import AiLogsPage
    from astra_trade.desktop.views.audit.trade_logs import TradeLogsPage
    from astra_trade.desktop.views.config.agent_config import AgentConfigPage
    from astra_trade.desktop.views.config.exchange import ExchangePage
    from astra_trade.desktop.views.config.llm import LlmPage
    from astra_trade.desktop.views.config.risk import RiskPage
    from astra_trade.desktop.views.config.sentiment_config import SentimentConfigPage
    from astra_trade.desktop.views.config.settings import SettingsPage
    from astra_trade.desktop.views.config.signal_config import SignalConfigPage
    from astra_trade.desktop.views.overview.dashboard import DashboardPage
    from astra_trade.desktop.views.overview.market import MarketPage
    from astra_trade.desktop.views.trading.ai_agent import AiAgentPage
    from astra_trade.desktop.views.trading.signals import SignalsPage
    from astra_trade.desktop.views.trading.strategy import StrategyPage
    from astra_trade.desktop.views.trading.trading import TradingPage

    # 行情图表依赖 pyqtgraph/numpy，首次导入较慢；提前在启动阶段预热，
    # 避免第一次点开行情页时才加载依赖导致界面卡顿。
    _preload_chart_backend()

    ui = context or DesktopContext()
    tokens = ui.theme.tokens
    status_loading = False
    status_pending = False
    ui_settings_loaded = False
    sidebar: Any | None = None
    # 行情页延迟创建时暂存盘口面板收起状态，等页面真正构建后再恢复。
    saved_market_side_collapsed: bool | None = None
    # 异步构建页面期间用于取消过期切换的令牌。
    pending_page_token = 0
    # 顶栏状态灯跳到尚未创建的系统设置页时，待页面构建后补切的页签。
    pending_settings_tab: str | None = None

    def apply_ui_settings(data: object) -> None:
        """把持久化的 UI 设置同步到运行上下文，并按需纠正主题。"""
        nonlocal ui_settings_loaded, saved_market_side_collapsed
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
        # 行情页盘口面板的收起状态同理恢复；未创建时先记下，创建后补做。
        saved_market_side_collapsed = parsed["market_side_collapsed"]
        market_page = pages.get("market")
        if market_page is not None:
            market_page.set_side_collapsed(parsed["market_side_collapsed"])
        if parsed["theme"] != ui.theme.tokens.name:
            app_instance = QApplication.instance()
            ui.theme.set_theme(ThemeName(parsed["theme"]), app=app_instance)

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
        ("ai_agent", "AI Agent", AiAgentPage),
        ("signals", "机会信号", SignalsPage),
        ("strategy", "策略管理", StrategyPage),
        ("trading", "交易管理", TradingPage),
        ("trade_logs", "交易与风控日志", TradeLogsPage),
        ("ai_logs", "模型日志与审计", AiLogsPage),
        ("exchange", "交易所配置", ExchangePage),
        ("llm", "模型配置", LlmPage),
        ("agent_config", "Agent配置", AgentConfigPage),
        ("sentiment_config", "舆情配置", SentimentConfigPage),
        ("signal_config", "信号配置", SignalConfigPage),
        ("risk", "风控配置", RiskPage),
        ("settings", "系统设置", SettingsPage),
    ]
    page_labels = {page_id: label for page_id, label, _ in page_specs}
    page_classes = {page_id: page_class for page_id, _, page_class in page_specs}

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
                "退出将停止后台服务与自动交易，确认退出？",
                danger=True,
                note="将停止：后台服务、AI 研判、交易执行（含止损监控）",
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
    right_layout.addWidget(stack, 1)
    root_layout.addWidget(right, 1)
    window.setCentralWidget(root)

    def apply_container_palette(target_tokens: Any) -> None:
        """局部 QSS 不再覆盖主窗口容器，改用调色板同步页面底色。"""
        from PySide6.QtGui import QColor, QPalette

        palette = window.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor(target_tokens.bg))
        window.setPalette(palette)
        for container in (root, right):
            container.setAutoFillBackground(True)
            container.setPalette(palette)

    apply_container_palette(tokens)

    def style_page(page: Any) -> None:
        """给单个页面根控件应用当前主题 QSS。

        隐藏页面不参与主题切换时的样式重刷，切回显示前在这里补应用，
        避免全局 setStyleSheet 重刷所有已创建页面造成卡顿。
        """
        if page is None:
            return
        qss = ui.theme.stylesheet()
        if page.styleSheet() != qss:
            page.setStyleSheet(qss)

    def ensure_page(page_id: str) -> Any | None:
        """按需创建页面并接线，避免启动时构建全部页面拖慢主题切换。

        未访问的页面不加入控件树，主题 QSS 重刷时也就无需重新 polish，
        切换主题的冻结时间只与可见页面数量相关。
        """
        page = pages.get(page_id)
        if page is not None:
            return page
        page_class = page_classes.get(page_id)
        if page_class is None:
            return None
        page = page_class(ui, stack)
        pages[page_id] = page
        stack.addWidget(page)
        style_page(page)
        page.navigation_requested.connect(sidebar.select)
        if page_id == "market":
            page.side_collapsed_changed.connect(save_market_side_collapsed)
            if saved_market_side_collapsed is not None:
                page.set_side_collapsed(saved_market_side_collapsed)
        elif page_id == "exchange":
            exchange_switch = getattr(page, "account_switch_requested", None)
            if exchange_switch is not None:
                exchange_switch.connect(switch_account)
            exchange_changed = getattr(page, "accounts_changed", None)
            if exchange_changed is not None:
                exchange_changed.connect(lambda: refresh_status(force=True))
        setter = getattr(page, "set_account_scope", None)
        if setter is not None:
            setter(ui.account_scope())
        return page

    # 仅包含较重自绘图表、首次构建耗时明显的页面在加载时展示遮罩。
    _PAGE_LOAD_OVERLAY_IDS = {"market"}
    page_overlay = LoadingOverlay(stack, text="正在加载页面…", color=tokens.accent)

    class _ThemeScopeFilter(QObject):
        """给无已样式祖先的顶层窗口（弹窗、菜单、提示）补应用当前主题 QSS。"""

        def eventFilter(self, watched: Any, event: Any) -> bool:
            """顶层窗口显示时按需套用当前主题样式。"""
            if event.type() == QEvent.Type.Show and isinstance(watched, QWidget):
                self._style_top_level(watched)
            return False

        def _style_top_level(self, widget: Any) -> None:
            """同步顶层对话框标题栏明暗，并给无已样式祖先的独立窗口套用 QSS。"""
            if not widget.isWindow() or isinstance(widget, QMainWindow):
                return
            if isinstance(widget, QDialog) and not (
                widget.windowFlags() & Qt.WindowType.FramelessWindowHint
            ):
                set_title_bar_dark(widget, ui.theme.theme is ThemeName.DARK)
            qss = current_stylesheet()
            if not qss:
                return
            if widget.property("_astraThemeScoped"):
                if widget.styleSheet() != qss:
                    widget.setStyleSheet(qss)
                return
            parent = widget.parentWidget()
            while parent is not None:
                if parent.styleSheet():
                    return
                parent = parent.parentWidget()
            if widget.styleSheet():
                return
            widget.setStyleSheet(qss)
            widget.setProperty("_astraThemeScoped", True)

    theme_filter = _ThemeScopeFilter(window)
    app_instance = QApplication.instance()
    if app_instance is not None:
        app_instance.installEventFilter(theme_filter)
    window._theme_filter = theme_filter

    def select_page(page_id: str) -> None:
        """切换页面（按需创建）、更新顶栏面包屑并刷新。

        首次打开尚未构建的页面时，先刷新选中态并显示加载遮罩，
        把页面构建放到下一轮事件循环，避免点击后无反馈地短暂冻结。
        """
        nonlocal pending_page_token
        if page_classes.get(page_id) is None:
            return
        topbar.set_breadcrumb(sidebar.section_of(page_id), page_labels.get(page_id, page_id))
        page = pages.get(page_id)
        if page is not None:
            pending_page_token += 1
            page_overlay.hide_overlay()
            style_page(page)
            stack.setCurrentWidget(page)
            page.refresh()
            return
        # 启动阶段窗口尚未显示：同步创建首页，保证返回时首屏与页面字典就绪。
        if not window.isVisible() or not pages:
            pending_page_token += 1
            page = ensure_page(page_id)
            if page is None:
                return
            stack.setCurrentWidget(page)
            page.refresh()
            return
        pending_page_token += 1
        token = pending_page_token
        # 含图表的行情页构建较重，先展示主题遮罩；其余页面构建很快，
        # 只需让选中态先绘制一帧即可避免点击后无反馈的冻结感。
        use_overlay = page_id in _PAGE_LOAD_OVERLAY_IDS
        if use_overlay:
            page_overlay.show_overlay("正在加载页面…")
            page_overlay.repaint()
        QApplication.processEvents()

        def finish_overlay() -> None:
            if token == pending_page_token and page_overlay.isVisible():
                page_overlay.hide_overlay()

        def build_page() -> None:
            nonlocal pending_page_token, pending_settings_tab
            if token != pending_page_token:
                return
            page = ensure_page(page_id)
            if page is None:
                if use_overlay:
                    page_overlay.hide_overlay()
                return
            stack.setCurrentWidget(page)
            if page_id == "settings" and pending_settings_tab:
                if hasattr(page, "select_tab"):
                    page.select_tab(pending_settings_tab)
                pending_settings_tab = None
            page.refresh()
            if use_overlay:
                # 等新页面首帧绘制后再收起遮罩，避免闪现旧页面。
                QTimer.singleShot(0, finish_overlay)

        QTimer.singleShot(0, build_page)

    def on_status_clicked(name: str) -> None:
        """顶栏进程/交易所状态灯点击跳转对应管理页面。"""
        nonlocal pending_settings_tab
        if name == "htx":
            sidebar.select("exchange")
            return
        if name in {"backend", "agent", "worker"}:
            settings_page = pages.get("settings")
            if settings_page is not None:
                sidebar.select("settings")
                if hasattr(settings_page, "select_tab"):
                    settings_page.select_tab("运行维护")
                return
            pending_settings_tab = "运行维护"
            sidebar.select("settings")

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
            status_payload = data.get("status")
            if hasattr(status_payload, "model_dump"):
                status_payload = status_payload.model_dump()
            status_payload = status_payload if isinstance(status_payload, dict) else {}
            raw_runtimes = status_payload.get("runtimes")
            # Pydantic 的 tuple 字段在 model_dump() 后仍是 tuple，两种序列都接受。
            runtimes = list(raw_runtimes) if isinstance(raw_runtimes, (list, tuple)) else []
            runtime_states = {
                str(item.get("name")): str(item.get("state"))
                for item in runtimes
                if isinstance(item, dict)
            }
            backend_state = str(status_payload.get("state") or "")
            # status 请求失败时 fetch 会填入 error 字段；此时拿不到状态，灯色应表示“不可达”。
            status_error = str(status_payload.get("error") or "") if not backend_state else ""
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
            if not backend_state:
                backend_status = "offline" if status_error else "warning"
                agent_status = "offline"
                worker_status = "offline"
            else:
                backend_status = _status(backend_state)
                agent_status = _status(runtime_states.get("agent", backend_state))
                worker_status = _status(runtime_states.get("worker", backend_state))
            topbar.set_statuses(
                backend=backend_status,
                agent=agent_status,
                worker=worker_status,
                htx=("ok" if exchange.get("configured") else "warning"),
            )
            # 读取失败时灯转离线并在悬停展示原因，避免“黄色警告”被误解
            # 为服务仍在运行；成功后清除上一轮的原因。
            tip_reason = f"无法读取后台状态：{status_error}" if status_error else ""
            for name in ("backend", "agent", "worker"):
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
                "ok" if backend_state else "warning",
                "后台运行中" if backend_state else "等待后台",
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
        """异步全局停止/恢复新开仓（按当前账户，不阻塞 Qt 主线程）。"""
        account_id = topbar.current_account_id()
        account_args = {"account_id": account_id} if account_id > 0 else {}
        topbar.stop_button.setEnabled(False)

        def fetch_cfg(client: Any) -> dict[str, Any]:
            res = client.risk_config(**account_args)
            return res if isinstance(res, dict) else {}

        def on_cfg(current: Any) -> None:
            stopped = bool(current.get("global_stop")) if isinstance(current, dict) else False
            if not stopped and not confirm(
                window,
                "全局停止",
                "停止所有策略的新开仓；撤单、减仓、止损和平仓仍然可用。确认？",
                danger=True,
            ):
                topbar.stop_button.setEnabled(True)
                return

            def do_toggle(client: Any) -> Any:
                return client.kill_switch(not stopped, "ui", **account_args)

            def on_done(result: Any) -> None:
                topbar.stop_button.setEnabled(True)
                msg = "已恢复新开仓" if stopped else "已全局停止新开仓"
                if isinstance(result, dict):
                    _record_alert(msg)
                    show_toast(stack, msg, tokens, level="success")
                    refresh_status()
                else:
                    show_toast(stack, "操作失败", tokens, level="error")

            def on_err(err_msg: str) -> None:
                topbar.stop_button.setEnabled(True)
                _record_alert(f"全局开关失败: {err_msg}")
                show_toast(stack, err_msg, tokens, level="error")

            ui.fetch_async(do_toggle, on_done, on_err)

        def on_cfg_err(err_msg: str) -> None:
            topbar.stop_button.setEnabled(True)
            _record_alert(f"读取风控状态失败: {err_msg}")
            show_toast(stack, err_msg, tokens, level="error")

        ui.fetch_async(fetch_cfg, on_cfg, on_cfg_err)

    _alerts: list[str] = []

    def _record_alert(message: str) -> None:
        from datetime import datetime

        text = str(message or "").strip()
        if not text:
            return
        stamp = datetime.now().strftime("%H:%M:%S")
        _alerts.insert(0, f"[{stamp}] {text}")
        del _alerts[50:]
        topbar.set_notification_count(len(_alerts))

    def emergency_close_all() -> None:
        """紧急一键全平并撤单（异步执行，带危险二次确认）。"""
        account_id = topbar.current_account_id()
        if account_id <= 0:
            show_toast(stack, "请先选择交易账户", tokens, level="warning")
            return
        if not confirm(
            window,
            "紧急一键全平与撤单",
            "将立即撤销当前账户全部未成交委托，并市价平掉全部持仓。确认执行？",
            danger=True,
            note="该操作不可撤销；建议极端行情下使用。",
        ):
            return
        topbar.emergency_close_button.setEnabled(False)

        def do_close(client: Any) -> dict[str, int]:
            canceled = 0
            closed = 0
            orders = client.orders(limit=200, account_id=account_id)
            open_states = {"pending_new", "new", "partially_filled", "cancel_pending"}
            for item in orders:
                if str(item.get("status") or "").lower() in open_states:
                    oid = str(item.get("local_order_id") or "")
                    if oid:
                        try:
                            client.cancel_order(oid, account_id=account_id)
                            canceled += 1
                        except Exception:
                            pass
            positions = client.positions(account_id=account_id)
            for pos in positions:
                sym = str(pos.get("symbol") or "")
                side = str(pos.get("position_side") or "")
                if sym and side in {"long", "short"}:
                    try:
                        client.close_position(
                            sym, side, reason="emergency_close_all", account_id=account_id
                        )
                        closed += 1
                    except Exception:
                        pass
            return {"canceled": canceled, "closed": closed}

        def on_done(res: Any) -> None:
            topbar.emergency_close_button.setEnabled(True)
            canceled = int((res or {}).get("canceled", 0)) if isinstance(res, dict) else 0
            closed = int((res or {}).get("closed", 0)) if isinstance(res, dict) else 0
            msg = f"一键全平完成：撤单 {canceled} 笔，平仓 {closed} 笔"
            _record_alert(msg)
            show_toast(stack, msg, tokens, level="success")
            refresh_status(force=True)
            refresh_current(force=True)

        def on_err(err_msg: str) -> None:
            topbar.emergency_close_button.setEnabled(True)
            _record_alert(f"一键全平失败: {err_msg}")
            show_toast(stack, err_msg, tokens, level="error")

        ui.fetch_async(do_close, on_done, on_err)

    def show_notifications() -> None:
        """展示最近告警记录弹窗。"""
        if not _alerts:
            if ui.last_error:
                _record_alert(ui.last_error)
            else:
                show_toast(stack, "暂无新通知", tokens)
                return
        from astra_trade.desktop.components.common.message_dialog import MessageDialog

        MessageDialog.show_text(
            window,
            "最近告警与通知",
            "\n".join(_alerts),
            subtitle=f"共 {len(_alerts)} 条记录（仅当前会话保留，完整记录请查看审计中心）",
        )
        topbar.set_notification_count(0)

    def refresh_current(force: bool = False) -> None:
        """刷新当前页面。

        Args:
            force: 手动刷新时为 ``True``，忽略页面自身的降频策略。
        """
        page = stack.currentWidget()
        if not force and page is pages.get("dashboard"):
            # 仪表盘由专属 5s 定时器驱动，避免与 10s 全局定时器重叠重复请求。
            return
        if force and hasattr(page, "force_refresh"):
            page.force_refresh()
            return
        if hasattr(page, "refresh"):
            page.refresh()

    def switch_account(account_id: int) -> None:
        """异步切换全局默认账户；切换会重建 Worker 运行时。"""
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
        topbar.account_combo.setEnabled(False)

        def do_switch(client: Any) -> Any:
            return client.switch_account(account_id)

        def on_switched(result: Any) -> None:
            nonlocal applied_account_id
            topbar.account_combo.setEnabled(True)
            if not isinstance(result, dict):
                show_toast(stack, "切换失败", tokens, level="error")
                refresh_status()
                return
            applied_account_id = account_id
            topbar.select_account(account_id)
            sync_account_scope()
            show_toast(stack, "交易账户已切换", tokens, level="success")
            refresh_status()
            refresh_current(force=True)

        def on_err(err_msg: str) -> None:
            topbar.account_combo.setEnabled(True)
            _record_alert(f"切换账户失败: {err_msg}")
            show_toast(stack, err_msg, tokens, level="error")
            refresh_status()

        ui.fetch_async(do_switch, on_switched, on_err)

    sidebar.page_selected.connect(select_page)

    def save_sidebar_collapsed(collapsed: bool) -> None:
        """异步保存导航栏收起状态。"""
        ui.fetch_async(
            lambda client: client.update_ui_settings({"sidebar_collapsed": collapsed}),
            lambda _res: None,
            lambda _msg: None,
        )

    sidebar.collapsed_changed.connect(save_sidebar_collapsed)

    def save_market_side_collapsed(collapsed: bool) -> None:
        """异步保存行情页盘口面板收起状态。"""
        ui.fetch_async(
            lambda client: client.update_ui_settings({"market_side_collapsed": collapsed}),
            lambda _res: None,
            lambda _msg: None,
        )

    topbar.global_stop_clicked.connect(toggle_global_stop)
    topbar.emergency_close_clicked.connect(emergency_close_all)
    topbar.notifications_clicked.connect(show_notifications)
    topbar.account_switched.connect(switch_account)
    topbar.status_clicked.connect(on_status_clicked)

    def apply_theme(new_tokens: Any) -> None:
        """主题切换后只刷新可见作用域 QSS、自绘控件与原生标题栏配色。"""
        qss = ui.theme.stylesheet()
        sidebar.setStyleSheet(qss)
        topbar.setStyleSheet(qss)
        page_overlay.setStyleSheet(qss)
        style_page(stack.currentWidget())
        apply_container_palette(new_tokens)
        sidebar.apply_theme(new_tokens)
        topbar.apply_theme(new_tokens)
        # QSS 管不到 DWM 绘制的标题栏，需单独切换明暗（含已打开的顶层对话框）。
        is_dark = getattr(new_tokens, "name", "") == "dark"
        set_title_bar_dark(window, is_dark)
        app = QApplication.instance()
        if app is not None:
            for top in app.topLevelWidgets():
                if (
                    isinstance(top, QDialog)
                    and top.isVisible()
                    and not (top.windowFlags() & Qt.WindowType.FramelessWindowHint)
                ):
                    set_title_bar_dark(top, is_dark)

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

    from astra_trade.common.config.settings import get_settings

    settings = get_settings()
    ws_thread = StatusWebSocketThread(settings.backend_url, ui.token)
    ws_debounce = QTimer(window)
    ws_debounce.setSingleShot(True)
    ws_debounce.setInterval(400)
    ws_debounce.timeout.connect(refresh_status)

    def on_ws_event(_: dict[str, object]) -> None:
        """收到状态事件后合并防抖（400ms）刷新顶部状态，避免高频并发请求。"""
        if not ws_debounce.isActive():
            ws_debounce.start()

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

    from astra_trade.desktop.components.chat import ChatDrawer

    chat_drawer: ChatDrawer | None = None

    def open_chat_drawer(initial_prompt: str = "") -> None:
        nonlocal chat_drawer
        if chat_drawer is None:
            chat_drawer = ChatDrawer(window)
        if initial_prompt:
            chat_drawer.chat_view.input_bar.editor.setPlainText(initial_prompt)
        chat_drawer.show()
        chat_drawer.raise_()
        chat_drawer.activateWindow()

    refresh_shortcut = QShortcut(QKeySequence("F5"), window)
    refresh_shortcut.activated.connect(lambda: refresh_current(force=True))
    search_shortcut = QShortcut(QKeySequence("Ctrl+K"), window)
    search_shortcut.activated.connect(lambda: open_chat_drawer())
    window._open_chat_drawer = open_chat_drawer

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


def _preload_chart_backend() -> None:
    """预热行情图表依赖，避免首次进入行情页时集中导入导致卡顿。"""
    try:
        import pyqtgraph  # noqa: F401

        from astra_trade.desktop.components.charts import plot  # noqa: F401
    except ImportError:
        pass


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
