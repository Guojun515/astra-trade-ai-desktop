"""ProcessManager 子进程输出目标测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from astra_trade.apps.supervisor import manager as manager_module
from astra_trade.apps.supervisor.manager import ProcessManager
from astra_trade.libs.common.config import Settings


class _FakeProcess:
    """最小可用的子进程替身，只实现管理器会用到的方法。"""

    pid = 4242
    returncode: int | None = None

    async def wait(self) -> int:
        """模拟进程退出。"""
        await asyncio.sleep(0)
        self.returncode = 0
        return 0

    def terminate(self) -> None:
        """模拟发送终止信号。"""

    def kill(self) -> None:
        """模拟强制结束。"""


async def _capture_start(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> dict[str, object]:
    """启动 agent 进程并抓取 create_subprocess_exec 收到的参数。"""
    captured: dict[str, object] = {}

    async def fake_exec(*command: str, **kwargs: object) -> _FakeProcess:
        captured["command"] = command
        captured.update(kwargs)
        return _FakeProcess()

    monkeypatch.setattr(manager_module.asyncio, "create_subprocess_exec", fake_exec)
    manager = ProcessManager(settings, "token")
    await manager.start("agent")
    await manager.stop("agent")
    return captured


async def test_manager_inherits_console_in_development(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """验证开发环境不重定向子进程输出，日志直接进 IDE 控制台。"""
    captured = await _capture_start(monkeypatch, Settings(log_console=True, logs_dir=tmp_path))

    command = captured["command"]
    assert isinstance(command, tuple)
    assert "-m" in command
    assert "astra_trade.apps.agent.main" in command
    assert "stdout" not in captured
    assert "stderr" not in captured


async def test_manager_redirects_output_in_production(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """验证生产环境仍把子进程输出写到独立日志文件。"""
    captured = await _capture_start(monkeypatch, Settings(log_console=False, logs_dir=tmp_path))

    assert captured["stdout"] is not None
    assert captured["stderr"] is asyncio.subprocess.STDOUT


def test_tail_log_falls_back_to_shared_log(tmp_path: Path) -> None:
    """验证进程日志为空时回退到共用日志（开发环境不重定向输出）。"""
    manager = ProcessManager(Settings(logs_dir=tmp_path), "token")
    (tmp_path / "astra_trade.log").write_text("agent 日志\n", encoding="utf-8")

    assert "agent 日志" in manager.tail_log("agent")
