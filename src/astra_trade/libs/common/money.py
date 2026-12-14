"""基于 Decimal 的金额、价格和数量工具。

交易系统禁止使用二进制浮点表示资金，所有金额计算必须走 Decimal，
以避免 ``0.1 + 0.2 != 0.3`` 这类精度问题。
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

ZERO = Decimal("0")
ONE = Decimal("1")


def to_decimal(value: Any) -> Decimal:
    """把数字类值安全转换为 Decimal。

    对 float 先转字符串再转 Decimal，避免二进制浮点噪声；
    int 与 str 可直接转换。

    Args:
        value: 待转换的值，支持 Decimal、float、int 与 str。

    Returns:
        转换后的 Decimal。

    Raises:
        TypeError: 传入不支持的类型。
    """
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        # 关键：不能直接用 Decimal(float)，否则会带入二进制误差。
        return Decimal(str(value))
    if isinstance(value, (int, str)):
        return Decimal(value)
    raise TypeError(f"不支持的 Decimal 值类型: {type(value)!r}")


def quantize(value: Any, places: int, rounding: str = ROUND_HALF_UP) -> Decimal:
    """按指定小数位数量化（默认四舍五入）。

    Args:
        value: 原始值。
        places: 保留小数位数。
        rounding: 舍入模式，默认 ROUND_HALF_UP。

    Returns:
        按指定精度量化后的 Decimal。
    """
    # ONE.scaleb(-places) 得到 10^-places，例如 places=2 -> Decimal("0.01")。
    return to_decimal(value).quantize(ONE.scaleb(-places), rounding=rounding)


def clean_decimal(value: Any, *, places: int = 12) -> Decimal:
    """清理浮点存储造成的 Decimal 尾差。

    SQLite 没有原生 DECIMAL，ORM 回读时可能得到
    ``0.10000000000000000555`` 这类带二进制尾差的值；直接用于价格步长
    对齐会把尾差放大后发给交易所（例如 HTX 1069 Invalid price）。

    Args:
        value: 原始数值。
        places: 清理时保留的最大小数位，默认 12，高于交易所价格精度。

    Returns:
        去掉浮点尾差且不使用科学计数法的 Decimal。
    """
    number = quantize(value, places)
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return Decimal(text)


def format_decimal(value: Any, places: int | None = None) -> str:
    """把 Decimal 格式化为普通字符串（禁止科学计数法）。

    Args:
        value: 待格式化的值。
        places: 可选的小数位数；提供时先量化再格式化。

    Returns:
        普通十进制字符串，例如 ``0.0001`` 而不是 ``1E-4``。
    """
    decimal_value = to_decimal(value)
    if places is not None:
        decimal_value = quantize(decimal_value, places)
    # "f" 格式保证输出 0.0001 而不是 1E-4。
    return format(decimal_value, "f")


def money_text(value: Any, places: int = 8) -> str:
    """金额/数量的展示文本。

    规则：最多保留 8 位小数，去除多余尾零，但**至少保留两位**；
    例如 ``1000`` → ``1,000.00``、``17.5`` → ``17.50``、
    ``0.123456789`` → ``0.12345679``。

    Args:
        value: 待格式化的金额或数量。
        places: 最大小数位数，默认 8。

    Returns:
        带千分位的金额文本。
    """
    decimal_value = to_decimal(value)
    if decimal_value == decimal_value.to_integral_value():
        return f"{decimal_value:,.2f}"
    rounded = quantize(abs(decimal_value), places)
    if rounded == 0:
        return "0.00"
    text = format(rounded, "f").rstrip("0").rstrip(".")
    integer, _, fraction = text.partition(".")
    grouped = f"{int(integer):,}"
    sign = "-" if decimal_value < 0 else ""
    fraction = fraction.ljust(2, "0")
    return f"{sign}{grouped}.{fraction}"
