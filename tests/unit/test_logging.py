"""日志配置测试：开发环境输出到标准输出（IDE 控制台），同时保留轮转文件。"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

from astra_trade.common.config.settings import Settings
from astra_trade.common.utils import logging as logging_module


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
