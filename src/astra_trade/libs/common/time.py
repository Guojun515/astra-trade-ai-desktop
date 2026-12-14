"""UTC 时间工具。

约定：所有持久化时间统一使用 UTC Unix 毫秒（int），
避免时区歧义和数据库时间类型差异。
"""

from __future__ import annotations

from datetime import UTC, datetime


def utc_now() -> datetime:
    """返回当前 UTC 时间（带时区）。"""
    return datetime.now(UTC)


def to_utc_ms(value: datetime) -> int:
    """把 datetime 转换为 UTC Unix 毫秒。

    无时区的 datetime 会被视为 UTC，避免隐式使用本地时区。

    Args:
        value: 待转换的时间。

    Returns:
        UTC Unix 毫秒时间戳。
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return int(value.timestamp() * 1000)


def from_utc_ms(value: int) -> datetime:
    """把 UTC Unix 毫秒转换为带时区的 datetime。

    Args:
        value: UTC Unix 毫秒时间戳。

    Returns:
        带 UTC 时区的 datetime 对象。
    """
    return datetime.fromtimestamp(value / 1000, tz=UTC)


def utc_now_ms() -> int:
    """返回当前 UTC Unix 毫秒时间戳。"""
    return to_utc_ms(utc_now())
