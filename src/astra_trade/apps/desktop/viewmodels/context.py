"""桌面端共享上下文与 API 访问。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from astra_trade.apps.desktop.services.api_client import SupervisorApiClient
from astra_trade.apps.desktop.theme.theme_manager import ThemeManager
from astra_trade.apps.desktop.utils.error_formatter import format_api_error
from astra_trade.apps.desktop.viewmodels.labels import account_type_label
from astra_trade.libs.common.config import get_settings
from astra_trade.libs.common.symbols import DEFAULT_EXCHANGE_SYMBOLS, normalize_symbols


@dataclass
class DesktopContext:
    """UI 运行上下文：配置、令牌、API 客户端与主题。"""

    theme: ThemeManager = field(default_factory=ThemeManager)
    client: SupervisorApiClient | None = None
    token: str = ""
    # 当前选中的账户作用域；业务页面据此按账户取数。
    account_id: int = 0
    exchange_id: int = 0
    account_code: str = ""
    account_name: str = ""
    account_type: str = ""
    exchange_no: str = ""
    exchange_name: str = ""
    # 当前账户所属交易所配置的可选币种。
    symbols: tuple[str, ...] = ()
    # 当前账户所属交易所是否为模拟盘；决定行情页是否改用本地模拟行情。
    account_demo: bool = False
    last_error: str = ""
    last_error_exc: BaseException | None = None
    close_action: str = "background"
    close_prompt: bool = True
    tray_notify: bool = True
    # 盘口配色方案：``cn`` 为 A股习惯（买红卖绿），``intl`` 为交易所习惯（卖红买绿）。
    depth_color: str = "cn"
    # 涨跌幅与 K 线基准：``rolling_24h`` / ``utc_0`` / ``utc_8``。
    kline_session_mode: str = "utc_8"
    _tasks: set[Any] = field(default_factory=set, init=False, repr=False)
    _depth_listeners: list[Callable[[str], None]] = field(
        default_factory=list, init=False, repr=False
    )
    _kline_session_listeners: list[Callable[[str], None]] = field(
        default_factory=list, init=False, repr=False
    )

    def __post_init__(self) -> None:
        """读取令牌并创建 API 客户端。"""
        settings = get_settings()
        self.token = _read_token(settings.token_path)
        if self.token:
            self.client = SupervisorApiClient(settings.supervisor_url, self.token)

    @property
    def connected(self) -> bool:
        """是否已配置令牌。"""
        return self.client is not None

    def call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        """同步调用 API；仅用于足够快、必须立即完成的写操作。

        读请求以及启动、平仓等耗时写请求请使用 :meth:`fetch_async`，
        避免卡住 Qt 主线程。失败时 ``last_error`` 为人话提示，
        ``last_error_exc`` 保留原始异常。
        """
        if self.client is None:
            self.last_error = "未找到 Supervisor 令牌，请先启动后台"
            self.last_error_exc = None
            return None
        try:
            return getattr(self.client, method)(*args, **kwargs)
        except Exception as exc:
            self.last_error_exc = exc
            self.last_error = format_api_error(exc)[0]
            return None

    def apply_account(self, payload: dict[str, Any] | None) -> None:
        """更新当前账户作用域。

        Args:
            payload: 顶部栏下拉项对应的账户字典；为空时清空作用域。

        Note:
            非空账户才会写入字段，避免下拉重建或后端短暂不可用时
            把已有作用域意外重置为“未配置账户”。
        """
        data = payload if isinstance(payload, dict) else {}
        self.account_id = int(data.get("account_id") or 0)
        self.exchange_id = int(data.get("exchange_id") or 0)
        self.account_code = str(data.get("account_code") or "")
        self.account_name = str(data.get("account_name") or "")
        self.account_type = str(data.get("account_type") or "")
        self.exchange_no = str(data.get("exchange_no") or "")
        self.exchange_name = str(data.get("exchange_name") or "")
        if data:
            try:
                self.symbols = normalize_symbols(data.get("symbols", DEFAULT_EXCHANGE_SYMBOLS))
            except ValueError:
                self.symbols = DEFAULT_EXCHANGE_SYMBOLS
        else:
            self.symbols = ()
        self.account_demo = bool(data.get("demo"))

    def exchange_scope(self) -> str:
        """当前账户所属交易所名称。"""
        return self.exchange_name or self.exchange_no

    def add_depth_color_listener(self, listener: Callable[[str], None]) -> None:
        """注册盘口配色变更回调。

        系统设置里切换配色时，已打开的行情页需要立即重绘，
        而设置页与行情页之间没有直接引用，因此由上下文广播。
        """
        if listener not in self._depth_listeners:
            self._depth_listeners.append(listener)

    def set_depth_color(self, value: str) -> None:
        """切换盘口配色方案。

        Args:
            value: ``cn``（A股：买红卖绿）/ ``intl``（交易所：卖红买绿）；
                非法值回落 ``cn``。
        """
        scheme = value if value in {"cn", "intl"} else "cn"
        if scheme == self.depth_color:
            return
        self.depth_color = scheme
        for listener in list(self._depth_listeners):
            listener(scheme)

    def account_scope(self) -> str:
        """当前账户作用域文案，用于页面说明与顶部栏。

        Note:
            新建账户的名称默认等于账户编码（如 ``htx-1-futures``），
            此时只展示交易所与账户类型，避免文案重复冗长。
        """
        if self.account_id <= 0 and not self.account_code:
            return "未配置账户"
        type_text = account_type_label(self.account_type, demo=self.account_demo)
        exchange = self.exchange_scope() or "未绑定交易所"
        name = self.account_name or self.account_code
        if name and name != self.account_code:
            return f"{exchange} · {type_text} · {name}"
        return f"{exchange} · {type_text}"

    def fetch_async(
        self,
        fetcher: Callable[[SupervisorApiClient], Any],
        on_success: Callable[[Any], None],
        on_error: Callable[[str], None],
    ) -> None:
        """在后台线程执行请求。

        Args:
            fetcher: 接收 API 客户端并返回结果的可调用对象。
            on_success: 主线程成功回调。
            on_error: 主线程失败回调。
        """
        if self.client is None:
            on_error("未找到 Supervisor 令牌，请先启动后台")
            return

        from astra_trade.apps.desktop.services.api_task import ApiTask

        client = self.client
        task = ApiTask(lambda: fetcher(client))

        def finish() -> None:
            self._tasks.discard(task)
            task.deleteLater()

        def success(result: Any) -> None:
            try:
                on_success(result)
            finally:
                finish()

        def failure(message: str) -> None:
            try:
                on_error(message)
            finally:
                finish()

        self._tasks.add(task)
        task.succeeded.connect(success)
        task.failed.connect(failure)
        task.start()

    def add_kline_session_listener(self, callback: Callable[[str], None]) -> None:
        """注册 K 线与涨跌幅基准变更监听。"""
        if callback not in self._kline_session_listeners:
            self._kline_session_listeners.append(callback)

    def set_kline_session_mode(self, mode: str) -> None:
        """更新 K 线与涨跌幅基准模式并通知已订阅页面立即刷新。"""
        from astra_trade.libs.market.kline_session import normalize_kline_session_mode

        normalized = normalize_kline_session_mode(mode).value
        if self.kline_session_mode == normalized:
            return
        self.kline_session_mode = normalized
        for callback in list(self._kline_session_listeners):
            callback(normalized)

    def close(self) -> None:
        """停止后台任务，避免 Qt 退出后仍有信号回调。"""
        for task in list(self._tasks):
            task.wait(0.1)
        self._tasks.clear()


def _read_token(path: Path) -> str:
    """读取 Supervisor 内部令牌。"""
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def parse_ui_settings(payload: Any) -> dict[str, Any]:
    """把后台 ``ui_settings`` 载荷解析为规范化的字段。

    Args:
        payload: ``GET /api/ui/settings`` 的原始返回，可能是任意类型。

    Returns:
        包含 ``theme``（``light`` / ``dark``）、``close_action``
        （``background`` / ``exit``）、``close_prompt``（bool）、
        ``depth_color``（``cn`` / ``intl``）、``sidebar_collapsed``（bool）
        与 ``market_side_collapsed``（bool）的字典；非法值一律回落默认，
        便于启动早期与后台未就绪时安全使用。
    """
    data = payload if isinstance(payload, dict) else {}
    theme = str(data.get("theme", "light")).lower()
    if theme not in {"light", "dark"}:
        theme = "light"
    action = str(data.get("close_action", "background")).lower()
    if action not in {"background", "exit"}:
        action = "background"
    depth_color = str(data.get("depth_color", "cn")).lower()
    if depth_color not in {"cn", "intl"}:
        depth_color = "cn"
    prompt_raw = data.get("close_prompt", True)
    if isinstance(prompt_raw, str):
        prompt = prompt_raw.lower() not in {"false", "0", "no"}
    else:
        prompt = bool(prompt_raw)

    tray_notify_raw = data.get("tray_notify", True)
    if isinstance(tray_notify_raw, str):
        tray_notify = tray_notify_raw.lower() not in {"false", "0", "no"}
    else:
        tray_notify = bool(tray_notify_raw)

    collapsed_raw = data.get("sidebar_collapsed", False)
    if isinstance(collapsed_raw, str):
        collapsed = collapsed_raw.lower() not in {"false", "0", "no"}
    else:
        collapsed = bool(collapsed_raw)

    market_raw = data.get("market_side_collapsed", False)
    if isinstance(market_raw, str):
        market_collapsed = market_raw.lower() not in {"false", "0", "no"}
    else:
        market_collapsed = bool(market_raw)
    from astra_trade.libs.market.kline_session import normalize_kline_session_mode

    kline_session_mode = normalize_kline_session_mode(data.get("kline_session_mode", "utc_8")).value
    return {
        "theme": theme,
        "close_action": action,
        "close_prompt": prompt,
        "tray_notify": tray_notify,
        "depth_color": depth_color,
        "kline_session_mode": kline_session_mode,
        "sidebar_collapsed": collapsed,
        "market_side_collapsed": market_collapsed,
    }


__all__ = ["DesktopContext", "parse_ui_settings"]
