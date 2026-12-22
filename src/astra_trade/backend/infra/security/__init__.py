"""安全工具包：密钥脱敏等。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.infra.security.redact import redact_mapping as redact_mapping
    from astra_trade.backend.infra.security.redact import redact_secret as redact_secret
    from astra_trade.backend.infra.security.secrets import SecretBox as SecretBox
    from astra_trade.backend.infra.security.secrets import SecretError as SecretError
    from astra_trade.backend.infra.security.secrets import (
        generate_fernet_key as generate_fernet_key,
    )
    from astra_trade.backend.infra.security.secrets import mask_secret as mask_secret

_EXPORT_MODULES: dict[str, str] = {
    "SecretBox": "astra_trade.backend.infra.security.secrets",
    "SecretError": "astra_trade.backend.infra.security.secrets",
    "generate_fernet_key": "astra_trade.backend.infra.security.secrets",
    "mask_secret": "astra_trade.backend.infra.security.secrets",
    "redact_mapping": "astra_trade.backend.infra.security.redact",
    "redact_secret": "astra_trade.backend.infra.security.redact",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "SecretBox",
    "SecretError",
    "generate_fernet_key",
    "mask_secret",
    "redact_mapping",
    "redact_secret",
]
