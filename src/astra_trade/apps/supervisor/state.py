"""受管进程的运行时状态。

``ManagedProcess`` 同时保存业务状态与 asyncio 句柄：
- 业务状态用于 API/UI 展示；
- 句柄用于监控、停止与重启。
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path

from astra_trade.apps.supervisor.health import HealthState
from astra_trade.apps.supervisor.processes import ProcessSpec
from astra_trade.libs.common.contracts import ProcessStatusDTO


@dataclass(slots=True)
class ManagedProcess:
    """一个由 Supervisor 管理的子进程。"""

    spec: ProcessSpec
    role: str
    health_port: int
    log_path: Path

    # ---------- 对 API/UI 暴露的状态 ----------
    state: str = HealthState.STOPPED.value
    pid: int | None = None
    restarts: int = 0
    started_at_ms: int | None = None
    last_exit_code: int | None = None
    last_error: str | None = None

    # ---------- 内部运行时句柄 ----------
    process: asyncio.subprocess.Process | None = None
    monitor_task: asyncio.Task[None] | None = None
    health_task: asyncio.Task[None] | None = None
    stop_requested: bool = False
    health_failures: int = 0

    @property
    def name(self) -> str:
        """进程逻辑名称。"""
        return self.spec.name

    @property
    def is_running(self) -> bool:
        """进程句柄存在且尚未退出。"""
        return self.process is not None and self.process.returncode is None

    def to_dto(self) -> ProcessStatusDTO:
        """转换为跨进程传输的状态模型。"""
        return ProcessStatusDTO(
            name=self.name,
            role=self.role,
            pid=self.pid,
            state=self.state,
            restarts=self.restarts,
            health_port=self.health_port,
            started_at_ms=self.started_at_ms,
            last_exit_code=self.last_exit_code,
            last_error=self.last_error,
        )


def build_process_command(
    spec: ProcessSpec,
    python_executable: str,
    health_port: int,
) -> list[str]:
    """构建子进程启动命令。

    开发环境使用 ``python -m <module>``；PyInstaller 打包后使用同一
    可执行文件并按 ``--role`` 分发，避免依赖外部 Python 解释器。

    Args:
        spec: 子进程规格。
        python_executable: Python 解释器路径（打包后即应用可执行文件）。
        health_port: 健康检查端口。

    Returns:
        可直接交给 ``asyncio.create_subprocess_exec`` 的命令列表。
    """
    if getattr(sys, "frozen", False):
        return [
            python_executable,
            "--role",
            spec.name,
            *spec.args,
            "--port",
            str(health_port),
        ]
    return [
        python_executable,
        "-m",
        spec.module,
        *spec.args,
        "--port",
        str(health_port),
    ]
