"""定时报告任务、执行历史与结构化提案 API DTO。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ReportTemplateType = Literal[
    "daily_review", "factor_health", "param_audit", "risk_anomaly", "custom"
]
ProposalTarget = Literal["setup_config", "gate_config", "risk_config", "trading_profile"]


class ReportTaskCreateRequest(BaseModel):
    """创建定时报告任务请求体。"""

    name: str = Field(..., min_length=1, max_length=128)
    template_type: ReportTemplateType = "daily_review"
    cron_expr: str = Field(default="0 9 * * *", min_length=9, max_length=64)
    timezone: str = Field(default="Asia/Shanghai", max_length=64)
    model_id: str = Field(default="", max_length=64)
    scope: dict[str, Any] = Field(default_factory=dict)
    prompt_override: str = Field(default="", max_length=8000)
    channels: list[str] = Field(default_factory=lambda: ["web"])
    enabled: bool = True


class ReportTaskUpdateRequest(BaseModel):
    """更新定时报告任务请求体。"""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    template_type: ReportTemplateType | None = None
    cron_expr: str | None = Field(default=None, min_length=9, max_length=64)
    timezone: str | None = Field(default=None, max_length=64)
    model_id: str | None = Field(default=None, max_length=64)
    scope: dict[str, Any] | None = None
    prompt_override: str | None = Field(default=None, max_length=8000)
    channels: list[str] | None = None
    enabled: bool | None = None


class ReportTaskDTO(BaseModel):
    """定时报告任务视图。"""

    task_id: str
    name: str
    template_type: str
    cron_expr: str
    timezone: str
    model_id: str = ""
    scope: dict[str, Any] = Field(default_factory=dict)
    prompt_override: str = ""
    channels: list[str] = Field(default_factory=list)
    enabled: bool
    last_run_at_ms: int | None = None
    next_run_at_ms: int | None = None
    created_at_ms: int = 0
    updated_at_ms: int = 0


class ProposalDiffItemDTO(BaseModel):
    """单条提案字段变更项。"""

    field: str
    old: Any = None
    new: Any = None


class ProposalDTO(BaseModel):
    """结构化参数/闸门调整提案（未确认前不写入线上）。"""

    proposal_id: str
    target: ProposalTarget
    gate_code: str | None = None
    scope: dict[str, Any] = Field(default_factory=dict)
    diff: list[ProposalDiffItemDTO] = Field(default_factory=list)
    reason: str = ""
    evidence: dict[str, Any] = Field(default_factory=dict)
    status: Literal["pending", "applied", "rejected", "rolled_back"] = "pending"
    change_log_id: int | None = None


class ReportRunDTO(BaseModel):
    """报告执行记录视图。"""

    run_id: str
    task_id: str
    trigger_source: str
    status: str
    fact_snapshot: dict[str, Any] = Field(default_factory=dict)
    summary_md: str = ""
    report_path: str = ""
    proposals: list[dict[str, Any]] = Field(default_factory=list)
    proposal_status: str = "none"
    model: str = ""
    tokens_used: int = 0
    latency_ms: int = 0
    error: str = ""
    created_at_ms: int = 0
    finished_at_ms: int | None = None


class ProposalDecisionRequest(BaseModel):
    """人工审批提案请求体。"""

    action: Literal["apply", "reject"]
    target_account_id: int | None = None
    exchange_id: int | None = None
    reason: str = Field(default="report_confirm", max_length=256)


class ReportVariableDTO(BaseModel):
    """报告提示词可插入参数元数据。"""

    key: str
    placeholder: str
    label: str
    group: str
    description: str = ""
    value_type: str = "string"


__all__ = [
    "ProposalDTO",
    "ProposalDecisionRequest",
    "ProposalDiffItemDTO",
    "ProposalTarget",
    "ReportRunDTO",
    "ReportTaskCreateRequest",
    "ReportTaskDTO",
    "ReportTaskUpdateRequest",
    "ReportTemplateType",
    "ReportVariableDTO",
]
