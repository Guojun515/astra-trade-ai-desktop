"""Agent 模块 HTTP API 统一请求与响应 DTO（Prompts / Auto / Tools / Chat / Skills）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AgentRecordDTO(BaseModel):
    """通用 Agent 域对象响应视图（保留全部动态字段与扩展属性）。"""

    model_config = ConfigDict(extra="allow")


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


class SignalScanRequest(BaseModel):
    """手动触发机会扫描请求体。"""

    model_config = ConfigDict(extra="ignore")

    symbols: list[str] | None = None


class SetupConfigUpdateRequest(BaseModel):
    """更新机会引擎与扫盘预设配置请求体。"""

    model_config = ConfigDict(extra="allow")


class ToolCatalogResponse(BaseModel):
    """工具目录汇总响应。"""

    services: dict[str, str] = Field(default_factory=dict)
    tools: list[dict[str, Any]] = Field(default_factory=list)


class ToolSourceWriteRequest(BaseModel):
    """创建或更新外部工具源请求体。"""

    model_config = ConfigDict(extra="allow")


class ToolGrantUpdateRequest(BaseModel):
    """更新外部工具授权策略请求体。"""

    model_config = ConfigDict(extra="allow")


class ChatSessionWriteRequest(BaseModel):
    """创建或更新对话会话请求体。"""

    model_config = ConfigDict(extra="allow")


class ChatMessageSendRequest(BaseModel):
    """发送对话消息请求体。"""

    model_config = ConfigDict(extra="ignore")

    content: str = ""
    attachment_ids: list[str] | None = None
    model_id: str | None = None
    reasoning_effort: str | None = None


class ChatSettingsUpdateRequest(BaseModel):
    """更新对话全局设置请求体。"""

    model_config = ConfigDict(extra="allow")


class ChatMemoryWriteRequest(BaseModel):
    """创建或更新对话记忆请求体。"""

    model_config = ConfigDict(extra="allow")


class ChatActionDecisionRequest(BaseModel):
    """人工确认或拒绝待执行提案卡片请求体。"""

    model_config = ConfigDict(extra="allow")


class ChatCommandDTO(BaseModel):
    """斜杠命令说明项。"""

    model_config = ConfigDict(extra="allow")


class MemoryDeleteResponse(BaseModel):
    """删除对话记忆响应。"""

    deleted: bool = True
    memory_id: str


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
    "AgentPromptPreviewRequest",
    "AgentPromptWriteRequest",
    "AgentRecordDTO",
    "ChatActionDecisionRequest",
    "ChatCommandDTO",
    "ChatMemoryWriteRequest",
    "ChatMessageSendRequest",
    "ChatSessionWriteRequest",
    "ChatSettingsUpdateRequest",
    "MemoryDeleteResponse",
    "SetupConfigUpdateRequest",
    "SignalScanRequest",
    "SkillGithubInstallRequest",
    "SkillImportRequest",
    "SkillIndexInstallRequest",
    "SkillMarketInstallRequest",
    "SkillUpdateRequest",
    "ToolCatalogResponse",
    "ToolGrantUpdateRequest",
    "ToolSourceWriteRequest",
]
