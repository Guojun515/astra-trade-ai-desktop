"""Launcher 入口测试。"""

from __future__ import annotations

import importlib
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from astra_trade import __version__
from astra_trade.launcher.main import main

# 非 Windows 平台没有该常量，用 0 表示“不校验脱离标志”。
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)


def test_launcher_version(capsys: pytest.CaptureFixture[str]) -> None:
    """验证 --version 参数输出当前版本号并返回成功退出码。"""
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == __version__


def _capture_supervisor_spawn(
    monkeypatch: pytest.MonkeyPatch, *, log_console: bool, logs_dir: Path
) -> dict[str, object]:
    """替换 Popen，抓取启动 Supervisor 时传入的参数。"""
    from astra_trade.common.config.settings import Settings

    launcher_module = importlib.import_module("astra_trade.launcher.main")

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

    assert "astra_trade.backend.main" in captured["command"]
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


class _FakeResponse:
    """最小化 HTTP 响应桩，只提供状态码。"""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


def test_stop_supervisor_posts_shutdown_and_waits_exit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """验证 --restart 路径先调 /api/shutdown，并等到健康检查不再通过。"""
    from astra_trade.common.config.settings import Settings

    launcher_module = importlib.import_module("astra_trade.launcher.main")

    posted: list[str] = []

    def fake_post(url: str, **kwargs: object) -> _FakeResponse:
        posted.append(url)
        return _FakeResponse(200)

    # 第一次轮询仍在运行，第二次已退出。
    states = iter([True, False])
    monkeypatch.setattr(launcher_module.httpx, "post", fake_post)
    monkeypatch.setattr(launcher_module, "supervisor_is_running", lambda _s: next(states))

    settings = Settings(data_dir=tmp_path)
    assert launcher_module.stop_supervisor(settings, 5.0) is True
    assert posted == [f"{settings.supervisor_url}/api/shutdown"]


def test_stop_supervisor_fails_fast_on_bad_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """验证 401 立即失败：端口上是令牌不同的另一个 Supervisor，不该干等。"""
    from astra_trade.common.config.settings import Settings

    launcher_module = importlib.import_module("astra_trade.launcher.main")

    monkeypatch.setattr(
        launcher_module.httpx,
        "post",
        lambda url, **kwargs: _FakeResponse(401),
    )

    def _no_polling(_s: object) -> bool:
        pytest.fail("令牌被拒时不应进入轮询等待")

    monkeypatch.setattr(launcher_module, "supervisor_is_running", _no_polling)

    assert launcher_module.stop_supervisor(Settings(data_dir=tmp_path), 5.0) is False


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


class _FakeProcess:
    """可控退出的 Supervisor 子进程桩：按预设序列返回 poll 结果。"""

    def __init__(self, poll_results: list[int | None]) -> None:
        self._poll_results = list(poll_results)
        self.polls = 0
        self.returncode = 0

    def poll(self) -> int | None:
        self.polls += 1
        if self._poll_results:
            return self._poll_results.pop(0)
        return self.returncode


def _prepare_main(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    log_console: bool,
    running: bool,
    process: _FakeProcess,
) -> None:
    """把 main() 的外部依赖全部换成可断言的桩。"""
    from astra_trade.common.config.settings import Settings

    launcher_module = importlib.import_module("astra_trade.launcher.main")

    monkeypatch.setattr(launcher_module, "configure_logging", lambda: None)
    monkeypatch.setattr(launcher_module, "set_windows_app_user_model_id", lambda: None)
    monkeypatch.setattr(launcher_module, "ensure_runtime_dirs", lambda: None)
    monkeypatch.setattr(launcher_module, "time", SimpleNamespace(sleep=lambda _s: None))
    monkeypatch.setattr(
        launcher_module,
        "get_settings",
        lambda: Settings(log_console=log_console, data_dir=tmp_path),
    )
    monkeypatch.setattr(launcher_module, "supervisor_is_running", lambda _s: running)
    monkeypatch.setattr(launcher_module, "start_supervisor", lambda _s: process)
    monkeypatch.setattr(launcher_module, "wait_for_supervisor", lambda *a, **k: True)


def test_main_waits_for_supervisor_in_development(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """开发环境拉起后端后 launcher 常驻等待，子进程退出才返回，保证控制台日志不断流。"""
    process = _FakeProcess([None, None, 0])
    _prepare_main(monkeypatch, tmp_path, log_console=True, running=False, process=process)

    assert main(["--restart", "--no-ui"]) == 0
    assert "常驻" in capsys.readouterr().out
    # poll 被轮询了 3 次（2 次存活 + 1 次退出），说明确实阻塞等待过。
    assert process.polls == 3


def test_main_returns_immediately_in_production(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """打包/生产（关闭控制台日志）行为不变：拉起后立即返回，不轮询子进程。"""
    process = _FakeProcess([])
    _prepare_main(monkeypatch, tmp_path, log_console=False, running=False, process=process)

    assert main(["--no-ui"]) == 0
    assert process.polls == 0


def test_main_does_not_wait_when_reusing_running_supervisor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """复用已运行的旧实例时不常驻：后端日志属于上一次的控制台，本进程无子进程可等。"""
    process = _FakeProcess([])
    _prepare_main(monkeypatch, tmp_path, log_console=True, running=True, process=process)

    assert main(["--no-ui"]) == 0
    assert process.polls == 0
