"""从环境变量加载的类型化应用配置。

所有环境变量统一使用 ``ASTRA_`` 前缀，例如：
- ``ASTRA_LOG_LEVEL=DEBUG``
- ``ASTRA_API_PORT=8765``

配置优先级：环境变量 > ``.env`` 文件 > 代码默认值。
"""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from astra_trade.common.utils.paths import data_dir as default_data_dir
from astra_trade.common.utils.paths import logs_dir as default_logs_dir


class Settings(BaseSettings):
    """应用运行配置。

    配置字段按用途分为以下几组：

    - 基础信息：应用名称、运行环境、调试开关；
    - 日志配置：日志级别与输出目录；
    - 数据库配置：单一主库 SQLite 文件位置与 SQL 回显；
    - 本地 API 配置：后台服务 / UI 通信使用的监听地址与端口；
    - 启动器配置：舆情模块开关与 Launcher 等待后台服务启动的超时上限。
    """

    model_config = SettingsConfigDict(
        env_file=".env",  # 自动读取项目根目录下的 .env
        env_file_encoding="utf-8",
        env_prefix="ASTRA_",  # 环境变量统一前缀
        extra="ignore",  # 忽略未声明的环境变量，避免部署时报错
    )

    # ---------- 基础信息 ----------
    app_name: str = "AstraTrade AI"
    environment: str = "development"  # development / test / production
    debug: bool = False

    # ---------- 日志配置 ----------
    log_level: str = "INFO"
    # 是否把后台服务日志直接输出到启动它的控制台。
    # None 表示按环境推导：开发环境开启，生产/打包环境只写文件。
    log_console: bool | None = None

    # ---------- 数据与数据库配置 ----------
    data_dir: Path = Field(default_factory=default_data_dir)  # 数据根目录
    logs_dir: Path = Field(default_factory=default_logs_dir)  # 日志根目录
    database_filename: str = "astra_trade.db"  # 主库 SQLite 文件名
    intel_database_filename: str = "astra_intel.db"  # 旧舆情库文件名（仅一次性数据迁移脚本使用）
    sql_echo: bool = False  # 是否打印 SQLAlchemy 生成的 SQL
    # 本地凭证加密密钥；为空时使用 data/.secret.key 自动生成的本地密钥。
    secret_key: str = ""

    # ---------- 本地 API 配置（单后台服务使用）----------
    api_host: str = "127.0.0.1"  # 仅监听本机，禁止外部访问
    api_port: int = 8765
    # 是否启用 Swagger/ReDoc/OpenAPI 文档；None 表示仅开发态自动开启。
    enable_docs: bool | None = None
    # 允许的 CORS 源列表（逗号分隔）；为空表示不启用跨域中间件（推荐走同源反代）。
    cors_origins: str = ""
    # 是否输出结构化 HTTP 访问日志。
    enable_access_log: bool = True

    # ---------- 启动器与模块开关配置 ----------
    intel_enabled: bool = (
        True  # 是否启用舆情模块（默认开启，可通过 ASTRA_INTEL_ENABLED=false 关闭）
    )
    intel_llm_tagging_enabled: bool = True  # 是否启用高重要度新闻 LLM 批量精标（可通过 ASTRA_INTEL_LLM_TAGGING_ENABLED=false 关闭）
    backend_start_timeout_seconds: float = 20.0  # Launcher 等待后台服务启动上限

    # ---------- HTX 交易所配置（非敏感连接参数）----------
    # API Key/Secret 只以密文保存在 SQLite exchange_info，不读取环境变量。
    # 下单开关是账户级的（exchange_account.trading_enabled），不在环境变量中配置。
    # V5 私有接口与旧版行情接口共用同一个域名；如需切换线路可用环境变量覆盖。
    htx_rest_host: str = "https://api.btcgateway.pro"
    htx_ws_public_url: str = "wss://api.btcgateway.pro/linear-swap-ws"
    htx_ws_private_url: str = "wss://api.btcgateway.pro/ws/v5/notification"
    htx_margin_mode: str = "cross"  # cross / isolated
    htx_position_mode: str = "single_side"  # single_side / dual_side
    htx_demo: bool = False
    htx_request_timeout_seconds: float = 10.0
    # HTX 私有接口限频：每 3 秒 144 次/UID，交易与读取各 72 次/3 秒。
    htx_rate_limit_enabled: bool = True
    htx_read_rate_limit: int = 72
    htx_trade_rate_limit: int = 72
    htx_public_rate_limit: int = 240
    htx_rate_limit_period_seconds: float = 3.0
    htx_max_retries: int = 2
    htx_retry_backoff_seconds: float = 0.5

    # ---------- 行情流配置 ----------
    # 后台服务内置 HTX 公共行情 WebSocket 总线：推送 ticker/K线/盘口/逐笔成交。
    market_stream_enabled: bool = True
    market_stream_flush_ms: int = 100  # 聚合窗口毫秒数

    # ---------- AI Agent 配置（Phase 8）----------
    # 模型 Provider、API Key、Agent 开关全部保存在 SQLite。
    # 环境变量只保留进程/端口等引导配置。

    @property
    def console_logging_enabled(self) -> bool:
        """是否把子进程日志直接输出到启动它们的控制台。"""
        if self.log_console is not None:
            return self.log_console
        return self.environment == "development" and not bool(getattr(sys, "frozen", False))

    @property
    def docs_enabled(self) -> bool:
        """是否开启 FastAPI `/docs`、`/redoc` 与 `/openapi.json`。"""
        if self.enable_docs is not None:
            return self.enable_docs
        return self.environment == "development"

    @property
    def cors_origin_list(self) -> list[str]:
        """解析允许的 CORS 源列表。"""
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def database_path(self) -> Path:
        """SQLite 数据库完整路径。"""
        return self.data_dir / self.database_filename

    @property
    def database_url(self) -> str:
        """SQLAlchemy 异步使用的数据库连接串。"""
        # SQLite 使用 POSIX 风格路径，兼容 Windows 盘符。
        return f"sqlite+aiosqlite:///{self.database_path.as_posix()}"

    @property
    def intel_database_path(self) -> Path:
        """旧独立舆情库 SQLite 路径（仅一次性数据迁移脚本使用）。"""
        return self.data_dir / self.intel_database_filename

    @property
    def backend_url(self) -> str:
        """后台服务本地 HTTP API 根地址。"""
        return f"http://{self.api_host}:{self.api_port}"

    @property
    def token_path(self) -> Path:
        """后台服务内部访问令牌文件路径。"""
        return self.data_dir / "backend.token"

    @property
    def pid_path(self) -> Path:
        """后台服务单实例 PID 文件路径。"""
        return self.data_dir / "backend.pid"

    @property
    def backend_log_path(self) -> Path:
        """后台服务进程自身日志文件路径。"""
        return self.logs_dir / "backend.log"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """返回进程内单例配置，避免重复解析环境变量与 .env。"""
    return Settings()
