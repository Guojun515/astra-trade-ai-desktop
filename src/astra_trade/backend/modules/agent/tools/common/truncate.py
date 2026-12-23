"""外部工具返回体安全截断（防止超长 MCP 响应撑爆上下文）。"""

from __future__ import annotations

import json
from typing import Any

DEFAULT_MAX_RESULT_CHARS = 12_000


def truncate_tool_payload(
    payload: dict[str, Any],
    *,
    max_chars: int = DEFAULT_MAX_RESULT_CHARS,
) -> dict[str, Any]:
    """若序列化后超过上限则截断并附带 ``truncated=True`` 标记。"""
    serialized = json.dumps(payload, ensure_ascii=False, default=str)
    if len(serialized) <= max_chars:
        return payload
    return {
        "truncated": True,
        "original_chars": len(serialized),
        "preview": serialized[:max_chars],
        "untrusted": True,
    }


__all__ = ["DEFAULT_MAX_RESULT_CHARS", "truncate_tool_payload"]
