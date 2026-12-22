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
