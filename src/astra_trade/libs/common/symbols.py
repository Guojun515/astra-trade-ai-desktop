"""交易所可选币种（永续合约代码）的规范化工具。"""

from __future__ import annotations

import re
from typing import Any

DEFAULT_EXCHANGE_SYMBOLS: tuple[str, ...] = (
    "BTC-USDT",
    "ETH-USDT",
    "SOL-USDT",
    "TRX-USDT",
    "DOGE-USDT",
    "XRP-USDT",
    "XMR-USDT",
    "LINK-USDT",
    "BNB-USDT",
)
_SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{2,20}-[A-Z0-9]{2,20}$")


def normalize_symbol(value: Any) -> str:
    """规范化单个合约代码；格式非法时抛出 ``ValueError``。"""
    symbol = str(value or "").strip().upper()
    if not _SYMBOL_PATTERN.fullmatch(symbol):
        raise ValueError(f"币种格式不正确: {value!r}，应使用 BTC-USDT 格式")
    return symbol


def normalize_symbols(values: Any) -> tuple[str, ...]:
    """规范化币种列表，保持顺序并去重；空列表也是合法配置。"""
    if not isinstance(values, (list, tuple)):
        raise ValueError("币种必须是列表")
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        symbol = normalize_symbol(value)
        if symbol not in seen:
            seen.add(symbol)
            result.append(symbol)
    return tuple(result)


def symbols_from_extra(extra: Any) -> tuple[str, ...]:
    """读取交易所扩展配置中的币种；缺失或非法时回退默认列表。"""
    values = extra.get("symbols") if isinstance(extra, dict) else None
    if values is None:
        return DEFAULT_EXCHANGE_SYMBOLS
    try:
        return normalize_symbols(values)
    except ValueError:
        return DEFAULT_EXCHANGE_SYMBOLS


__all__ = [
    "DEFAULT_EXCHANGE_SYMBOLS",
    "normalize_symbol",
    "normalize_symbols",
    "symbols_from_extra",
]
