"""T15 声明式 Skill 解析、zip-slip 防护与权限单向收敛测试。"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from astra_trade.backend.modules.agent.chat.common.skills import (
    SkillManifestError,
    converge_skill_permissions,
    install_skill_from_path,
    load_skill_body,
    parse_skill_markdown,
)

_SAMPLE_SKILL = """---
name: swing_review
version: 1.2.0
description: 波段复盘 Skill
max_risk_level: L2
allowed_tools: get_ticker, export_table, forbidden_extra
tags: review, swing
---
# 波段复盘步骤
先查看持仓与风控，再输出复盘摘要。
"""


def test_skill_manifest_convergence_and_install(tmp_path: Path) -> None:
    """验证 Skill 无法突破会话模式或扩大工具集，支持目录与 zip 安装。"""
    manifest = parse_skill_markdown(_SAMPLE_SKILL)
    assert manifest.name == "swing_review"
    assert manifest.max_risk_level == "L2"

    # 会话为 read_only 时，Skill 宣告 L2 也被收敛至 L0
    lvl, tools = converge_skill_permissions(
        manifest,
        session_mode="read_only",
        session_tools={"get_ticker", "search_document"},
    )
    assert lvl == "L0"
    assert tools == {"get_ticker"}

    # Skill 禁止声明 L4
    with pytest.raises(SkillManifestError, match="L4"):
        parse_skill_markdown("---\nname: bad\nmax_risk_level: L4\n---\nbody")

    # 正常 zip 安装 + 渐进加载 body
    good_zip = tmp_path / "good.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("SKILL.md", _SAMPLE_SKILL)
    installed, dest = install_skill_from_path(good_zip, tmp_path / "skills")
    assert installed.name == "swing_review"
    assert "波段复盘步骤" in load_skill_body(dest)

    # zip-slip 路径穿越必须拦截
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("SKILL.md", _SAMPLE_SKILL)
        zf.writestr("../../outside.txt", "pwned")
    with pytest.raises(SkillManifestError, match="非法压缩包路径"):
        install_skill_from_path(evil_zip, tmp_path / "skills_evil")
