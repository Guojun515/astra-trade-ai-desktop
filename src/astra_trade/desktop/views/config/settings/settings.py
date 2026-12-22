"""系统设置页面：常规偏好与运行维护双页签布局。"""

from __future__ import annotations

import contextlib
import gc
import time
from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmapCache
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from astra_trade.common.utils import autostart, own_rss
from astra_trade.desktop.api.api_client import SupervisorApiClient
from astra_trade.desktop.components.common.combo import ComboBox
from astra_trade.desktop.components.common.confirm_dialog import confirm, error
from astra_trade.desktop.components.common.data_table import Column, DataTable
from astra_trade.desktop.components.common.forms import style_form
from astra_trade.desktop.components.common.inline_actions import InlineAction, InlineActionsCell
from astra_trade.desktop.components.common.loading import LoadingOverlay
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.components.common.underline_tabs import UnderlineTabs
from astra_trade.desktop.stores.context import DesktopContext, parse_ui_settings
from astra_trade.desktop.utils.labels import PROCESS_NAME, PROCESS_STATE, code_label
from astra_trade.desktop.views.base import BasePage

_OK_STATES = {"healthy", "ok", "running", "ready"}
_ERROR_STATES = {"error", "failed", "stopped", "degraded"}
# 未在运行的进程：只能“启动”，不能“停止”。
_STOPPED_STATES = {"stopped", "error", "failed", "offline"}
_PROCESS_ACTION_LABELS = {"start": "启动", "stop": "停止", "restart": "重启"}

_ROW_MIN_HEIGHT = 34
_FORM_SPACING = 13
# 主题切换涉及全局 QSS 重刷，至少保留一小段可见加载时间，让旋转指示器真正转起来。
_THEME_MIN_LOADING_MS = 450

# K 线历史保留天数选项；长期回测才需要更久的盘面，默认 90 天。
_KEEP_DAYS_CHOICES = (30, 90, 180, 365)
_DEFAULT_KEEP_DAYS = 90


def _row_control(control: QWidget) -> QWidget:
    """统一行控件最小高度，保证表单每行的视觉节奏一致。"""
    control.setMinimumHeight(_ROW_MIN_HEIGHT)
    return control


def _elide_path(label: QLabel, path: str) -> None:
    """在标签中显示长路径并支持省略。"""
    label.setText(path)
    label.setToolTip(path)
    policy = label.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
    label.setSizePolicy(policy)


def _size_text(value: Any) -> str:
    """把字节数格式化为易读文本。

    Args:
        value: 字节数；``None``、非数字或非正数（含未运行进程）返回 ``--``。

    Returns:
        形如 ``12.3 MB`` 的文本。
    """
    if not isinstance(value, (int, float)) or value <= 0:
        return "--"
    size = float(value)
    if size < 1024:
        return f"{size:.0f} B"
    for unit in ("KB", "MB", "GB"):
        size /= 1024
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
    return f"{size:.1f} GB"  # pragma: no cover - 循环已覆盖所有分支


def _time_text(value: Any) -> str:
    """把 UTC 毫秒时间戳格式化为本地时间文本。

    Args:
        value: UTC 毫秒时间戳；``None``、非数字或非正数（从未清理）返回初始文案。

    Returns:
        形如 ``12-09 14:21:33`` 的本地时间文本。
    """
    if not isinstance(value, (int, float)) or value <= 0:
        return "尚未执行"
    with contextlib.suppress(ValueError, OSError, OverflowError):
        return datetime.fromtimestamp(value / 1000).strftime("%m-%d %H:%M:%S")
    return "尚未执行"  # pragma: no cover - 仅在时间戳超出可表示范围时命中


