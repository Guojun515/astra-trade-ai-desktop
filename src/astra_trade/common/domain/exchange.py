"""交易所相关纯领域常量。"""

from __future__ import annotations

ACCOUNT_TYPES: tuple[str, ...] = ("spot", "futures", "margin", "option")
IMPLEMENTED_ACCOUNT_TYPES: frozenset[str] = frozenset({"futures"})

__all__ = ["ACCOUNT_TYPES", "IMPLEMENTED_ACCOUNT_TYPES"]
