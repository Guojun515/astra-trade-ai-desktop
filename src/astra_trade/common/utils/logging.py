"""基于 structlog 的统一日志配置。

日志会同时输出到：
1. 控制台（开发时便于观察）；
2. ``logs/astra_trade.log`` 轮转文件（保留最近 5 个、每个 10MB）。

开发环境不重定向子进程 stdout，Supervisor/Agent/Worker 的日志直接汇入启动
它们的 IDE 控制台（或终端）；打包/生产环境才把子进程输出写进各自日志文件。

开发环境使用无颜色可读格式（避免日志文件写入 ANSI 转义码），
非开发环境使用 JSON，便于后续收集分析。
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

import structlog
import structlog.typing

from astra_trade.common.config.settings import Settings, get_settings


def build_handlers(settings: Settings) -> list[logging.Handler]:
    """组装日志 handlers：标准输出 + 轮转文件。

    Args:
        settings: 应用配置，提供日志目录。

    Returns:
        可直接交给 ``logging.basicConfig`` 的 handler 列表。
    """
    handlers: list[logging.Handler] = []
    # 打包成窗口程序（pythonw 无标准输出）时 sys.stdout 为 None，跳过该 handler。
    if sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))
    handlers.append(
        RotatingFileHandler(
            settings.logs_dir / "astra_trade.log",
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


def configure_logging(level: str | None = None) -> None:
    """配置当前进程的标准库日志与 structlog。

    Args:
        level: 可选日志级别覆盖值；未传时使用 Settings.log_level。
    """
    settings = get_settings()
    settings.logs_dir.mkdir(parents=True, exist_ok=True)

    log_level = _log_level(level or settings.log_level)

    # 标准库日志负责真正写文件；structlog 最终也走这里。
    # 开发环境的 stdout 就是 IDE 运行窗口，日志因此直接可见。
    logging.basicConfig(
        level=log_level,
        format="%(message)s",
        handlers=build_handlers(settings),
        force=True,  # 重复调用时重新配置，便于测试
    )

    # 健康检查每 2 秒一次，httpx 默认 INFO 日志会刷屏，统一降噪。
    for noisy_logger in ("httpx", "httpcore"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)

    # 渲染器类型：开发环境使用无颜色文本，避免日志文件出现 ANSI 转义码；
    # 非开发环境使用 JSON，便于后续收集分析。
    renderer: structlog.typing.Processor
    if settings.environment == "development":
        renderer = structlog.dev.ConsoleRenderer(colors=False)
    else:
        renderer = structlog.processors.JSONRenderer()

    structlog.configure(
        processors=[
            # 合并 contextvars 中的上下文（如 request_id）。
            structlog.contextvars.merge_contextvars,
            # 添加日志级别字段。
            structlog.processors.add_log_level,
            # 使用 UTC ISO 时间戳，与交易时间口径一致。
            structlog.processors.TimeStamper(fmt="iso", utc=True),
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
