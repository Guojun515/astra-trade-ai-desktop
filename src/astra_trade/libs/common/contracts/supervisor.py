"""Supervisor 对外状态契约。

Desktop、Launcher 与测试都通过这些模型读取 Supervisor 状态，
避免直接依赖 Supervisor 内部实现。
"""

from __future__ import annotations

from astra_trade.libs.common.contracts.base import ContractModel


class ProcessStatusDTO(ContractModel):
    """单个受管进程的状态快照。

    Attributes:
        name: 进程逻辑名称，例如 ``agent``、``worker``。
        role: 进程角色，用于日志与健康检查。
        pid: 操作系统进程 ID；未运行时为 None。
        state: 健康状态字符串（starting/healthy/degraded/stopped）。
        restarts: 连续重启次数。
        health_port: 健康检查端口。
        started_at_ms: 本次启动时间（UTC Unix 毫秒）。
        last_exit_code: 最近一次退出码。
        last_error: 最近一次错误说明。
    """

    name: str
    role: str
    pid: int | None = None
    state: str
    restarts: int = 0
    health_port: int
    started_at_ms: int | None = None
    last_exit_code: int | None = None
    last_error: str | None = None


class SupervisorStatusDTO(ContractModel):
    """Supervisor 整体状态。

    Attributes:
        supervisor_pid: Supervisor 进程 ID。
        version: 应用版本号。
        processes: 所有受管进程状态。
    """

    supervisor_pid: int
    version: str
    processes: tuple[ProcessStatusDTO, ...]


class ProcessActionResponse(ContractModel):
    """进程操作（启动/停止/重启）的响应。"""

    process: ProcessStatusDTO
    message: str