class SettingsPage(BasePage):
    """主题、开机自启、目录与服务状态。"""

    # 全局配置页：系统级设置不区分交易账户。
    account_scoped = False

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建页面。"""
        super().__init__(
            "系统设置",
            "全局配置：常规偏好、运行环境目录、内存缓存与后台服务管理。",
            context,
            parent,
        )
        self._syncing = False

        # 页内一级下划线页签：常规偏好 / 运行维护 -------------------------
        self.tabs = UnderlineTabs(["常规偏好", "运行维护"], self)
        self.tab_stack = QStackedWidget(self)
        self.tabs.changed.connect(self._on_tab_changed)
        self.content.addWidget(self.tabs)
        self.content.addWidget(self.tab_stack, 1)
        # UI 偏好回写后台期间盖住页体，避免同步请求卡住主线程或重复提交。
        self._ui_overlay = LoadingOverlay(
            self.tab_stack,
            text="正在保存设置…",
            color=context.theme.tokens.accent,
        )
        context.theme.add_listener(self._apply_theme)

        # Tab 1: 常规偏好 --------------------------------------------------
        general_tab = QWidget(self.tab_stack)
        general_layout = QVBoxLayout(general_tab)
        general_layout.setContentsMargins(0, 8, 0, 0)
        general_layout.setSpacing(14)

        self.settings_panel = Panel("常规偏好", "主题、盘口配色、开机自启与关闭行为", general_tab)
        form = QFormLayout()
        self.theme = ComboBox(self.settings_panel)
        self.theme.addItem("浅色", "light")
        self.theme.addItem("深色", "dark")
        current = self.theme.findData(context.theme.theme.value)
        self.theme.setCurrentIndex(max(current, 0))
        self.theme.currentIndexChanged.connect(self.change_theme)
        self.depth_color = ComboBox(self.settings_panel)
        self.depth_color.addItem("A股习惯（买红卖绿）", "cn")
        self.depth_color.addItem("交易所习惯（卖红买绿）", "intl")
        depth_index = self.depth_color.findData(context.depth_color)
        self.depth_color.setCurrentIndex(max(depth_index, 0))
        self.depth_color.currentIndexChanged.connect(self.change_depth_color)
        self.kline_session = ComboBox(self.settings_panel)
        from astra_trade.common.domain.kline_session import KLINE_SESSION_OPTIONS

        for value, title, _short, _desc in KLINE_SESSION_OPTIONS:
            self.kline_session.addItem(title, value)
        ks_index = self.kline_session.findData(context.kline_session_mode)
        self.kline_session.setCurrentIndex(max(ks_index, 0))
        self.kline_session.currentIndexChanged.connect(self.change_kline_session)
        self.autostart = QCheckBox("Windows 开机自动启动后台", self.settings_panel)
        try:
            self.autostart.setChecked(autostart.is_autostart_enabled())
        except Exception:
            self.autostart.setEnabled(False)
        self.autostart.clicked.connect(self.toggle_autostart)
        self.close_prompt = QCheckBox("关闭窗口时提醒", self.settings_panel)
        self.close_prompt.setChecked(context.close_prompt)
        self.close_prompt.clicked.connect(self.save_close_settings)
        self.tray_notify = QCheckBox("最小化到托盘时弹出系统提示", self.settings_panel)
        self.tray_notify.setChecked(context.tray_notify)
        self.tray_notify.clicked.connect(self.save_close_settings)
        self.close_action = ComboBox(self.settings_panel)
        self.close_action.addItems(["最小化到托盘", "退出"])
        self.close_action.setCurrentText(
            "退出" if context.close_action == "exit" else "最小化到托盘"
        )
        self.close_action.activated.connect(lambda _: self.save_close_settings())
        for control in (
            self.theme,
            self.depth_color,
            self.kline_session,
            self.autostart,
            self.close_prompt,
            self.tray_notify,
            self.close_action,
        ):
            _row_control(control)
        form.addRow("主题", self.theme)
        form.addRow("盘口配色", self.depth_color)
        form.addRow("涨跌幅与 K 线基准", self.kline_session)
        form.addRow("开机自启", self.autostart)
        form.addRow("关闭窗口提醒", self.close_prompt)
        form.addRow("托盘气泡提示", self.tray_notify)
        form.addRow("默认关闭行为", self.close_action)
        style_form(form)
        form.setVerticalSpacing(_FORM_SPACING)
        self.settings_panel.add_layout(form)
        general_layout.addWidget(self.settings_panel)
        general_layout.addStretch(1)

        # Tab 2: 运行维护 --------------------------------------------------
        ops_tab = QWidget(self.tab_stack)
        ops_layout = QVBoxLayout(ops_tab)
        ops_layout.setContentsMargins(0, 8, 0, 0)
        ops_layout.setSpacing(14)

        self.env_panel = Panel("运行环境与目录", "版本、数据库与本地目录", ops_tab)
        env = QFormLayout()
        self.version = QLabel("--", self.env_panel)
        self.database = QLabel("--", self.env_panel)
        self.database.setWordWrap(True)
        self.database.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.data_dir = QLabel("--", self.env_panel)
        self.logs_dir = QLabel("--", self.env_panel)
        for label in (self.data_dir, self.logs_dir):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.open_data_dir = QPushButton("打开目录", self.env_panel)
        self.open_data_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_data_dir.clicked.connect(lambda: self._open_dir(self.data_dir))
        self.open_logs_dir = QPushButton("打开目录", self.env_panel)
        self.open_logs_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_logs_dir.clicked.connect(lambda: self._open_dir(self.logs_dir))
        for label in (self.version, self.database, self.data_dir, self.logs_dir):
            _row_control(label)
        env.addRow("版本", self.version)
        env.addRow("数据库", self.database)
        data_row = QHBoxLayout()
        data_row.setContentsMargins(0, 0, 0, 0)
        data_row.setSpacing(8)
        data_row.addWidget(self.data_dir, 1)
        data_row.addWidget(self.open_data_dir)
        logs_row = QHBoxLayout()
        logs_row.setContentsMargins(0, 0, 0, 0)
        logs_row.setSpacing(8)
        logs_row.addWidget(self.logs_dir, 1)
        logs_row.addWidget(self.open_logs_dir)
        env.addRow("数据目录", data_row)
        env.addRow("日志目录", logs_row)
        style_form(env)
        env.setVerticalSpacing(_FORM_SPACING)
        self.env_panel.add_layout(env)

        # 内存与缓存
        self._last_cleanup = "尚未执行"
        self.memory_panel = Panel(
            "内存与缓存", "本机界面与后台服务常驻内存，支持行情缓存清理", ops_tab
        )
        tiles = QHBoxLayout()
        tiles.setContentsMargins(0, 0, 0, 0)
        tiles.setSpacing(10)
        self.memory_values: dict[str, QLabel] = {}
        for key, caption in (
            ("desktop", PROCESS_NAME.get("desktop", "桌面界面")),
            ("backend", PROCESS_NAME.get("backend", "后台服务")),
            ("worker", PROCESS_NAME.get("worker", "交易执行")),
            ("agent", PROCESS_NAME.get("agent", "AI 研判")),
        ):
            value = self._add_memory_tile(tiles, caption)
            self.memory_values[key] = value
        self.memory_panel.add_layout(tiles)

        self.memory_summary = QLabel("合计 -- · 上次清理：尚未执行", self.memory_panel)
        self.memory_summary.setObjectName("Muted")
        memory_row = QHBoxLayout()
        memory_row.setContentsMargins(0, 0, 0, 0)
        memory_row.setSpacing(10)
        memory_row.addWidget(self.memory_summary, 1)
        self.cleanup_button = QPushButton("清理内存", self.memory_panel)
        self.cleanup_button.setObjectName("Primary")
        self.cleanup_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cleanup_button.clicked.connect(self.cleanup_memory)
        memory_row.addWidget(self.cleanup_button)
        self.memory_panel.add_layout(memory_row)

        history_row = QHBoxLayout()
        history_row.setContentsMargins(0, 0, 0, 0)
        history_row.setSpacing(10)
        history_hint = QLabel("K 线历史保留", self.memory_panel)
        history_hint.setObjectName("FieldLabel")
        self.keep_days = ComboBox(self.memory_panel)
        for days in _KEEP_DAYS_CHOICES:
            self.keep_days.addItem(f"保留 {days} 天", days)
        self.keep_days.setCurrentIndex(max(self.keep_days.findData(_DEFAULT_KEEP_DAYS), 0))
        _row_control(self.keep_days)
        self.prune_button = QPushButton("清理 K 线历史", self.memory_panel)
        self.prune_button.setObjectName("Ghost")
        self.prune_button.setProperty("tone", "danger")
        self.prune_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prune_button.clicked.connect(self.prune_market_history)
        history_row.addWidget(history_hint)
        history_row.addWidget(self.keep_days)
        history_row.addWidget(self.prune_button)
        history_row.addStretch(1)
        self.memory_panel.add_layout(history_row)

        note = QLabel(
            "清理内存只释放已退订的行情快照与过期缓存，不清当前画面数据；"
            "清理 K 线历史会删除数据库中的旧 K 线，删除后无法恢复。",
            self.memory_panel,
        )
        note.setObjectName("FieldHint")
        note.setWordWrap(True)
        self.memory_panel.add_widget(note)

        top_ops = QHBoxLayout()
        top_ops.setContentsMargins(0, 0, 0, 0)
        top_ops.setSpacing(14)
        top_ops.addWidget(self.env_panel, 1)
        top_ops.addWidget(self.memory_panel, 1)
        ops_layout.addLayout(top_ops)

        # 服务状态
        self.service_panel = Panel(
            "服务状态",
            "后台服务及各模块运行时信息",
            ops_tab,
        )
        self.services = DataTable(
            [
                Column("服务", resize=QHeaderView.ResizeMode.Fixed, width=160),
                Column("状态", resize=QHeaderView.ResizeMode.Fixed, width=110),
                Column("PID", resize=QHeaderView.ResizeMode.Fixed, width=90),
                Column("重启次数", resize=QHeaderView.ResizeMode.Fixed, width=96),
                Column("错误"),
                Column("操作", resize=QHeaderView.ResizeMode.Fixed, width=168),
            ],
            self.service_panel,
            sortable=False,
        )
        self.service_panel.add_widget(self.services, 1)
        ops_layout.addWidget(self.service_panel, 1)

        self.tab_stack.addWidget(general_tab)
        self.tab_stack.addWidget(ops_tab)

    def _on_tab_changed(self, name: str) -> None:
        """切换常规偏好与运行维护页签。"""
        self.tab_stack.setCurrentIndex(0 if name == "常规偏好" else 1)

    def _apply_theme(self, tokens: Any) -> None:
        """主题切换后同步遮罩指示器主色；局部 QSS 未覆盖时也能跟随主题。"""
        self._ui_overlay.set_color(tokens.accent)

    def select_tab(self, name: str) -> None:
        """对外暴露的页签切换入口，供顶栏进程状态灯点击联动。"""
        self.tabs.set_current(name, emit=True)

    def _persist_ui_settings(
        self,
        payload: dict[str, Any],
        ok_message: str,
        fail_message: str,
        *,
        min_visible_ms: int = 0,
    ) -> None:
        """异步持久化 UI 设置：请求在途展示遮罩，返回后提示结果。

        Args:
            payload: 待写入 ``ui_settings`` 的键值。
            ok_message: 保存成功的文案。
            fail_message: 后台拒绝写入时的文案（本地已生效）。
            min_visible_ms: 遮罩至少保持可见的毫秒数，确保加载指示器有可见旋转帧。
        """
        self._ui_overlay.show_overlay()
        visible_since = time.monotonic()

        def finish(callback: Any) -> None:
            remaining = min_visible_ms - int((time.monotonic() - visible_since) * 1000)
            if remaining > 0:
                QTimer.singleShot(remaining, callback)
            else:
                callback()

        def done(result: Any) -> None:
            self._ui_overlay.hide_overlay()
            if isinstance(result, dict):
                show_toast(self, ok_message, self.context.theme.tokens, level="success")
            else:
                show_toast(self, fail_message, self.context.theme.tokens, level="error")

        def failed(message: str) -> None:
            self._ui_overlay.hide_overlay()
            show_toast(
                self,
                f"{fail_message}：{message}",
                self.context.theme.tokens,
                level="error",
            )

        self.context.fetch_async(
            lambda client: client.update_ui_settings(payload),
            lambda result: finish(lambda: done(result)),
            lambda message: finish(lambda: failed(message)),
        )

    def change_theme(self, index: int) -> None:
        """切换并应用主题；本地即时生效，持久化异步并展示 loading。

        全量重刷应用样式表较慢，先弹出遮罩并渲染一帧再执行，避免点击后
        界面短暂冻结；主题 QSS 先于监听器应用，切完瞬间标题栏、页面主色
        与遮罩指示器一起切换到新主题，不出现新旧主题混用。
        """
        if self._syncing:
            return
        from astra_trade.desktop.styles.theme_manager import ThemeName

        name = str(self.theme.itemData(index) or "light")
        label = "浅色" if name == "light" else "深色"
        self.theme.setEnabled(False)

        def apply_and_persist() -> None:
            app = QApplication.instance()
            # 一步完成新主题 QSS、自绘控件与标题栏切换，遮罩随样式表更新为新主题。
            self.context.theme.set_theme(ThemeName(name), app=app)
            # 阻塞结束后主线程恢复，再显示可正常旋转的指示器与进行中文案。
            self._ui_overlay.show_overlay("正在切换中…", spinner=True)
            self._ui_overlay.repaint()
            self.theme.setEnabled(True)
            # 主题重刷会阻塞主线程，最短可见时长从重刷结束算起，
            # 保证新主题下指示器仍有一段时间真正转动、文字提示不会一闪而过。
            self._persist_ui_settings(
                {"theme": name},
                f"主题已保存：{label}",
                "主题已应用，但写入 SQLite 失败，请检查后台连接",
                min_visible_ms=_THEME_MIN_LOADING_MS,
            )

        # 阻塞阶段只展示静态文字，避免不转的指示器被误认为卡死。
        self._ui_overlay.show_overlay("正在切换主题…", spinner=False)
        # 强制立即重绘一帧，让遮罩与文字提示先出现在主题刷新之前。
        self._ui_overlay.repaint()
        QApplication.processEvents()
        QTimer.singleShot(0, apply_and_persist)

    def change_depth_color(self, index: int) -> None:
        """切换盘口配色方案并广播给已打开的行情页；持久化异步并展示 loading。"""
        if self._syncing:
            return
        scheme = str(self.depth_color.itemData(index) or "cn")
        self.context.set_depth_color(scheme)
        self._persist_ui_settings(
            {"depth_color": scheme},
            f"盘口配色已切换：{self.depth_color.currentText()}",
            "盘口配色已应用，但写入 SQLite 失败，请检查后台连接",
        )

    def change_kline_session(self, index: int) -> None:
        """切换涨跌幅与 K 线开盘时间基准并广播给行情中心与后台扫盘引擎。"""
        if self._syncing:
            return
        mode = str(self.kline_session.itemData(index) or "utc_8")
        self.context.set_kline_session_mode(mode)
        self._persist_ui_settings(
            {"kline_session_mode": mode},
            f"K 线与涨跌幅基准已切换：{self.kline_session.currentText()}",
            "基准已切换，但写入 SQLite 失败，请检查后台连接",
        )

    def toggle_autostart(self, checked: bool) -> None:
        """按勾选状态启停 Windows 开机自启。"""
        try:
            if checked:
                autostart.enable_autostart()
            else:
                autostart.disable_autostart()
        except Exception as exc:
            self.autostart.setChecked(not checked)
            show_toast(self, f"操作失败: {exc}", self.context.theme.tokens, level="error")
            return
        show_toast(self, "开机自启已更新", self.context.theme.tokens, level="success")

    def _add_memory_tile(self, row: QHBoxLayout, caption: str) -> QLabel:
        """在指标行里追加一个进程内存块，返回数值标签。"""
        tile = QFrame(self)
        tile.setObjectName("MemoryTile")
        layout = QVBoxLayout(tile)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)
        title = QLabel(caption, tile)
        title.setObjectName("MemoryCaption")
        value = QLabel("--", tile)
        value.setObjectName("MemoryValue")
        layout.addWidget(title)
        layout.addWidget(value)
        row.addWidget(tile, 1)
        return value

    def cleanup_memory(self) -> None:
        """清理各进程的内存残留（温和模式，不影响正在查看的行情）。"""
        # 桌面端自己也有 Qt 图片缓存与循环引用，先在本地清一次。
        QPixmapCache.clear()
        gc.collect()
        self.cleanup_button.setEnabled(False)
        self.context.fetch_async(
            lambda client: client.cleanup_memory(),
            self._on_cleanup_done,
            self._on_cleanup_failed,
        )

    def _on_cleanup_done(self, result: Any) -> None:
        """展示内存清理结果，并刷新看板数字。"""
        self.cleanup_button.setEnabled(True)
        data = result if isinstance(result, dict) else {}
        released = int(data.get("released_bytes") or 0)
        # 先后台返回的持久化时间，旧版本没有该字段时退回本地时间。
        cleaned_at = data.get("last_cleanup_ms")
        self._last_cleanup = (
            _time_text(cleaned_at)
            if isinstance(cleaned_at, (int, float))
            else datetime.now().strftime("%m-%d %H:%M:%S")
        )
        if released >= 1024 * 1024:
            message = f"已清理内存，释放约 {_size_text(released)}"
        else:
            message = "已清理内存，未发现明显残留"
        show_toast(self, message, self.context.theme.tokens, level="success")
        self.refresh(force=True)

    def _on_cleanup_failed(self, message: str) -> None:
        """内存清理失败时恢复按钮并提示原因。"""
        self.cleanup_button.setEnabled(True)
        show_toast(self, f"清理失败：{message}", self.context.theme.tokens, level="error")

    def prune_market_history(self) -> None:
        """按保留天数删除已收盘 K 线（不可逆，需二次确认）。"""
        keep_days = int(self.keep_days.currentData() or _DEFAULT_KEEP_DAYS)
        if not confirm(
            self,
            "清理 K 线历史",
            f"将删除 {keep_days} 天以前的所有已收盘 K 线，删除后无法恢复。确认继续？",
            danger=True,
            note="再次查看这些周期时会自动从交易所回补，但需要联网且首次打开稍慢。",
        ):
            return
        self.prune_button.setEnabled(False)
        self.context.fetch_async(
            lambda client: client.prune_market_klines(keep_days),
            self._on_prune_done,
            self._on_prune_failed,
        )

    def _on_prune_done(self, result: Any) -> None:
        """展示 K 线裁剪结果，并刷新库大小。"""
        self.prune_button.setEnabled(True)
        data = result if isinstance(result, dict) else {}
        details = data.get("details") if isinstance(data.get("details"), dict) else {}
        deleted = int(details.get("deleted_rows") or 0)
        show_toast(
            self,
            f"已删除 {deleted} 根旧 K 线",
            self.context.theme.tokens,
            level="success",
        )
        self.refresh(force=True)

    def _on_prune_failed(self, message: str) -> None:
        """K 线裁剪失败时恢复按钮并提示原因。"""
        self.prune_button.setEnabled(True)
        show_toast(self, f"清理失败：{message}", self.context.theme.tokens, level="error")

    def _render_memory(self, memory: Any) -> None:
        """渲染各服务内存指标与合计。

        Args:
            memory: 后台返回的服务名到字节数映射；缺失的服务显示 ``--``。
        """
        data = memory if isinstance(memory, dict) else {}
        values: dict[str, Any] = {"desktop": own_rss()}
        for name in ("backend", "worker", "agent"):
            values[name] = data.get(name)
        total = 0
        for name, value in values.items():
            label = self.memory_values.get(name)
            if label is not None:
                label.setText(_size_text(value))
            if isinstance(value, (int, float)) and value > 0:
                total += int(value)
        self.memory_summary.setText(f"合计 {_size_text(total)} · 上次清理：{self._last_cleanup}")

    def fetch_data(self, client: SupervisorApiClient) -> Any:
        """后台读取系统信息与 UI 设置。"""
        return {"system": client.system_info(), "ui": client.ui_settings()}

    def apply_data(self, data: Any) -> None:
        """更新系统信息与关闭设置。"""
        if not isinstance(data, dict):
            return
        system = data.get("system") if isinstance(data.get("system"), dict) else {}
        ui = data.get("ui") if isinstance(data.get("ui"), dict) else {}
        self._syncing = True
        try:
            if ui:
                parsed = parse_ui_settings(ui)
                self.theme.setCurrentIndex(max(self.theme.findData(parsed["theme"]), 0))
                self.depth_color.setCurrentIndex(
                    max(self.depth_color.findData(parsed["depth_color"]), 0)
                )
                self.kline_session.setCurrentIndex(
                    max(self.kline_session.findData(parsed["kline_session_mode"]), 0)
                )
                self.close_prompt.setChecked(parsed["close_prompt"])
                self.tray_notify.setChecked(parsed["tray_notify"])
                self.close_action.setCurrentText(
                    "退出" if parsed["close_action"] == "exit" else "最小化到托盘"
                )
                # 同步到运行上下文，保证关闭窗口流程与行情页使用持久化的选择。
                self.context.close_action = parsed["close_action"]
                self.context.close_prompt = parsed["close_prompt"]
                self.context.tray_notify = parsed["tray_notify"]
                self.context.set_depth_color(parsed["depth_color"])
                self.context.set_kline_session_mode(parsed["kline_session_mode"])
        finally:
            self._syncing = False
        if system:
            self.version.setText(str(system.get("version", "--")))
            parts = [f"{int(system.get('database_size') or 0) / 1024 / 1024:.2f} MB"]
            wal = int(system.get("database_wal_size") or 0)
            if wal > 0:
                # WAL 不计入主库文件大小，单独标注避免低估磁盘占用。
                parts.append(f"WAL {wal / 1024 / 1024:.2f} MB")
            self.database.setText(f"{system.get('database_path', '--')}（{'，'.join(parts)}）")
            _elide_path(self.data_dir, str(system.get("data_dir") or "--"))
            _elide_path(self.logs_dir, str(system.get("logs_dir") or "--"))
            # 上次清理时间来自 sys_config，重开程序后仍能回显。
            self._last_cleanup = _time_text(system.get("last_cleanup_ms"))
            self._render_memory(system.get("memory"))
            backend = system.get("backend") if isinstance(system.get("backend"), dict) else {}
            services: list[dict[str, Any]] = []
            if backend:
                services.append(
                    {
                        "name": "backend",
                        "state": str(backend.get("state") or ""),
                        "pid": backend.get("pid"),
                        "last_error": backend.get("last_error") or "",
                        "actions": True,
                    }
                )
                runtimes = (
                    backend.get("runtimes") if isinstance(backend.get("runtimes"), list) else []
                )
                for runtime in runtimes:
                    if not isinstance(runtime, dict):
                        continue
                    services.append(
                        {
                            "name": str(runtime.get("name") or ""),
                            "state": str(runtime.get("state") or ""),
                            "pid": "",
                            "last_error": runtime.get("last_error") or "",
                            "actions": False,
                        }
                    )
            self._render_services(services)
        with contextlib.suppress(Exception):
            self.autostart.setChecked(autostart.is_autostart_enabled())

    def _render_services(self, services: list[dict[str, Any]]) -> None:
        """渲染后台服务与模块运行时状态表，状态列使用语义徽章。"""
        self.services.setRowCount(len(services))
        for row, item in enumerate(services):
            state = str(item.get("state") or "--")
            name = str(item.get("name") or "")
            # 服务名用规范展示名，与顶栏状态灯、启动页、退出提示保持一致。
            display = PROCESS_NAME.get(name, name)
            tone = "neutral"
            if state in _OK_STATES:
                tone = "success"
            elif state in _ERROR_STATES:
                tone = "danger"
            state_label = code_label(PROCESS_STATE, state)
            self.services.set_cell_widget(
                row, 1, StatusBadge(state_label, tone, self.services), text=state_label
            )
            self.services.setItem(row, 0, QTableWidgetItem(display))
            self.services.setItem(row, 2, QTableWidgetItem(str(item.get("pid") or "")))
            self.services.setItem(row, 3, QTableWidgetItem("0"))
            self.services.setItem(row, 4, QTableWidgetItem(str(item.get("last_error") or "")))
            if not item.get("actions"):
                self.services.setItem(row, 5, QTableWidgetItem(""))
                continue
            stopped = state in _STOPPED_STATES
            actions = InlineActionsCell(
                [
                    InlineAction("启动", "start|backend", enabled=stopped),
                    InlineAction("停止", "stop|backend", "danger", enabled=not stopped),
                    InlineAction("重启", "restart|backend", "danger"),
                ],
                self.services,
            )
            actions.action_triggered.connect(self._on_service_action)
            self.services.set_cell_widget(row, 5, actions)
        self.services._empty.setVisible(not services)
        self.services._empty.setGeometry(self.services.viewport().rect())

    def _on_service_action(self, key: str) -> None:
        """分发后台服务行内操作：启动 / 停止 / 重启。"""
        action, _, _name = key.partition("|")
        label = _PROCESS_ACTION_LABELS.get(action)
        if label is None:
            return
        display = PROCESS_NAME.get("backend", "后台服务")
        if action in {"stop", "restart"} and not confirm(
            self,
            f"{label}{display}",
            f"将{label}{display}，运行中的策略与止损监控会短暂中断。确认？",
            danger=True,
        ):
            return
        result = self.context.call(f"{action}_backend")
        if result is None:
            error(self, f"{label}失败", self.context.last_error_exc or self.context.last_error)
            return
        message = str(getattr(result, "message", "") or f"{display} 已{label}")
        for raw_name, friendly_name in PROCESS_NAME.items():
            message = message.replace(raw_name, friendly_name)
        show_toast(self, message, self.context.theme.tokens, level="success")
        self.refresh(force=True)

    def _open_dir(self, label: QLabel) -> None:
        """在系统文件管理器中打开目录。"""
        path = label.text()
        if path and path != "--":
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def save_close_settings(self) -> None:
        """保存关闭提醒与默认关闭行为；持久化异步并展示 loading。"""
        if self._syncing:
            return
        action = "exit" if self.close_action.currentText() == "退出" else "background"
        self.context.close_action = action
        self.context.close_prompt = self.close_prompt.isChecked()
        self.context.tray_notify = self.tray_notify.isChecked()
        self._persist_ui_settings(
            {
                "close_action": action,
                "close_prompt": self.close_prompt.isChecked(),
                "tray_notify": self.tray_notify.isChecked(),
            },
            "关闭设置已保存",
            "关闭设置保存失败，请检查后台连接",
        )


__all__ = ["SettingsPage"]
