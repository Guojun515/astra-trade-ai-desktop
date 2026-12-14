"""多提示词注册与组合公共包。"""

from __future__ import annotations

from astra_trade.libs.prompts.composer import ComposedPrompt, PromptComposer
from astra_trade.libs.prompts.loader import (
    builtin_prompts_dir,
    load_builtin_sections,
    parse_prompt_markdown,
)
from astra_trade.libs.prompts.registry import (
    MAX_PROMPT_LENGTH,
    PromptRegistry,
    PromptValidationError,
)
from astra_trade.libs.prompts.section import (
    KIND_PRIORITY,
    PromptEditableMode,
    PromptKind,
    PromptSection,
    matches_when,
)


def context_prompt(context_json: str) -> str:
    """构造用户上下文提示。"""
    return f"以下是当前系统快照（JSON）。请分析并给出下一步决策。\n{context_json}"


__all__ = [
    "KIND_PRIORITY",
    "MAX_PROMPT_LENGTH",
    "ComposedPrompt",
    "PromptComposer",
    "PromptEditableMode",
    "PromptKind",
    "PromptRegistry",
    "PromptSection",
    "PromptValidationError",
    "builtin_prompts_dir",
    "context_prompt",
    "load_builtin_sections",
    "matches_when",
    "parse_prompt_markdown",
]
