"""LLM 模块 HTTP API 请求与响应 DTO（全显式强类型字段）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AIProviderWriteRequest(BaseModel):
    """创建或更新模型供应商请求体。"""

    model_config = ConfigDict(extra="ignore")

    provider_id: str | None = None
    name: str | None = None
    provider_type: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    timeout_seconds: float | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class AIProviderDTO(BaseModel):
    """模型供应商视图（不包含明文 Key）。"""

    model_config = ConfigDict(extra="ignore")

    provider_id: str
    name: str
    provider_type: str
    base_url: str = ""
    timeout_seconds: float = 30.0
    enabled: bool = True
    has_api_key: bool = False
    api_key_hint: str = ""
    extra: dict[str, Any] = Field(default_factory=dict)


class AIProviderTestResponse(BaseModel):
    """供应商下全量模型连通测试汇总响应。"""

    model_config = ConfigDict(extra="ignore")

    provider_id: str
    provider_name: str
    total: int = 0
    passed: int = 0
    ok: bool = False
    message: str = ""
    results: list[dict[str, Any]] = Field(default_factory=list)


class AIModelWriteRequest(BaseModel):
    """创建或更新模型请求体。"""

    model_config = ConfigDict(extra="ignore")

    model_id: str | None = None
    provider_id: str = ""
    model_name: str = ""
    display_name: str = ""
    max_tokens: int | None = None
    temperature: float | None = None
    supports_tools: bool = True
    supports_vision: bool = False
    supports_stream: bool = True
    context_window: int | None = None
    reasoning_efforts: list[str] | None = None
    default_reasoning_effort: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    is_default: bool = False


class AIModelDTO(BaseModel):
    """模型视图。"""

    model_config = ConfigDict(extra="ignore")

    model_id: str
    provider_id: str
    provider_name: str = ""
    provider_enabled: bool | None = None
    model_name: str
    display_name: str = ""
    label: str = ""
    max_tokens: int = 2048
    temperature: float = 0.2
    supports_tools: bool = True
    supports_vision: bool = False
    supports_stream: bool = True
    context_window: int = 65536
    reasoning_efforts: list[str] = Field(default_factory=list)
    default_reasoning_effort: str = ""
    enabled: bool = True
    is_default: bool = False
    extra: dict[str, Any] = Field(default_factory=dict)


class AIModelTestResponse(BaseModel):
    """单模型连通测试响应。"""

    model_config = ConfigDict(extra="ignore")

    model_id: str = ""
    model_name: str = ""
    provider_name: str = ""
    ok: bool = False
    latency_ms: int | None = None
    message: str = ""


class AITaskDTO(BaseModel):
    """固定任务清单及当前绑定模型视图。"""

    model_config = ConfigDict(extra="ignore")

    task: str
    label: str
    model_id: str | None = None
    model_name: str = ""
    model_label: str = ""
    provider_name: str = ""


class AITaskBindRequest(BaseModel):
    """绑定任务到模型请求体；``model_id`` 为空时解除绑定。"""

    model_config = ConfigDict(extra="ignore")

    model_id: str | None = None


class AITaskBindResponse(BaseModel):
    """任务绑定响应。"""

    model_config = ConfigDict(extra="ignore")

    task: str
    model_id: str | None = None


class AgentRuntimeConfigDTO(BaseModel):
    """Agent 运行时配置视图。"""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    interval_seconds: float = 300.0
    symbols: list[str] = Field(default_factory=list)
    max_tool_calls: int = 6
    trade_mode: str = "live"


class AgentRuntimeConfigUpdateRequest(BaseModel):
    """更新 Agent 运行时配置请求体。"""

    model_config = ConfigDict(extra="ignore")

    enabled: bool | None = None
    interval_seconds: float | None = None
    symbols: list[str] | None = None
    max_tool_calls: int | None = None
    trade_mode: str | None = None


class TokenTotalDTO(BaseModel):
    """Token 累计汇总指标。"""

    model_config = ConfigDict(extra="ignore")

    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class TokenModelBucketDTO(BaseModel):
    """按模型聚合的 Token 用量条目。"""

    model_config = ConfigDict(extra="ignore")

    model_id: str = ""
    model: str = ""
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class TokenBucketDTO(BaseModel):
    """按日 / 月聚合的 Token 用量条目（含嵌套模型小计）。"""

    model_config = ConfigDict(extra="ignore")

    date: str = ""
    month: str = ""
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    models: list[TokenModelBucketDTO] = Field(default_factory=list)


class TokenStatsDTO(BaseModel):
    """Token 用量统计响应。"""

    model_config = ConfigDict(extra="ignore")

    total: TokenTotalDTO = Field(default_factory=TokenTotalDTO)
    models: list[TokenModelBucketDTO] = Field(default_factory=list)
    daily: list[TokenBucketDTO] = Field(default_factory=list)
    monthly: list[TokenBucketDTO] = Field(default_factory=list)


class ModelCallLogDTO(BaseModel):
    """单次模型调用审计日志。"""

    model_config = ConfigDict(extra="ignore")

    call_id: str = ""
    execution_id: str = ""
    exchange_id: int = 0
    account_id: int = 0
    account_label: str = ""
    model_id: str = ""
    model: str = ""
    task: str = ""
    status: str = ""
    request: Any = None
    response: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    error: str = ""
    created_at_ms: int = 0


__all__ = [
    "AIModelDTO",
    "AIModelTestResponse",
    "AIModelWriteRequest",
    "AIProviderDTO",
    "AIProviderTestResponse",
    "AIProviderWriteRequest",
    "AITaskBindRequest",
    "AITaskBindResponse",
    "AITaskDTO",
    "AgentRuntimeConfigDTO",
    "AgentRuntimeConfigUpdateRequest",
    "ModelCallLogDTO",
    "TokenStatsDTO",
]
