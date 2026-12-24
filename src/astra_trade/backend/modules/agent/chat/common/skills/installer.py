"""Skill 本地目录 / zip 安装器（含 zip-slip 路径穿越防护）。"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

from astra_trade.backend.modules.agent.chat.common.skills.manifest import (
    SkillManifest,
    SkillManifestError,
    parse_skill_markdown,
)


def install_skill_from_path(
    source_path: str | Path, target_root: Path
) -> tuple[SkillManifest, Path]:
    """从本地目录或 ``.zip`` 包安装声明式 Skill。"""
    src = Path(source_path)
    if not src.exists():
        raise SkillManifestError(f"Skill 来源不存在: {src}")
    target_root.mkdir(parents=True, exist_ok=True)

    if src.is_file() and src.suffix.lower() == ".zip":
        with zipfile.ZipFile(src, "r") as zf:
            names = zf.namelist()
            skill_entry = next(
                (n for n in names if Path(n).name.upper() == "SKILL.MD"),
                None,
            )
            if skill_entry is None:
                raise SkillManifestError("压缩包中缺少 SKILL.md")
            raw = zf.read(skill_entry).decode("utf-8", errors="replace")
            manifest = parse_skill_markdown(raw)
            dest = (target_root / manifest.name).resolve()
            dest.mkdir(parents=True, exist_ok=True)
            for info in zf.infolist():
                member_target = (dest / info.filename).resolve()
                # zip-slip 防护：禁止解压到目标目录之外
                if dest not in member_target.parents and member_target != dest:
                    raise SkillManifestError(f"检测到非法压缩包路径: {info.filename}")
                if info.is_dir():
                    member_target.mkdir(parents=True, exist_ok=True)
                else:
                    member_target.parent.mkdir(parents=True, exist_ok=True)
                    member_target.write_bytes(zf.read(info))
            return manifest, dest

    if src.is_dir():
        skill_md = src / "SKILL.md"
        if not skill_md.exists():
            raise SkillManifestError("目录中缺少 SKILL.md")
        manifest = parse_skill_markdown(skill_md.read_text(encoding="utf-8"))
        dest = (target_root / manifest.name).resolve()
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest)
        return manifest, dest

    raise SkillManifestError("仅支持本地 Skill 目录或 .zip 文件")


def load_skill_body(skill_dir: str | Path) -> str:
    """渐进加载第二层：仅在激活 Skill 时读取完整正文。"""
    md = Path(skill_dir) / "SKILL.md"
    if not md.exists():
        raise SkillManifestError(f"Skill 文件缺失: {md}")
    return parse_skill_markdown(md.read_text(encoding="utf-8")).body


__all__ = ["install_skill_from_path", "load_skill_body"]
