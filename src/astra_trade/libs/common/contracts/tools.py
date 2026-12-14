"""跨进程工具发现与调用契约。"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from astra_trade.libs.common.contracts.base import ContractModel


class ToolSpecDTO(ContractModel):
    """单个可发现工具的元数据描述。"""

    name: str
    description: str
    parameters: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    write: bool = False
    requires_strategy: bool = False


class ToolCatalogResponse(ContractModel):
    """服务端 ``GET /api/tools`` 返回的工具目录。"""

    service: str
    tools: tuple[ToolSpecDTO, ...] = ()


__all__ = ["ToolCatalogResponse", "ToolSpecDTO"]
