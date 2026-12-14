"""网格订单元数据。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class GridOrderRef:
    """内部网格订单引用。"""

    local_order_id: str
    level_index: int
    purpose: str
    side: str
    price: Decimal
    volume: Decimal


__all__ = ["GridOrderRef"]
