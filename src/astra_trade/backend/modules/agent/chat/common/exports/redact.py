"""导出内容脱敏：移除 API Key、密钥、Bearer Token 等敏感凭证。"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_SENSITIVE_KEY_PARTS = (
    "api_key",
    "apikey",
    "secret",
    "passphrase",
    "password",
    "token",
    "authorization",
    "private_key",
    "credential",
    "ciphertext",
)

_AMOUNT_KEYS = frozenset(
    {
        "price",
        "avg_fill_price",
        "exit_price",
        "planned_price",
        "market_price_at_expiry",
        "fee",
        "total_fee",
        "realized_pnl",
        "total_realized_pnl",
        "realized_pnl_net",
        "net_pnl",
        "equity",
        "available",
        "notional",
        "budget",
        "amount",
        "margin",
        "max_position_amount",
        "max_total_position_amount",
    }
)

_SECRET_VALUE_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]{8,}|sk-[A-Za-z0-9_\-]{12,}|"
    r"(?:api[_-]?key|secret|passphrase|password|token)\s*[:=]\s*['\"]?[^\s'\"]{6,})"
)


def is_sensitive_key(key: str) -> bool:
    """判断字段名是否属于敏感凭证字段。"""
    lowered = (key or "").strip().lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def is_amount_key(key: str) -> bool:
    """判断字段名是否属于金额/价格/盈亏字段（供全局金额脱敏开关控制）。"""
    lowered = (key or "").strip().lower()
    return lowered in _AMOUNT_KEYS


def redact_text(value: str) -> str:
    """脱敏文本中的常见凭证片段。"""
    if not value:
        return value
    return _SECRET_VALUE_RE.sub("[REDACTED]", value)


def redact_value(value: Any) -> Any:
    """递归脱敏字典、列表与字符串中的敏感字段与值。"""
    if isinstance(value, Mapping):
        return {
            str(k): ("[REDACTED]" if is_sensitive_key(str(k)) else redact_value(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def redact_for_chat(value: Any, *, mask_amounts: bool = False) -> Any:
    """先强制剥离密钥凭证，再按全局开关决定是否遮蔽金额字段。"""
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for k, v in value.items():
            key = str(k)
            if is_sensitive_key(key):
                result[key] = "[REDACTED]"
            elif mask_amounts and is_amount_key(key) and v not in (None, ""):
                result[key] = "***"
            else:
                result[key] = redact_for_chat(v, mask_amounts=mask_amounts)
        return result
    if isinstance(value, list):
        return [redact_for_chat(item, mask_amounts=mask_amounts) for item in value]
    if isinstance(value, tuple):
        return [redact_for_chat(item, mask_amounts=mask_amounts) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


__all__ = ["is_amount_key", "is_sensitive_key", "redact_for_chat", "redact_text", "redact_value"]
