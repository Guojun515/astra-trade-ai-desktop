"""基于 structlog 的统一日志配置。

日志会同时输出到：
1. 控制台（开发时便于观察）；
2. 按进程隔离的轮转文件（默认 ``logs/astra_trade.log``，桌面端 ``logs/desktop.log``，
   启动器 ``logs/launcher.log``，每个保留最近 5 个、单文件最大 10MB），
   避免 Windows 下多进程同时占用同一日志文件导致轮转报 ``WinError 32``。

开发环境不重定向子进程 stdout，后台服务与各模块运行时的日志直接汇入启动
它们的 IDE 控制台（或终端）；打包/生产环境才把子进程输出写进各自日志文件。

开发环境使用无颜色可读格式（避免日志文件写入 ANSI 转义码），
非开发环境使用 JSON，便于后续收集分析。
"""

from __future__ import annotations

import logging
import sys
import time
from logging.handlers import RotatingFileHandler
from urllib.parse import parse_qs, urlsplit

import structlog
import structlog.typing

from astra_trade.common.config.settings import Settings, get_settings
from astra_trade.common.utils.log_descriptions import add_business_log_description

_METHOD_NAMES = {
    "GET": "查询",
    "POST": "提交",
    "PUT": "更新",
    "PATCH": "部分更新",
    "DELETE": "删除",
}

# 精确到 (HTTP 方法, 路径) 的业务描述；未列出的接口回退到通用方法描述。
_ENDPOINT_DESCRIPTIONS = {
    ("GET", "/api/status"): "查询后台运行状态",
    ("GET", "/api/health"): "检查后台健康状态",
    ("GET", "/api/exchange/status"): "查询交易所连接状态",
    ("GET", "/api/accounts/selectable"): "查询可切换的交易账户",
    ("GET", "/api/risk/config"): "查询账户风控配置",
    ("PUT", "/api/risk/config"): "更新账户风控配置",
    ("GET", "/api/intel/news"): "查询市场新闻列表",
    ("GET", "/api/intel/snapshot"): "查询币种舆情快照",
    ("GET", "/api/intel/history"): "查询历史舆情数据",
    ("GET", "/api/market/derivatives"): "查询衍生品情绪与指标",
    ("GET", "/api/market/tickers"): "查询市场行情列表",
    ("GET", "/api/dashboard"): "查询仪表盘概览数据",
    ("GET", "/api/positions"): "查询持仓列表",
    ("POST", "/api/positions/close"): "提交平仓请求",
    ("GET", "/api/orders"): "查询订单列表",
    ("GET", "/api/strategies"): "查询策略列表",
    ("GET", "/api/agent/status"): "查询智能体运行状态",
    ("GET", "/api/agent/signals"): "查询交易信号",
    ("POST", "/api/agent/run"): "触发智能体运行",
    ("POST", "/api/risk/kill-switch"): "操作风控一键停止开关",
}

_PARAM_NAMES = {
    "account_id": "账户 ID",
    "symbol": "交易对",
    "symbols": "币种",
    "metric": "指标",
    "limit": "条数上限",
    "since_hours": "统计时长(小时)",
    "min_importance": "最低重要度",
}

_METRIC_NAMES = {
    "funding_rate": "资金费率",
}


def _access_result_description(status_code: int) -> str:
    """把 HTTP 状态码转换为自然语言结果。"""
    if 200 <= status_code < 300:
        result = "请求成功"
    elif 300 <= status_code < 400:
        result = "请求已重定向"
    elif 400 <= status_code < 500:
        result = "请求被拒绝或参数有误"
    elif status_code >= 500:
        result = "服务端处理失败"
    else:
        result = "收到响应"
    return f"{result}（HTTP {status_code}）"


def describe_access_log(args: object) -> str | None:
    """为 Uvicorn 访问日志参数生成中文说明；非标准参数返回 None。"""
    if not isinstance(args, tuple) or len(args) != 5:
        return None
    client_addr, method_raw, full_path_raw, _http_version, status_raw = args
    try:
        status_code = int(str(status_raw))
    except ValueError:
        return None

    method = str(method_raw).upper()
    full_path = str(full_path_raw)
    path = urlsplit(full_path).path
    action = _ENDPOINT_DESCRIPTIONS.get((method, path))
    if action is None:
        method_name = _METHOD_NAMES.get(method, method)
        action = f"{method_name}接口 {path}"

    details: list[str] = []
    query = parse_qs(urlsplit(full_path).query)
    for key, label in _PARAM_NAMES.items():
        values = query.get(key)
        if values:
            value = values[0]
            if key == "metric":
                value = _METRIC_NAMES.get(value, value)
            details.append(f"{label}={value}")

    source = "本机客户端" if str(client_addr).startswith("127.0.0.1:") else f"客户端 {client_addr}"
    param_text = f"，参数：{'、'.join(details)}" if details else ""
    return f"{source}发起{action}{param_text}，{_access_result_description(status_code)}"


