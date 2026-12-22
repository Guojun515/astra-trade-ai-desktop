"""后台服务对外状态契约。

Desktop 与测试通过这些模型读取后台服务及其内部运行时的状态，
避免直接依赖启动器内部实现。
"""

from __future__ import annotations

from astra_trade.common.contracts.base import ContractModel


class RuntimeStatusDTO(ContractModel):
    """单个模块运行时的状态快照。

    Attributes:
        name: 运行时名称，例如 ``agent``、``worker``、``intel``。
        state: 运行状态（running/starting/error/stopped/disabled）。
        started_at_ms: 本次启动时间（UTC Unix 毫秒）。
        last_error: 最近一次错误说明。
    """

    name: str
    state: str
    started_at_ms: int | None = None
    last_error: str | None = None


class BackendStatusDTO(ContractModel):
    """后台服务整体状态。

    Attributes:
        pid: 后台服务进程 ID。
        version: 应用版本号。
        state: 后台整体状态（healthy/starting/error/stopped）。
        started_at_ms: 本次启动时间（UTC Unix 毫秒）。
        last_error: 最近一次错误说明。
        runtimes: 各模块运行时状态。
    """

    pid: int
    version: str
    state: str
    started_at_ms: int | None = None
    last_error: str | None = None
    runtimes: tuple[RuntimeStatusDTO, ...] = ()


class BackendActionResponse(ContractModel):
    """后台服务启停/重启操作的响应。"""

    status: BackendStatusDTO
    message: str
