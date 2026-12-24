"""声明式 Skill 公共包门面。"""

from __future__ import annotations

from astra_trade.backend.modules.agent.chat.common.skills.index_client import (
    DEFAULT_GITHUB_SKILLS_REPO,
    DEFAULT_MCP_REGISTRY_URL,
    DEFAULT_SKILLS_SH_QUERY,
    DEFAULT_SKILLS_SH_URL,
    SkillIndexError,
    browse_github_skills,
    browse_mcp_registry,
    browse_mcp_registry_page,
    download_and_verify_skill_zip,
    download_github_skill_md,
    fetch_curated_skill_index,
    resolve_and_download_github_skill_md,
    search_skills_sh,
)
from astra_trade.backend.modules.agent.chat.common.skills.installer import (
    install_skill_from_path,
    load_skill_body,
)
from astra_trade.backend.modules.agent.chat.common.skills.manifest import (
    SkillManifest,
    SkillManifestError,
    converge_skill_permissions,
    parse_skill_markdown,
)

__all__ = [
    "DEFAULT_GITHUB_SKILLS_REPO",
    "DEFAULT_MCP_REGISTRY_URL",
    "DEFAULT_SKILLS_SH_QUERY",
    "DEFAULT_SKILLS_SH_URL",
    "SkillIndexError",
    "SkillManifest",
    "SkillManifestError",
    "browse_github_skills",
    "browse_mcp_registry",
    "browse_mcp_registry_page",
    "converge_skill_permissions",
    "download_and_verify_skill_zip",
    "download_github_skill_md",
    "fetch_curated_skill_index",
    "install_skill_from_path",
    "load_skill_body",
    "parse_skill_markdown",
    "resolve_and_download_github_skill_md",
    "search_skills_sh",
]
