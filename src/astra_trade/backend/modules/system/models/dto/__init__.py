"""系统模块 DTO 门面导出。"""

from astra_trade.backend.modules.system.models.dto.system import (
    HealthResponse,
    ShutdownResponse,
)

__all__ = ["HealthResponse", "ShutdownResponse"]
