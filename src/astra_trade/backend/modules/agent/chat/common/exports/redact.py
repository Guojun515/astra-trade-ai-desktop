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

_SECRET_VALUE_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]{8,}|sk-[A-Za-z0-9_\-]{12,}|"
    r"(?:api[_-]?key|secret|passphrase|password|token)\s*[:=]\s*['\"]?[^\s'\"]{6,})"
)


def is_sensitive_key(key: str) -> bool:
    """判断字段名是否属于敏感凭证字段。"""
    lowered = (key or "").strip().lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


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


__all__ = ["is_sensitive_key", "redact_text", "redact_value"]