class AppLogFormatter(logging.Formatter):
    """保留原始日志正文，并为 HTTP 访问日志追加自然语言说明。"""

    def format(self, record: logging.LogRecord) -> str:
        """格式化日志记录，访问日志额外追加中文业务说明。"""
        message = super().format(record)
        if record.name != "uvicorn.access":
            return message
        description = describe_access_log(record.args)
        return f"{message} | {description}" if description else message


_ROLLOVER_RETRY_SECONDS = 30.0


class _SafeRotatingFileHandler(RotatingFileHandler):
    """Windows 友好的轮转文件 handler：遇到文件占用时延后重试并保持日志可写。"""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._retry_after: float = 0.0

    def shouldRollover(self, record: logging.LogRecord) -> int:
        if self._retry_after and time.monotonic() < self._retry_after:
            return 0
        return super().shouldRollover(record)

    def doRollover(self) -> None:
        try:
            super().doRollover()
            self._retry_after = 0.0
        except PermissionError:
            self._retry_after = time.monotonic() + _ROLLOVER_RETRY_SECONDS
            if self.stream is None and not self.delay:
                self.stream = self._open()


def build_handlers(settings: Settings, *, log_name: str = "astra_trade") -> list[logging.Handler]:
    """组装日志 handlers：标准输出 + 按进程隔离的轮转文件。

    Args:
        settings: 应用配置，提供日志目录。
        log_name: 日志文件主名（不含扩展名），默认 ``astra_trade``（后台服务）。

    Returns:
        可直接交给 ``logging.basicConfig`` 的 handler 列表。
    """
    handlers: list[logging.Handler] = []
    # 打包成窗口程序（pythonw 无标准输出）时 sys.stdout 为 None，跳过该 handler。
    if sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))
    safe_name = log_name.strip() or "astra_trade"
    handlers.append(
        _SafeRotatingFileHandler(
            settings.logs_dir / f"{safe_name}.log",
            maxBytes=10 * 1024 * 1024,  # 单文件最大 10MB
            backupCount=5,  # 最多保留 5 个历史文件
            encoding="utf-8",
        )
    )
    return handlers


def _log_level(level: str) -> int:
    """把字符串日志级别转换为 logging 模块的整数级别。"""
    # 未知级别回退到 INFO，避免配置错误导致日志系统不可用。
    return getattr(logging, level.upper(), logging.INFO)


def configure_logging(level: str | None = None, *, log_name: str = "astra_trade") -> None:
    """配置当前进程的标准库日志与 structlog。

    Args:
        level: 可选日志级别覆盖值；未传时使用 Settings.log_level。
        log_name: 日志文件主名（不含扩展名），不同常驻进程应传入不同名称以避免
            Windows 下多进程同时轮转同一文件引发 ``WinError 32``。
    """
    settings = get_settings()
    settings.logs_dir.mkdir(parents=True, exist_ok=True)

    log_level = _log_level(level or settings.log_level)

    # 标准库日志负责真正写文件；structlog 最终也走这里。
    # 开发环境的 stdout 就是 IDE 运行窗口，日志因此直接可见。
    handlers = build_handlers(settings, log_name=log_name)
    formatter = AppLogFormatter("%(message)s")
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(
        level=log_level,
        handlers=handlers,
        force=True,  # 重复调用时重新配置，便于测试
    )

    # 健康检查每 2 秒一次，httpx 默认 INFO 日志会刷屏，统一降噪。
    for noisy_logger in ("httpx", "httpcore"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)

    # 渲染器类型：开发环境使用无颜色文本，避免日志文件出现 ANSI 转义码；
    # 非开发环境使用 JSON，便于后续收集分析。
    renderer: structlog.typing.Processor
    if settings.environment == "development":
        # 主消息列优先展示中文 message，英文 event 作为可检索字段附后。
        renderer = structlog.dev.ConsoleRenderer(colors=False, event_key="message")
    else:
        renderer = structlog.processors.JSONRenderer(ensure_ascii=False)

    structlog.configure(
        processors=[
            # 合并 contextvars 中的上下文（如 request_id）。
            structlog.contextvars.merge_contextvars,
            # 添加日志级别字段。
            structlog.processors.add_log_level,
            # 使用 UTC ISO 时间戳，与交易时间口径一致。
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            # 为英文业务事件键补充中文自然语言说明。
            add_business_log_description,
            # 附加堆栈信息（如需要）。
            structlog.processors.StackInfoRenderer(),
            # 把异常信息格式化为字符串。
            structlog.processors.format_exc_info,
            # 最终输出渲染器。
            renderer,
        ],
        # 低于设定级别的日志直接过滤。
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
