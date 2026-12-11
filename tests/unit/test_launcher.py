"""Launcher 入口测试。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from astra_trade.launcher.main import main

# 非 Windows 平台没有该常量，用 0 表示“不校验脱离标志”。
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)


def test_launcher_version(capsys: pytest.CaptureFixture[str]) -> None:
    """验证 --version 参数输出当前版本号并返回成功退出码。"""
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == "0.1.0"


def _capture_supervisor_spawn(
    monkeypatch: pytest.MonkeyPatch, *, log_console: bool, logs_dir: Path
) -> dict[str, object]:
    """替换 Popen，抓取启动 Supervisor 时传入的参数。"""
    from astra_trade.common.config import Settings
    from astra_trade.launcher import main as launcher_module

    captured: dict[str, object] = {}

    def fake_popen(command: list[str], **kwargs: object) -> object:
        captured["command"] = command
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(launcher_module.subprocess, "Popen", fake_popen)
    launcher_module.start_supervisor(Settings(log_console=log_console, logs_dir=logs_dir))
    return captured


def test_start_supervisor_inherits_console_in_development(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """验证开发环境不重定向输出，Supervisor 日志直接进 IDE 控制台。"""
    captured = _capture_supervisor_spawn(monkeypatch, log_console=True, logs_dir=tmp_path)

    assert "astra_trade.supervisor.main" in captured["command"]
    assert "stdout" not in captured
    assert "stderr" not in captured
    flags = captured.get("creationflags", 0)
    assert isinstance(flags, int)
    if _DETACHED:
        assert not flags & _DETACHED


def test_start_supervisor_redirects_log_in_production(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """验证生产环境仍然脱离控制台并重定向到 supervisor.log。"""
    captured = _capture_supervisor_spawn(monkeypatch, log_console=False, logs_dir=tmp_path)

    assert "stdout" in captured
    assert "stderr" in captured
    stdout = captured["stdout"]
    # 文件句柄已由 start_supervisor 关闭，这里只确认不是控制台继承。
    assert stdout is not None
    assert hasattr(stdout, "close")
    if _DETACHED:
        flags = captured["creationflags"]
        assert isinstance(flags, int)
        assert flags & _DETACHED


def test_tail_log_prefers_process_log(tmp_path: Path) -> None:
    """验证启动失败诊断优先读取 supervisor.log。"""
    from astra_trade.launcher.main import _tail_log

    log_path = tmp_path / "supervisor.log"
    log_path.write_text("supervisor 启动失败\n", encoding="utf-8")

    assert "supervisor 启动失败" in _tail_log(log_path)


def test_tail_log_falls_back_to_shared_log(tmp_path: Path) -> None:
    """验证 supervisor.log 为空（开发环境不重定向）时回退到共用日志。"""
    from astra_trade.launcher.main import _tail_log

    log_path = tmp_path / "supervisor.log"
    log_path.write_text("", encoding="utf-8")
    (tmp_path / "astra_trade.log").write_text("supervisor 启动失败\n", encoding="utf-8")

    assert "supervisor 启动失败" in _tail_log(log_path)
