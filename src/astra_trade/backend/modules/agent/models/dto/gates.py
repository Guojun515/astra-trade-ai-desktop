"""入场闸门独立配置（``gate_config``）API DTO 定义。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class GateParamMetaDTO(BaseModel):
    """单个闸门私有参数的元数据与当前值。"""

    key: str
    label: str
    param_type: Literal["int", "float", "decimal"]
    default: int | float | str
    value: int | float | str
    min_value: float
    max_value: float
    step: float
    unit: str = ""
    help_text: str = ""


class GateSharedGlobalDTO(BaseModel):
    """闸门引用的全局公共参数（在闸门列表中严格只读）。"""

    key: str
    label: str
    value: float | str | None = None
    readonly: bool = True


class GateItemDTO(BaseModel):
    """单条入场闸门的完整展示视图（元数据 + 当前账户配置）。"""

    priority_order: int
    tier: Literal["P0", "P1", "P2", "P3"]
    gate_code: str
    name: str
    description: str
    default_enabled: bool
    enabled: bool
    shared_globals: list[GateSharedGlobalDTO] = Field(default_factory=list)
    params: list[GateParamMetaDTO] = Field(default_factory=list)
    updated_at_ms: int = 0


class GateListResponse(BaseModel):
    """账户级入场闸门配置列表响应（严格按 ``#1..#13`` 重要程度排序）。"""

    exchange_id: int
    account_id: int
    shared_global_keys: list[str]
    items: list[GateItemDTO]


class GateUpdateRequest(BaseModel):
    """单条入场闸门更新请求体（仅允许修改启停、排序与私有参数）。"""

    enabled: bool | None = None
    priority_order: int | None = Field(default=None, ge=1, le=999)
    params: dict[str, Any] | None = None
    reason: str = Field(default="ui", max_length=256)


__all__ = [
    "GateItemDTO",
    "GateListResponse",
    "GateParamMetaDTO",
    "GateSharedGlobalDTO",
    "GateUpdateRequest",
]
