"""隐私脱敏与本地模型锁定过滤器。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from astra_trade.backend.modules.agent.chat.common.exports import redact_text

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
_AMOUNT_RE = re.compile(
    r"((?:余额|权益|保证金|名义|仓位|金额|equity|balance|margin|notional|pnl)\s*[:=：]\s*)"
    r"(-?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def is_local_model_url(base_url: str) -> bool:
    """判断模型供应商地址是否指向本机（如 Ollama / vLLM 本地服务）。"""
    host = (urlparse((base_url or "").strip()).hostname or "").lower()
    return host in _LOCAL_HOSTS or host.endswith(".local")


def ensure_privacy_model_allowed(base_url: str, *, local_only: bool) -> None:
    """开启「仅允许本地模型」时拦截任何云端模型请求。"""
    if local_only and not is_local_model_url(base_url):
        raise PermissionError("已开启隐私模式（仅允许本地模型），拒绝发送数据至云端供应商")


def mask_amounts_text(text: str, *, scale_factor: float = 0.0) -> str:
    """对文本中的资金数值执行打码（``scale_factor=0``）或按比例缩放。"""
    if not text:
        return text

    def _replace(match: re.Match[str]) -> str:
        prefix = match.group(1)
        if scale_factor <= 0:
            return f"{prefix}[已脱敏]"
        try:
            scaled = float(match.group(2)) * scale_factor
        except ValueError:
            return f"{prefix}[已脱敏]"
        return f"{prefix}{scaled:.2f}(缩放)"

    return _AMOUNT_RE.sub(_replace, text)


def sanitize_outbound_messages(
    messages: list[dict[str, Any]],
    *,
    is_local: bool,
    mask_amounts: bool = False,
    scale_factor: float = 0.0,
) -> list[dict[str, Any]]:
    """发送给 LLM 前执行凭证脱敏与（可选）云端金额脱敏。"""
    sanitized: list[dict[str, Any]] = []
    for msg in messages:
        copy = dict(msg)
        content = copy.get("content")
        if isinstance(content, str):
            text = redact_text(content)
            if mask_amounts and not is_local:
                text = mask_amounts_text(text, scale_factor=scale_factor)
            copy["content"] = text
        sanitized.append(copy)
    return sanitized


__all__ = [
    "ensure_privacy_model_allowed",
    "is_local_model_url",
    "mask_amounts_text",
    "sanitize_outbound_messages",
]
