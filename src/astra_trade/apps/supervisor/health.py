"""进程健康状态定义（Phase 2 使用）。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class HealthState(StrEnum):
    """进程健康状态枚举。"""

    STARTING = "starting"  # 正在启动
    HEALTHY = "healthy"  # 正常运行
    DEGRADED = "degraded"  # 运行中但存在异常
    STOPPED = "stopped"  # 已停止
    DISABLED = "disabled"  # 可选进程未启用


@dataclass(frozen=True, slots=True)
class HealthStatus:
    """一次健康检查的结果。

    Attributes:
        name: 进程名称。
        state: 健康状态。
        detail: 补充说明，例如错误原因。
    """

    name: str
    state: HealthState
    detail: str = ""
