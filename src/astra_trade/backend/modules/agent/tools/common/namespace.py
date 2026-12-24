"""外部工具命名空间规则：``{type}__{source}__{tool}``。"""

from __future__ import annotations

import re

_EXTERNAL_NAME_RE = re.compile(
    r"^(?P<kind>[a-z]+)__(?P<source>[a-zA-Z0-9_.-]+)__(?P<tool>[a-zA-Z0-9_.-]+)$"
)


def external_tool_name(kind: str, source: str, tool: str) -> str:
    """拼接外部工具规范名。

    Args:
        kind: 适配器类型（如 ``mcp`` / ``web`` / ``http``）。
        source: 工具源名称。
        tool: 工具原名。

    Returns:
        形如 ``mcp__notion__search`` 的规范名。
    """
    return f"{kind.strip().lower()}__{source.strip()}__{tool.strip()}"


def parse_external_tool_name(name: str) -> tuple[str, str, str]:
    """解析外部工具规范名，不合规范时抛出 ValueError。"""
    match = _EXTERNAL_NAME_RE.match(name)
    if match is None:
        raise ValueError(f"非法外部工具名: {name}")
    return match.group("kind"), match.group("source"), match.group("tool")


def is_external_tool_name(name: str) -> bool:
    """判断名称是否符合外部工具命名空间规则。"""
    return _EXTERNAL_NAME_RE.match(name) is not None


__all__ = [
    "external_tool_name",
    "is_external_tool_name",
    "parse_external_tool_name",
]
