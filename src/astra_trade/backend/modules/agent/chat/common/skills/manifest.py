"""声明式 ``SKILL.md`` 清单定义与解析校验。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

_RISK_ORDER = {"L0": 0, "L1": 1, "L2": 2, "L3": 3, "L4": 4}
_MODE_MAX_RISK = {"read_only": "L0", "ask": "L3", "auto": "L3"}


class SkillManifestError(ValueError):
    """``SKILL.md`` 格式或安全约束非法。"""


@dataclass(frozen=True, slots=True)
class SkillManifest:
    """解析后的声明式 Skill 清单（支持渐进披露：先 summary 后 body）。"""

    name: str
    description: str
    version: str = "1.0.0"
    max_risk_level: str = "L1"
    allowed_tools: tuple[str, ...] = ()
    body: str = ""
    sha256: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)

    def summary_dict(self) -> dict[str, object]:
        """返回轻量元数据摘要（渐进式披露第一层）。"""
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "max_risk_level": self.max_risk_level,
            "allowed_tools": list(self.allowed_tools),
            "tags": list(self.tags),
            "sha256": self.sha256,
        }


def parse_skill_markdown(raw_text: str) -> SkillManifest:
    """解析 ``SKILL.md`` front-matter 与正文。"""
    text = (raw_text or "").lstrip("\ufeff")
    if not text.startswith("---"):
        raise SkillManifestError("SKILL.md 缺少 front-matter（---）")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise SkillManifestError("SKILL.md front-matter 未闭合")

    meta: dict[str, str] = {}
    for line in parts[1].splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in stripped:
            raise SkillManifestError(f"SKILL.md 元数据行非法: {stripped}")
        k, v = stripped.split(":", 1)
        meta[k.strip()] = v.strip().strip('"').strip("'")

    name = meta.get("name", "").strip()
    if not name:
        raise SkillManifestError("SKILL.md 缺少 name 字段")
    max_risk = meta.get("max_risk_level", "L1").strip().upper()
    if max_risk not in _RISK_ORDER:
        raise SkillManifestError(f"非法 max_risk_level: {max_risk}")
    # Skill 永远不能声明 L4 权限
    if max_risk == "L4":
        raise SkillManifestError("Skill 禁止声明 L4 权限")

    tools_raw = meta.get("allowed_tools", "")
    allowed_tools = tuple(t.strip() for t in tools_raw.split(",") if t.strip())
    tags_raw = meta.get("tags", "")
    tags = tuple(t.strip() for t in tags_raw.split(",") if t.strip())
    body = parts[2].strip()
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return SkillManifest(
        name=name,
        description=meta.get("description", "").strip(),
        version=meta.get("version", "1.0.0").strip() or "1.0.0",
        max_risk_level=max_risk,
        allowed_tools=allowed_tools,
        body=body,
        sha256=digest,
        tags=tags,
    )


def converge_skill_permissions(
    skill: SkillManifest,
    *,
    session_mode: str,
    session_tools: set[str],
) -> tuple[str, set[str]]:
    """单向收敛原则：Skill 绝不能突破会话模式或扩大可用工具集。"""
    mode_cap = _MODE_MAX_RISK.get(session_mode, "L0")
    effective_level = (
        skill.max_risk_level
        if _RISK_ORDER[skill.max_risk_level] <= _RISK_ORDER[mode_cap]
        else mode_cap
    )
    if skill.allowed_tools:
        effective_tools = set(session_tools).intersection(skill.allowed_tools)
    else:
        effective_tools = set(session_tools)
    return effective_level, effective_tools


__all__ = [
    "SkillManifest",
    "SkillManifestError",
    "converge_skill_permissions",
    "parse_skill_markdown",
]
