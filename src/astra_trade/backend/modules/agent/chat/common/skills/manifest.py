"""声明式 ``SKILL.md`` 清单定义与解析校验。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

import yaml  # type: ignore[import-untyped]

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


def _to_str_tuple(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, list):
        return tuple(str(t).strip() for t in raw if str(t).strip())
    if isinstance(raw, str):
        return tuple(t.strip() for t in raw.split(",") if t.strip())
    return ()


def parse_skill_markdown(raw_text: str) -> SkillManifest:
    """解析 ``SKILL.md`` YAML front-matter（支持多行折叠/嵌套 metadata）与正文。"""
    text = (raw_text or "").lstrip("\ufeff")
    if not text.startswith("---"):
        raise SkillManifestError("SKILL.md 缺少 front-matter（---）")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise SkillManifestError("SKILL.md front-matter 未闭合")

    try:
        loaded = yaml.safe_load(parts[1])
    except yaml.YAMLError as exc:
        raise SkillManifestError(f"SKILL.md YAML front-matter 解析失败: {exc}") from exc
    if not isinstance(loaded, dict):
        raise SkillManifestError("SKILL.md front-matter 必须是 YAML 映射对象")

    raw_meta = loaded.get("metadata")
    nested_meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}

    name = str(loaded.get("name") or "").strip()
    if not name:
        raise SkillManifestError("SKILL.md 缺少 name 字段")
    max_risk = (
        str(loaded.get("max_risk_level") or nested_meta.get("max_risk_level") or "L1")
        .strip()
        .upper()
    )
    if max_risk not in _RISK_ORDER:
        raise SkillManifestError(f"非法 max_risk_level: {max_risk}")
    # Skill 永远不能声明 L4 权限
    if max_risk == "L4":
        raise SkillManifestError("Skill 禁止声明 L4 权限")

    version = str(loaded.get("version") or nested_meta.get("version") or "1.0.0").strip() or "1.0.0"
    allowed_tools = _to_str_tuple(loaded.get("allowed_tools"))
    tags = _to_str_tuple(loaded.get("tags"))
    description = str(loaded.get("description") or "").strip()
    body = parts[2].strip()
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return SkillManifest(
        name=name,
        description=description,
        version=version,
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
