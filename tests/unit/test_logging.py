"""日志配置测试：开发环境输出到标准输出（IDE 控制台），同时保留轮转文件。"""

from __future__ import annotations

import ast
import json
import logging
import sys
from pathlib import Path

import pytest
import structlog

from astra_trade.common.config.settings import Settings
from astra_trade.common.utils import logging as logging_module
from astra_trade.common.utils.log_descriptions import (
    EVENT_DESCRIPTIONS,
    add_business_log_description,
)


def test_build_handlers_writes_stdout_and_file(tmp_path: Path) -> None:
    """验证 handler 同时输出到标准输出与 logs/astra_trade.log。"""
    handlers = logging_module.build_handlers(Settings(logs_dir=tmp_path))

    streams = [item.stream for item in handlers if isinstance(item, logging.StreamHandler)]
    if sys.stdout is not None:
        assert sys.stdout in streams
    assert any(isinstance(item, logging.FileHandler) for item in handlers)


def test_configure_logging_writes_to_stdout(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 configure_logging 后日志直接出现在标准输出，即 IDE 控制台。"""
    settings = Settings(environment="development", logs_dir=tmp_path)
    monkeypatch.setattr(logging_module, "get_settings", lambda: settings)
    try:
        logging_module.configure_logging("INFO")
        logging.getLogger("astra_trade.demo").info("控制台直出日志")
        output = capsys.readouterr().out
    finally:
        # 清空 root handlers，避免把本用例的 tmp 目录带给其他用例。
        logging.basicConfig(force=True)

    assert "控制台直出日志" in output


def test_describe_access_log_adds_chinese_description() -> None:
    """访问日志保留原文，并附带接口含义、关键参数和结果说明。"""
    formatter = logging_module.AppLogFormatter("%(message)s")
    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %s',
        args=(
            "127.0.0.1:65286",
            "GET",
            "/api/market/derivatives?symbol=BTC-USDT&limit=120&metric=funding_rate",
            "1.1",
            200,
        ),
        exc_info=None,
    )

    output = formatter.format(record)

    assert output.startswith(
        '127.0.0.1:65286 - "GET /api/market/derivatives?symbol=BTC-USDT&limit=120&metric=funding_rate HTTP/1.1" 200 | '
    )
    assert "本机客户端发起查询衍生品情绪与指标" in output
    assert "交易对=BTC-USDT" in output
    assert "指标=资金费率" in output
    assert "请求成功（HTTP 200）" in output


def test_describe_access_log_fallback_and_error_status() -> None:
    """未知接口使用通用描述，非 2xx 状态码给出对应结果，普通日志不受影响。"""
    unknown = logging_module.describe_access_log(
        ("10.0.0.2:9000", "DELETE", "/api/custom/1", "1.1", 404)
    )
    assert unknown is not None
    assert "客户端 10.0.0.2:9000发起删除接口 /api/custom/1" in unknown
    assert "请求被拒绝或参数有误（HTTP 404）" in unknown
    assert logging_module.describe_access_log("raw message") is None

    formatter = logging_module.AppLogFormatter("%(message)s")
    business_record = logging.LogRecord(
        name="astra_trade.demo",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="普通业务日志",
        args=(),
        exc_info=None,
    )
    assert formatter.format(business_record) == "普通业务日志"


def test_business_log_description_processor_preserves_explicit_message() -> None:
    """映射命中时补中文，显式 message 不被覆盖，未映射英文键回退到原事件名。"""
    event_dict = {"event": "backend.start", "host": "127.0.0.1"}
    result = add_business_log_description(None, "info", event_dict)
    assert result["message"] == "后台服务已启动并监听请求"
    assert result["event"] == "backend.start"

    explicit = add_business_log_description(
        None,
        "error",
        {"event": "backend.already_running", "message": "自定义中文说明"},
    )
    assert explicit["message"] == "自定义中文说明"

    fallback = add_business_log_description(None, "info", {"event": "future.unknown_event"})
    assert fallback["message"] == "future.unknown_event"


def test_configure_logging_renders_business_chinese_in_console_and_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """开发环境主消息列直接显示中文；非开发 JSON 同时保留英文 event 和中文 message。"""
    dev_settings = Settings(environment="development", logs_dir=tmp_path / "dev")
    monkeypatch.setattr(logging_module, "get_settings", lambda: dev_settings)
    try:
        logging_module.configure_logging("INFO")
        structlog.get_logger("astra_trade.test.business_dev").info("backend.start", port=8000)
        console_output = capsys.readouterr().out
    finally:
        logging.basicConfig(force=True)
        structlog.reset_defaults()

    assert "后台服务已启动并监听请求" in console_output
    assert "event=backend.start" in console_output
    assert console_output.index("后台服务已启动并监听请求") < console_output.index(
        "event=backend.start"
    )

    prod_settings = Settings(environment="production", logs_dir=tmp_path / "prod")
    monkeypatch.setattr(logging_module, "get_settings", lambda: prod_settings)
    try:
        logging_module.configure_logging("INFO")
        structlog.get_logger("astra_trade.test.business_prod").info("backend.start", port=8000)
        prod_output = capsys.readouterr().out
    finally:
        logging.basicConfig(force=True)
        structlog.reset_defaults()

    json_line = next(line for line in prod_output.splitlines() if line.strip().startswith("{"))
    payload = json.loads(json_line)
    assert payload["event"] == "backend.start"
    assert payload["message"] == "后台服务已启动并监听请求"
    assert "后台服务已启动并监听请求" in json_line


def test_all_business_log_event_keys_have_chinese_descriptions() -> None:
    """守卫全部英文日志事件键均有中文映射，避免后续新增业务日志再次只剩英文。"""
    source_root = Path(__file__).resolve().parents[2] / "src" / "astra_trade"
    log_methods = {"debug", "info", "warning", "error", "exception", "critical"}
    found_keys: set[str] = set()

    for py_file in source_root.rglob("*.py"):
        if "migrations" in py_file.parts:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in log_methods
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                continue
            key = node.args[0].value
            if key.isascii():
                found_keys.add(key)

    missing = sorted(found_keys - EVENT_DESCRIPTIONS.keys())
    stale = sorted(EVENT_DESCRIPTIONS.keys() - found_keys)
    assert not missing, f"以下业务日志事件键缺少中文说明：{missing}"
    assert not stale, f"以下中文日志映射已不再被业务代码使用：{stale}"


def test_build_handlers_supports_process_log_name(tmp_path: Path) -> None:
    """不同进程可指定独立日志文件名，避免 Windows 共享句柄轮转冲突。"""
    handlers = logging_module.build_handlers(Settings(logs_dir=tmp_path), log_name="desktop")
    try:
        file_handlers = [h for h in handlers if isinstance(h, logging.FileHandler)]
        assert len(file_handlers) == 1
        assert Path(file_handlers[0].baseFilename).name == "desktop.log"
    finally:
        for h in handlers:
            if isinstance(h, logging.FileHandler):
                h.close()


def test_safe_rotating_handler_survives_permission_error_and_backs_off(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """轮转遇到 PermissionError（WinError 32）时不抛错、继续写入并退避重试。"""
    log_path = tmp_path / "astra_trade.log"
    handler = logging_module._SafeRotatingFileHandler(
        log_path, maxBytes=16, backupCount=2, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(message)s"))
    attempts = 0
    blocked = True

    import os

    real_rename = os.rename

    def fake_rename(src: str | Path, dst: str | Path) -> None:
        nonlocal attempts
        attempts += 1
        if blocked:
            raise PermissionError(32, "文件正被另一进程占用")
        real_rename(src, dst)

    now = [100.0]
    monkeypatch.setattr("os.rename", fake_rename)
    monkeypatch.setattr(logging_module.time, "monotonic", lambda: now[0])

    try:
        rec1 = logging.LogRecord("t", logging.INFO, __file__, 1, "x" * 24, (), None)
        handler.emit(rec1)
        assert attempts == 1
        assert handler.stream is not None
        assert "x" * 24 in log_path.read_text(encoding="utf-8")

        # 冷却期内不重复触发 rename
        rec2 = logging.LogRecord("t", logging.INFO, __file__, 2, "y" * 24, (), None)
        handler.emit(rec2)
        assert attempts == 1
        assert "y" * 24 in log_path.read_text(encoding="utf-8")

        # 解除占用并超过冷却时间后，轮转恢复成功
        blocked = False
        now[0] += logging_module._ROLLOVER_RETRY_SECONDS + 1.0
        rec3 = logging.LogRecord("t", logging.INFO, __file__, 3, "z" * 24, (), None)
        handler.emit(rec3)
        assert attempts == 2
        assert (tmp_path / "astra_trade.log.1").exists()
        assert "z" * 24 in log_path.read_text(encoding="utf-8")
    finally:
        handler.close()
