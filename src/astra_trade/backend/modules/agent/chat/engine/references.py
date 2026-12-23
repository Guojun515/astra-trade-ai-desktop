"""``@`` 结构化引用解析器（``@BTC-USDT`` / ``@策略:`` / ``@信号:`` / ``@附件:``）。"""

from __future__ import annotations

import re
from dataclasses import dataclass

_SYMBOL_RE = re.compile(r"@([A-Z]{2,10}-[A-Z]{2,10})")
_TYPED_RE = re.compile(
    r"@(策略|strategy|信号|signal|附件|attachment):([^\s@,;，；]+)", re.IGNORECASE
)

_KIND_MAP = {
    "策略": "strategy",
    "strategy": "strategy",
    "信号": "signal",
    "signal": "signal",
    "附件": "attachment",
    "attachment": "attachment",
}


@dataclass(frozen=True, slots=True)
class ChatReference:
    """解析出的单个结构化引用。"""

    kind: str
    value: str


def parse_references(text: str) -> list[ChatReference]:
    """从用户输入中提取去重后的结构化引用列表。"""
    found: list[ChatReference] = []
    seen: set[tuple[str, str]] = set()
    raw = text or ""

    for match in _TYPED_RE.finditer(raw):
        kind = _KIND_MAP.get(match.group(1).lower(), "other")
        val = match.group(2).strip()
        if val and (kind, val) not in seen:
            seen.add((kind, val))
            found.append(ChatReference(kind=kind, value=val))

    for match in _SYMBOL_RE.finditer(raw.upper()):
        val = match.group(1)
        if ("symbol", val) not in seen:
            seen.add(("symbol", val))
            found.append(ChatReference(kind="symbol", value=val))

    return found


__all__ = ["ChatReference", "parse_references"]
