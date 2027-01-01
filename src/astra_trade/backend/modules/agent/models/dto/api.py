"""Agent 模块 HTTP API 统一请求与响应 DTO（全显式强类型字段）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# ---------- Prompts ----------


class AgentPromptSectionDTO(BaseModel):
    """提示词片段视图。"""

    model_config = ConfigDict(extra="ignore")

    key: str = ""
    title: str = ""
    description: str = ""
    target: str = ""
    kind: str = ""
    order: int = 0
    when: str = ""
    locked: bool = False
    editable_mode: str = "replace"
    required_vars: list[str] = Field(default_factory=list)
    version: int | str = 1
    customized: bool = False
    mode: str = "replace"
    content: str = ""
    default_content: str = ""


class AgentPromptSaveResponse(BaseModel):
    """保存提示词覆盖响应。"""

    model_config = ConfigDict(extra="ignore")

    key: str = ""
    content: str = ""
    mode: str = "replace"
    version: int | str = 1
    updated_at_ms: int = 0
    rendered_content: str = ""


class AgentPromptResetResponse(BaseModel):
    """恢复内置默认提示词响应。"""

    model_config = ConfigDict(extra="ignore")

    key: str = ""
    reset: bool = False


class AgentPromptPreviewResponse(BaseModel):
    """提示词组合预览响应。"""

    model_config = ConfigDict(extra="ignore")

    content: str = ""
    prompt_hash: str = ""
    versions: list[Any] = Field(default_factory=list)


class AgentPromptWriteRequest(BaseModel):
    """保存提示词覆盖请求体。"""

    model_config = ConfigDict(extra="ignore")

    content: str = ""
    mode: str = "replace"


class AgentPromptPreviewRequest(BaseModel):
    """预览组合后提示词请求体。"""

    model_config = ConfigDict(extra="ignore")

    target: str = "agent.decision"
    reason: str = "scheduled"
    trade_mode: str = "AUTO"
    present_sections: list[str] = Field(default_factory=list)


# ---------- Auto Agent / Signals ----------


class AgentStatusDTO(BaseModel):
    """Agent 运行状态摘要。"""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    uses_langgraph: bool = False
    symbols: list[str] = Field(default_factory=list)
    trade_mode: str = "AUTO"
    interval_seconds: float = 300.0
    next_run_ms: int | None = None
    provider_id: str | None = None
    provider_name: str = ""
    provider_type: str = ""
    base_url: str = ""
    model: str = ""
    task_models: dict[str, Any] = Field(default_factory=dict)
    agent_enabled: bool = False
    configuration_error: str | None = None
    last_run_ms: int | None = None
    last_status: str | None = None
    last_error: str = ""


class AgentDecisionDTO(BaseModel):
    """AI 决策审计条目。"""

    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    decision_id: str = ""
    execution_id: str = ""
    exchange_id: int = 0
    account_id: int = 0
    account_label: str = ""
    model_id: str = ""
    model: str = ""
    strategy_id: str | None = None
    symbol: str = ""
    action: str = ""
    direction: str = ""
    confidence: float | str | None = None
    reason: str = ""
    decision: dict[str, Any] | None = None
    created_at_ms: int = 0
    execution_status: str | None = None
    execution_error: str | None = None


class AgentExecutionDTO(BaseModel):
    """Agent 运行记录。"""

    model_config = ConfigDict(extra="ignore")

    execution_id: str = ""
    status: str = ""
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    error: str = ""
    started_at_ms: int = 0
    finished_at_ms: int | None = None


class AgentToolCallDTO(BaseModel):
    """工具调用审计记录。"""

    model_config = ConfigDict(extra="ignore")

    call_id: str = ""
    execution_id: str = ""
    exchange_id: int = 0
    account_id: int = 0
    account_label: str = ""
    tool_name: str = ""
    status: str = ""
    arguments: Any = None
    result: Any = None
    error: str = ""
    created_at_ms: int = 0


class MarketSignalDTO(BaseModel):
    """机会信号与闸门明细视图。"""

    model_config = ConfigDict(extra="ignore")

    signal_id: str = ""
    dedup_key: str = ""
    exchange_id: int = 0
    account_id: int = 0
    symbol: str = ""
    setup_type: str = ""
    direction: str = ""
    regime: str = ""
    score: float | int = 0
    entry_low: str | None = None
    entry_high: str | None = None
    suggested_entry: str | None = None
    stop_price: str | None = None
    target1: str | None = None
    target2: str | None = None
    rr_t1: str | None = None
    status: str = ""
    reject_code: str | None = None
    reject_stage: str | None = None
    reject_reason: str | None = None
    reasons: list[Any] = Field(default_factory=list)
    score_breakdown: dict[str, Any] = Field(default_factory=dict)
    gate: list[Any] = Field(default_factory=list)
    features: dict[str, Any] = Field(default_factory=dict)
    feature_set: dict[str, Any] = Field(default_factory=dict)
    execution_id: str | None = None
    decision_id: str | None = None
    strategy_id: str | None = None
    llm_confidence: str | None = None
    size_factor: str | None = None
    anchor_open_time_ms: int = 0
    created_at_ms: int = 0
    valid_until_ms: int | None = None
    updated_at_ms: int = 0
    outcomes: list[dict[str, Any]] | None = None


class SignalPerformanceResponse(BaseModel):
    """信号事后期望 R 与归因汇总响应。"""

    model_config = ConfigDict(extra="ignore")

    horizon: str = "24h"
    total_evaluated: int = 0
    by_setup: dict[str, Any] = Field(default_factory=dict)
    llm_vetoed_count: int = 0
    llm_vetoed_avg_r: float | None = None
    gate_rejected_count: int = 0
    gate_rejected_avg_r: float | None = None


class SignalScanRequest(BaseModel):
    """手动触发机会扫描请求体。"""

    model_config = ConfigDict(extra="ignore")

    symbols: list[str] | None = None


class SetupConfigDTO(BaseModel):
    """机会引擎与扫盘预设配置视图。"""

    model_config = ConfigDict(extra="ignore")

    exchange_id: int = 0
    account_id: int = 0
    mode: Literal["off", "live"] = "off"
    scan_profile: str = "swing"
    trend_timeframe: str = "1d"
    structure_timeframe: str = "4h"
    trigger_timeframe: str = "1h"
    bar_close_delay_seconds: int = 2
    enabled_setups: list[str] = Field(default_factory=list)
    symbols: list[str] = Field(default_factory=list)
    min_score: int = 60
    min_rr: float = 2.0
    fee_rate: float = 0.0
    signal_valid_bars: int = 4
    max_same_direction: int = 2
    gate_overrides: dict[str, Any] = Field(default_factory=dict)
    symbol_overrides: dict[str, Any] = Field(default_factory=dict)
    updated_at_ms: int = 0
    last_scan: Any = None
    next_scan_ms: int | None = None


class SetupConfigUpdateRequest(BaseModel):
    """更新机会引擎与扫盘预设配置请求体。"""

    model_config = ConfigDict(extra="ignore")

    exchange_id: int | None = None
    account_id: int | None = None
    mode: Literal["off", "live"] | None = None
    scan_profile: str | None = None
    trend_timeframe: str | None = None
    structure_timeframe: str | None = None
    trigger_timeframe: str | None = None
    bar_close_delay_seconds: int | None = None
    enabled_setups: list[str] | None = None
    symbols: list[str] | None = None
    min_score: int | None = None
    min_rr: float | None = None
    min_net_rr: float | None = None
    fee_rate: float | None = None
    signal_valid_bars: int | None = None
    max_same_direction: int | None = None
    gate_overrides: dict[str, Any] | None = None
    symbol_overrides: dict[str, Any] | None = None


class AgentRunResponse(BaseModel):
    """手动触发 Agent 分析结果。"""

    model_config = ConfigDict(extra="ignore")

    execution_id: str = ""
    status: str = ""
    executed: bool = False
    error: str | None = None
    decision: dict[str, Any] | None = None
    results: list[dict[str, Any]] = Field(default_factory=list)


# ---------- Tools / MCP ----------


class ToolCatalogResponse(BaseModel):
    """工具目录汇总响应。"""

    model_config = ConfigDict(extra="ignore")

    services: dict[str, str] = Field(default_factory=dict)
    tools: list[dict[str, Any]] = Field(default_factory=list)


class ToolSourceDTO(BaseModel):
    """内置或外部工具源视图。"""

    model_config = ConfigDict(extra="ignore")

    source_id: str = ""
    name: str = ""
    kind: str = "builtin"
    transport: str = ""
    endpoint: str = ""
    command: list[str] = Field(default_factory=list)
    has_env: bool = False
    has_headers: bool = False
    enabled: bool = True
    enabled_for: list[str] = Field(default_factory=list)
    trust: str = "builtin"
    description_hash: str = ""
    status: str = ""
    last_error: str = ""
    tool_count: int | None = None


class ToolSourceWriteRequest(BaseModel):
    """创建或更新外部工具源请求体。"""

    model_config = ConfigDict(extra="ignore")

    source_id: str | None = None
    name: str | None = None
    kind: str | None = None
    transport: str | None = None
    endpoint: str | None = None
    command: list[str] | None = None
    env: dict[str, str] | None = None
    headers: dict[str, str] | None = None
    enabled: bool | None = None


class ToolSourceTestResponse(BaseModel):
    """外部工具源连通性测试结果。"""

    model_config = ConfigDict(extra="ignore")

    ok: bool = False
    source_id: str = ""
    tool_count: int | None = None
    tools: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None
    status: str = ""
    message: str = ""


class ToolGrantDTO(BaseModel):
    """外部工具授权记录。"""

    model_config = ConfigDict(extra="ignore")

    grant_id: str = ""
    source_key: str = ""
    source_id: str = ""
    tool_name: str = ""
    policy: str = "ask"
    enabled_for: list[str] = Field(default_factory=list)
    description_hash: str = ""


class ToolGrantUpdateRequest(BaseModel):
    """更新外部工具授权策略请求体。"""

    model_config = ConfigDict(extra="ignore")

    tool_name: str = ""
    policy: str = "ask"
    description_hash: str = ""


class McpRegistryItemDTO(BaseModel):
    """官方 MCP Registry 服务器条目。"""

    model_config = ConfigDict(extra="ignore")

    name: str = ""
    description: str = ""
    version: str = ""
    repository_url: str = ""
    package_count: int = 0
    trust: str = "external"
    default_enabled_for: list[str] = Field(default_factory=list)
    default_policy: str = "ask"


class McpRegistryPageResponse(BaseModel):
    """官方 MCP Registry 分页响应。"""

    model_config = ConfigDict(extra="ignore")

    items: list[McpRegistryItemDTO] = Field(default_factory=list)
    next_cursor: str = ""
    count: int = 0


# ---------- Chat / Sessions / Memories / Actions ----------


class ChatSessionDTO(BaseModel):
    """对话会话视图（详情接口包含 messages/attachments/exports）。"""

    model_config = ConfigDict(extra="ignore")

    session_id: str = ""
    title: str = ""
    pinned: bool = False
    archived: bool = False
    exchange_id: int = 0
    account_id: int = 0
    account_label: str = ""
    trade_env: str = "demo"
    model_id: str = ""
    permission_mode: str = "ask"
    active_skills: list[str] = Field(default_factory=list)
    summary: str = ""
    token_used: int = 0
    created_at_ms: int = 0
    updated_at_ms: int = 0
    messages: list[dict[str, Any]] | None = None
    attachments: list[dict[str, Any]] | None = None
    exports: list[dict[str, Any]] | None = None


class ChatSessionWriteRequest(BaseModel):
    """创建或更新对话会话请求体。"""

    model_config = ConfigDict(extra="ignore")

    title: str | None = None
    pinned: bool | None = None
    archived: bool | None = None
    exchange_id: int | None = None
    account_id: int | None = None
    account_label: str | None = None
    trade_env: str | None = None
    model_id: str | None = None
    permission_mode: str | None = None
    active_skills: list[str] | None = None


class ChatMessageSendRequest(BaseModel):
    """发送对话消息请求体。"""

    model_config = ConfigDict(extra="ignore")

    content: str = ""
    attachment_ids: list[str] | None = None
    model_id: str | None = None
    reasoning_effort: str | None = None


class ChatMessageStartResponse(BaseModel):
    """启动异步对话轮次响应。"""

    model_config = ConfigDict(extra="ignore")

    run_id: str = ""
    session_id: str = ""
    user_message: dict[str, Any] = Field(default_factory=dict)


class ChatAttachmentDTO(BaseModel):
    """对话附件元数据。"""

    model_config = ConfigDict(extra="ignore")

    attachment_id: str = ""
    session_id: str = ""
    filename: str = ""
    mime_type: str = ""
    file_ext: str = ""
    size_bytes: int = 0
    parse_status: str = ""
    parse_error: str | None = None
    chunk_count: int = 0
    char_count: int = 0
    created_at_ms: int = 0


class ChatExportDTO(BaseModel):
    """对话导出记录元数据。"""

    model_config = ConfigDict(extra="ignore")

    export_id: str = ""
    session_id: str = ""
    format: str = ""
    title: str = ""
    file_path: str = ""
    size_bytes: int = 0
    row_count: int = 0
    redacted: bool = True
    created_at_ms: int = 0


class ChatSettingsDTO(BaseModel):
    """对话全局设置响应。"""

    model_config = ConfigDict(extra="ignore")

    daily_token_budget: int = 0
    session_token_budget: int = 0
    max_tool_calls_per_turn: int = 0
    max_l3_per_hour: int = 0
    retention_days: dict[str, int] = Field(default_factory=dict)
    default_permission_mode: str = "ask"
    privacy_local_only: bool = False
    privacy_mask_amounts: bool = False
    tool_overrides: dict[str, str] = Field(default_factory=dict)


class ChatSettingsUpdateRequest(BaseModel):
    """更新对话全局设置请求体。"""

    model_config = ConfigDict(extra="ignore")

    default_permission_mode: str | None = None
    daily_token_budget: int | None = None
    session_token_budget: int | None = None
    max_tool_calls_per_turn: int | None = None
    max_l3_per_hour: int | None = None
    privacy_local_only: bool | None = None
    privacy_mask_amounts: bool | None = None
    retention_days: dict[str, int] | None = None
    tool_overrides: dict[str, str] | None = None


class ChatMemoryDTO(BaseModel):
    """长期记忆词条视图。"""

    model_config = ConfigDict(extra="ignore")

    memory_id: str = ""
    category: str = "preference"
    content: str = ""
    scope: str = "global"
    account_id: int = 0
    enabled: bool = True
    created_at_ms: int = 0
    updated_at_ms: int = 0


class ChatMemoryWriteRequest(BaseModel):
    """创建或更新对话记忆请求体。"""

    model_config = ConfigDict(extra="ignore")

    content: str | None = None
    category: str | None = None
    scope: str | None = None
    account_id: int | None = None
    enabled: bool | None = None


class ChatActionDTO(BaseModel):
    """人工审批提案卡片视图。"""

    model_config = ConfigDict(extra="ignore")

    action_id: str = ""
    session_id: str = ""
    action_type: str = ""
    risk_level: str = "L2"
    status: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    payload_hash: str = ""
    preview: dict[str, Any] = Field(default_factory=dict)
    exchange_id: int = 0
    account_id: int = 0
    trade_env: str = "demo"
    reason: str = ""
    external_context: Any = None
    result: Any = None
    error: str | None = None
    expires_at_ms: int | None = None
    confirmed_at_ms: int | None = None
    executed_at_ms: int | None = None


class ChatActionDecisionRequest(BaseModel):
    """人工确认或拒绝待执行提案卡片请求体。"""

    model_config = ConfigDict(extra="ignore")

    payload_hash: str | None = None
    confirm_phrase: str | None = None
    allow_for_session: bool | None = None
    account_id: int | None = None
    trade_env: str | None = None
    expected_live_phrase: str | None = None
    reason: str | None = None


class ChatCommandDTO(BaseModel):
    """斜杠命令说明项。"""

    model_config = ConfigDict(extra="ignore")

    command: str = ""
    prompt_key: str = ""
    title: str = ""


class MemoryDeleteResponse(BaseModel):
    """删除对话记忆响应。"""

    model_config = ConfigDict(extra="ignore")

    deleted: bool = True
    memory_id: str


# ---------- Skills ----------


class SkillDTO(BaseModel):
    """已安装 Skill 视图。"""

    model_config = ConfigDict(extra="ignore")

    skill_id: str = ""
    name: str = ""
    version: str = ""
    description: str = ""
    source_path: str = ""
    sha256: str = ""
    max_risk_level: str = "L1"
    allowed_tools: list[str] = Field(default_factory=list)
    enabled: bool = False


class SkillIndexItemDTO(BaseModel):
    """远程 Skill 索引预览项。"""

    model_config = ConfigDict(extra="ignore")

    name: str = ""
    version: str = "1.0.0"
    description: str = ""
    download_url: str = ""
    sha256: str = ""
    max_risk_level: str = "L1"
    allowed_tools: list[str] = Field(default_factory=list)
    default_enabled: bool = False


class SkillGithubItemDTO(BaseModel):
    """GitHub Skill 目录浏览项。"""

    model_config = ConfigDict(extra="ignore")

    name: str = ""
    repo: str = ""
    path: str = ""
    html_url: str = ""
    raw_skill_md: str = ""


class SkillMarketItemDTO(BaseModel):
    """skills.sh 市场搜索结果项。"""

    model_config = ConfigDict(extra="ignore")

    name: str = ""
    skill_id: str = ""
    repo: str = ""
    path: str = ""
    installs: int = 0
    html_url: str = ""
    source_type: str = "skills_sh"


class SkillIndexInstallRequest(BaseModel):
    """从索引安装 Skill 请求体。"""

    model_config = ConfigDict(extra="ignore")

    download_url: str = ""
    sha256: str = ""


class SkillGithubInstallRequest(BaseModel):
    """从 GitHub SKILL.md 安装请求体。"""

    model_config = ConfigDict(extra="ignore")

    raw_skill_md: str = ""


class SkillMarketInstallRequest(BaseModel):
    """从市场安装 Skill 请求体。"""

    model_config = ConfigDict(extra="ignore")

    repo: str = ""
    skill_id: str = ""


class SkillImportRequest(BaseModel):
    """从本地路径导入 Skill 请求体。"""

    model_config = ConfigDict(extra="ignore")

    source_path: str = ""


class SkillUpdateRequest(BaseModel):
    """启停 Skill 请求体。"""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = False


__all__ = [
    "AgentDecisionDTO",
    "AgentExecutionDTO",
    "AgentPromptPreviewRequest",
    "AgentPromptPreviewResponse",
    "AgentPromptResetResponse",
    "AgentPromptSaveResponse",
    "AgentPromptSectionDTO",
    "AgentPromptWriteRequest",
    "AgentRunResponse",
    "AgentStatusDTO",
    "AgentToolCallDTO",
    "ChatActionDTO",
    "ChatActionDecisionRequest",
    "ChatAttachmentDTO",
    "ChatCommandDTO",
    "ChatExportDTO",
    "ChatMemoryDTO",
    "ChatMemoryWriteRequest",
    "ChatMessageSendRequest",
    "ChatMessageStartResponse",
    "ChatSessionDTO",
    "ChatSessionWriteRequest",
    "ChatSettingsDTO",
    "ChatSettingsUpdateRequest",
    "MarketSignalDTO",
    "McpRegistryItemDTO",
    "McpRegistryPageResponse",
    "MemoryDeleteResponse",
    "SetupConfigDTO",
    "SetupConfigUpdateRequest",
    "SignalPerformanceResponse",
    "SignalScanRequest",
    "SkillDTO",
    "SkillGithubInstallRequest",
    "SkillGithubItemDTO",
    "SkillImportRequest",
    "SkillIndexInstallRequest",
    "SkillIndexItemDTO",
    "SkillMarketInstallRequest",
    "SkillMarketItemDTO",
    "SkillUpdateRequest",
    "ToolCatalogResponse",
    "ToolGrantDTO",
    "ToolGrantUpdateRequest",
    "ToolSourceDTO",
    "ToolSourceTestResponse",
    "ToolSourceWriteRequest",
]
