"""进程状态与启动命令测试。"""

from __future__ import annotations

from pathlib import Path

from astra_trade.apps.supervisor.health import HealthState
from astra_trade.apps.supervisor.processes import ProcessSpec
from astra_trade.apps.supervisor.state import ManagedProcess, build_process_command


def test_build_process_command() -> None:
    """验证子进程启动命令包含模块名、端口参数且顺序正确。"""
    spec = ProcessSpec(name="agent", module="astra_trade.apps.agent.main")

    command = build_process_command(spec, "python.exe", 8766)

    assert command == [
        "python.exe",
        "-m",
        "astra_trade.apps.agent.main",
        "--port",
        "8766",
    ]


def test_managed_process_to_dto(tmp_path: Path) -> None:
    """验证受管进程转换为 DTO 时携带名称、角色、状态与健康检查端口。"""
    process = ManagedProcess(
        spec=ProcessSpec(name="worker", module="astra_trade.apps.worker.main"),
        role="worker",
        health_port=8767,
        log_path=tmp_path / "worker.log",
    )

    dto = process.to_dto()

    assert dto.name == "worker"
    assert dto.role == "worker"
    assert dto.state == HealthState.STOPPED.value
    assert dto.health_port == 8767
    assert dto.pid is None
