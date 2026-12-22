"""通用工具包：ID、金额、路径、符号、时间与生命周期等无状态辅助函数。

包门面只做重导出，调用方既可 ``from astra_trade.common.utils import own_rss``，
也可直接引用具体子模块路径。
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.common.utils.autostart import disable_autostart as disable_autostart
    from astra_trade.common.utils.autostart import enable_autostart as enable_autostart
    from astra_trade.common.utils.autostart import is_autostart_enabled as is_autostart_enabled
    from astra_trade.common.utils.ids import new_id as new_id
    from astra_trade.common.utils.ids import new_idempotency_key as new_idempotency_key
    from astra_trade.common.utils.ids import new_request_id as new_request_id
    from astra_trade.common.utils.logging import configure_logging as configure_logging
    from astra_trade.common.utils.memory import own_rss as own_rss
    from astra_trade.common.utils.memory import process_rss as process_rss
    from astra_trade.common.utils.money import clean_decimal as clean_decimal
    from astra_trade.common.utils.money import format_decimal as format_decimal
    from astra_trade.common.utils.money import money_text as money_text
    from astra_trade.common.utils.money import to_decimal as to_decimal
    from astra_trade.common.utils.paths import data_dir as data_dir
    from astra_trade.common.utils.paths import ensure_runtime_dirs as ensure_runtime_dirs
    from astra_trade.common.utils.paths import logs_dir as logs_dir
    from astra_trade.common.utils.paths import project_root as project_root
    from astra_trade.common.utils.paths import resource_root as resource_root
    from astra_trade.common.utils.symbols import normalize_symbol as normalize_symbol
    from astra_trade.common.utils.symbols import normalize_symbols as normalize_symbols
    from astra_trade.common.utils.symbols import symbols_from_extra as symbols_from_extra
    from astra_trade.common.utils.time import utc_now as utc_now
    from astra_trade.common.utils.time import utc_now_ms as utc_now_ms
    from astra_trade.common.utils.token import TOKEN_HEADER as TOKEN_HEADER

_EXPORT_MODULES: dict[str, str] = {
    "TOKEN_HEADER": "astra_trade.common.utils.token",
    "clean_decimal": "astra_trade.common.utils.money",
    "configure_logging": "astra_trade.common.utils.logging",
    "data_dir": "astra_trade.common.utils.paths",
    "disable_autostart": "astra_trade.common.utils.autostart",
    "enable_autostart": "astra_trade.common.utils.autostart",
    "ensure_runtime_dirs": "astra_trade.common.utils.paths",
    "format_decimal": "astra_trade.common.utils.money",
    "is_autostart_enabled": "astra_trade.common.utils.autostart",
    "logs_dir": "astra_trade.common.utils.paths",
    "money_text": "astra_trade.common.utils.money",
    "new_id": "astra_trade.common.utils.ids",
    "new_idempotency_key": "astra_trade.common.utils.ids",
    "new_request_id": "astra_trade.common.utils.ids",
    "normalize_symbol": "astra_trade.common.utils.symbols",
    "normalize_symbols": "astra_trade.common.utils.symbols",
    "own_rss": "astra_trade.common.utils.memory",
    "process_rss": "astra_trade.common.utils.memory",
    "project_root": "astra_trade.common.utils.paths",
    "resource_root": "astra_trade.common.utils.paths",
    "symbols_from_extra": "astra_trade.common.utils.symbols",
    "to_decimal": "astra_trade.common.utils.money",
    "utc_now": "astra_trade.common.utils.time",
    "utc_now_ms": "astra_trade.common.utils.time",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免子模块之间的循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "TOKEN_HEADER",
    "clean_decimal",
    "configure_logging",
    "data_dir",
    "disable_autostart",
    "enable_autostart",
    "ensure_runtime_dirs",
    "format_decimal",
    "is_autostart_enabled",
    "logs_dir",
    "money_text",
    "new_id",
    "new_idempotency_key",
    "new_request_id",
    "normalize_symbol",
    "normalize_symbols",
    "own_rss",
    "process_rss",
    "project_root",
    "resource_root",
    "symbols_from_extra",
    "to_decimal",
    "utc_now",
    "utc_now_ms",
]
