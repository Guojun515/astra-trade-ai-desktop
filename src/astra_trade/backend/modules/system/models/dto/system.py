"""系统模块 API DTO 定义（全显式强类型字段）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from astra_trade.backend.infra.http import HealthResponse as HealthResponse


class ShutdownResponse(BaseModel):
    """后台优雅退出响应。"""

    model_config = ConfigDict(extra="ignore")

    status: str = "shutting_down"


class SystemInfoDTO(BaseModel):
    """系统与数据库状态信息响应。"""

    model_config = ConfigDict(extra="ignore")

    version: str
    environment: str
    data_dir: str
    logs_dir: str
    database_path: str
    database_exists: bool
    database_size: int
    database_wal_size: int
    pid: int
    memory: dict[str, int | None] = Field(default_factory=dict)
    last_cleanup_ms: int | None = None
    backend: dict[str, Any] = Field(default_factory=dict)
    jobs: list[dict[str, Any]] = Field(default_factory=list)


class SystemCleanupRequest(BaseModel):
    """系统内存/历史 K 线清理请求体。"""

    model_config = ConfigDict(extra="ignore")

    scope: str = "memory"
    deep: bool = False
    keep_days: int | None = None


class SystemCleanupResponse(BaseModel):
    """系统清理执行结果响应。"""

    model_config = ConfigDict(extra="ignore")

    scope: str
    released_bytes: int = 0
    before: dict[str, int | None] = Field(default_factory=dict)
    after: dict[str, int | None] = Field(default_factory=dict)
    last_cleanup_ms: int | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class UiSettingsDTO(BaseModel):
    """桌面端与展示偏好设置。"""

    model_config = ConfigDict(extra="ignore")

    theme: str = "light"
    close_action: str = "background"
    close_prompt: bool = True
    tray_notify: bool = True
    depth_color: str = "cn"
    kline_session_mode: str = "utc_8"
    sidebar_collapsed: bool = False
    market_side_collapsed: bool = False


class UiSettingsUpdateRequest(BaseModel):
    """更新 UI 设置请求体（兼容布尔/字符串取值并交由服务层校验）。"""

    model_config = ConfigDict(extra="ignore")

    theme: str | None = None
    close_action: str | None = None
    close_prompt: bool | str | int | None = None
    tray_notify: bool | str | int | None = None
    depth_color: str | None = None
    kline_session_mode: str | None = None
    sidebar_collapsed: bool | str | int | None = None
    market_side_collapsed: bool | str | int | None = None


class SettingSpecDTO(BaseModel):
    """可修改系统参数元数据声明。"""

    model_config = ConfigDict(extra="ignore")

    key: str
    scope: Literal["global", "account", "symbol"] | str = "global"
    type: str = "str"
    title: str = ""
    description: str = ""
    constraints: dict[str, Any] = Field(default_factory=dict)
    risk_direction: str = ""
    level_tighten: str = "L2"
    level_loosen: str = "L3"
    locked: bool = False
    reader: str = ""
    writer: str = ""
    requires_reload: list[str] = Field(default_factory=list)


class ConfigChangeDTO(BaseModel):
    """系统参数变更留痕记录。"""

    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    config_key: str = ""
    old_value: Any = None
    new_value: Any = None
    risk_level: str = "L2"
    status: str = "applied"
    changed_by: str = ""
    reason: str = ""
    request_id: str = ""
    changed_at_ms: int | None = None
    rolled_back_at_ms: int | None = None
    rolled_back_by: str | None = None


class ConfigChangeRollbackRequest(BaseModel):
    """回滚参数变更请求体。"""

    model_config = ConfigDict(extra="ignore")

    operator: str = "ui"


__all__ = [
    "ConfigChangeDTO",
    "ConfigChangeRollbackRequest",
    "HealthResponse",
    "SettingSpecDTO",
    "ShutdownResponse",
    "SystemCleanupRequest",
    "SystemCleanupResponse",
    "SystemInfoDTO",
    "UiSettingsDTO",
    "UiSettingsUpdateRequest",
]
