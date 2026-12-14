"""标识符生成工具。

不同用途的 ID 使用不同前缀，便于日志检索与问题定位。
"""

from __future__ import annotations

from uuid import uuid4


def new_id(prefix: str = "id") -> str:
    """生成带前缀的 UUID 字符串，例如 ``req_3f2a...``。

    Args:
        prefix: ID 前缀，默认 ``id``。

    Returns:
        形如 ``<prefix>_<32 位十六进制>`` 的字符串。
    """
    return f"{prefix}_{uuid4().hex}"


def new_request_id() -> str:
    """生成跨进程请求 ID，用于串联一次调用的全链路日志。"""
    return new_id("req")


def new_idempotency_key() -> str:
    """生成幂等键，防止重复下单/重复执行。"""
    return new_id("idem")
