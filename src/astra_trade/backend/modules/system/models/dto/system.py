"""系统模块 API DTO 定义。"""

from __future__ import annotations

from pydantic import BaseModel

from astra_trade.backend.infra.http import HealthResponse as HealthResponse


class ShutdownResponse(BaseModel):
    """后台优雅退出响应。"""

    status: str = "shutting_down"


__all__ = ["HealthResponse", "ShutdownResponse"]
