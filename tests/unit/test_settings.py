"""应用配置测试。"""

from __future__ import annotations

from astra_trade.common.config.settings import Settings, get_settings


def test_settings_defaults() -> None:
    """验证默认配置的应用名、数据库地址、API 监听地址与端口。"""
    settings = get_settings()
    assert settings.app_name == "AstraTrade AI"
    assert settings.database_path.name == "astra_trade.db"
    assert settings.database_url.startswith("sqlite+aiosqlite:///")
    assert settings.api_host == "127.0.0.1"
    assert settings.api_port == 8765


def test_console_logging_follows_environment() -> None:
    """验证开发环境默认把日志输出到控制台，生产环境只写文件。"""
    assert Settings(environment="development").console_logging_enabled is True
    assert Settings(environment="production").console_logging_enabled is False
    # 显式开关优先于环境推导，便于临时排查问题。
    assert Settings(environment="production", log_console=True).console_logging_enabled is True
    assert Settings(environment="development", log_console=False).console_logging_enabled is False
