"""Grid order metadata."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class GridOrderRef:
    """Reference for an internal grid order."""

    local_order_id: str
    level_index: int
    purpose: str
    side: str
    price: Decimal
    volume: Decimal


__all__ = ["GridOrderRef"]
