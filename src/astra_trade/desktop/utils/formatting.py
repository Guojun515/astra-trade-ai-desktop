"""UI 数值格式化。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation

from astra_trade.common.utils.money import money_text

# 项目金额统一最多保留 8 位小数；小数全零时保留两位。
MONEY_PLACES = 8


def decimal_text(value: object, places: int | None = None) -> str:
    """安全格式化 Decimal。

    Args:
        value: 待格式化的值。
        places: 显式小数位数（百分比等固定精度场景）；缺省按金额规则格式化。
    """
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return "--"
    if not number.is_finite():
        return "--"
    if places is None:
        return money_text(number)
    return f"{number:,.{places}f}"


def signed_text(value: object, places: int | None = None) -> str:
    """带 +/- 符号的数值；缺省按金额规则格式化。"""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return "--"
    if not number.is_finite():
        return "--"
    sign = "+" if number > 0 else ""
    text = money_text(number) if places is None else f"{number:,.{places}f}"
    return f"{sign}{text}"


def is_positive(value: object) -> bool | None:
    """判断正负；无法判断返回 None。"""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if number > 0:
        return True
    if number < 0:
        return False
    return None


def price_text(value: object) -> str:
    """按价格量级自动选择小数位。"""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return "--"
    if not number.is_finite():
        return "--"
    magnitude = abs(number)
    if magnitude >= 100:
        places = 2
    elif magnitude >= 1:
        places = 4
    elif magnitude >= Decimal("0.01"):
        places = 6
    elif magnitude >= Decimal("0.0001"):
        places = 8
    else:
        places = 10
    return f"{number:,.{places}f}"


def percent_text(value: object, places: int = 2, *, signed: bool = False) -> str:
    """把交易所返回的小数比率格式化为百分比文本。

    Args:
        value: 小数比率，例如 ``0.2843`` 对应 28.43%。
        places: 百分数保留的小数位。
        signed: 是否对正值加 ``+`` 号。
    """
    try:
        number = Decimal(str(value)) * 100
    except (InvalidOperation, TypeError, ValueError):
        return "--"
    if not number.is_finite():
        return "--"
    sign = "+" if signed and number > 0 else ""
    return f"{sign}{number:,.{places}f}%"


def compact_number(value: object) -> str:
    """成交量/金额的紧凑中文单位。"""
    try:
        number = float(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return "--"
    if number >= 100_000_000:
        return f"{number / 100_000_000:.2f}亿"
    if number >= 10_000:
        return f"{number / 10_000:.2f}万"
    return f"{number:,.2f}"


def time_text(value_ms: object) -> str:
    """UTC 毫秒转本地时间字符串。"""
    try:
        timestamp = int(str(value_ms))
    except (TypeError, ValueError):
        return "--"
    return datetime.fromtimestamp(timestamp / 1000).strftime("%m-%d %H:%M:%S")


__all__ = [
    "MONEY_PLACES",
    "compact_number",
    "decimal_text",
    "is_positive",
    "percent_text",
    "price_text",
    "signed_text",
    "time_text",
]
