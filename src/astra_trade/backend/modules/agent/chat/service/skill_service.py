"""声明式 Skill 管理服务（封装仓储与本地目录/zip 安装）。"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from astra_trade.backend.infra.db import get_sessionmaker
from astra_trade.backend.modules.agent.chat.common.skills import (
    DEFAULT_GITHUB_SKILLS_REPO,
    DEFAULT_SKILLS_SH_QUERY,
    SkillIndexError,
    SkillManifestError,
    browse_github_skills,
    download_and_verify_skill_zip,
    download_github_skill_md,
    fetch_curated_skill_index,
    install_skill_from_path,
    parse_skill_markdown,
    resolve_and_download_github_skill_md,
    search_skills_sh,
)
from astra_trade.backend.modules.agent.repository import SkillPackageRepository
from astra_trade.common.config import get_settings
from astra_trade.common.utils.ids import new_id


class SkillService:
    """管理已安装 ``SKILL.md`` 包（新导入默认停用，需人工启用）。"""

    def __init__(
        self,
        *,
        session_factory: Any | None = None,
        skills_dir: Path | None = None,
    ) -> None:
        """绑定会话工厂与 Skill 落盘目录。"""
        factory = session_factory or get_sessionmaker()
        self._repo = SkillPackageRepository(factory)
        self._skills_dir = skills_dir or (get_settings().data_dir / "chat" / "skills")

    async def list_skills(self) -> list[dict[str, Any]]:
        """列出全部已安装 Skill。"""
        return await self._repo.list_skills()

    async def import_local(self, source_path: str | Path) -> dict[str, Any]:
        """从本地目录或 ``.zip`` 包导入 Skill 并登记元数据（默认停用）。"""
        manifest, dest = install_skill_from_path(source_path, self._skills_dir)
        return await self._repo.save_skill(
            name=manifest.name,
            version=manifest.version,
            description=manifest.description,
            source_path=str(dest),
            sha256=manifest.sha256,
            max_risk_level=manifest.max_risk_level,
            allowed_tools=manifest.allowed_tools,
            enabled=False,
        )

    async def import_from_index(self, download_url: str, expected_sha256: str) -> dict[str, Any]:
        """下载精选索引 Skill 包、强校验 SHA-256 并以默认停用状态安装。"""
        tmp_zip = self._skills_dir / "_downloads" / f"{new_id('dl')}.zip"
        try:
            await download_and_verify_skill_zip(
                download_url,
                expected_sha256=expected_sha256,
                dest_path=tmp_zip,
            )
            return await self.import_local(tmp_zip)
        finally:
            tmp_zip.unlink(missing_ok=True)

    async def preview_index(self, index_url: str) -> list[dict[str, Any]]:
        """拉取并预览精选 Skill 索引清单及权限摘要。"""
        return await fetch_curated_skill_index(index_url)

    async def browse_github(
        self,
        repo: str = DEFAULT_GITHUB_SKILLS_REPO,
        path: str = "skills",
    ) -> list[dict[str, Any]]:
        """只读浏览公开 GitHub Skill 仓库目录。"""
        return await browse_github_skills(repo, path=path)

    async def search_market(
        self,
        query: str = DEFAULT_SKILLS_SH_QUERY,
        *,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """通过 ``skills.sh`` 搜索公开 Skill 市场。"""
        return await search_skills_sh(query=query, limit=limit)

    async def import_from_market(self, repo: str, skill_id: str) -> dict[str, Any]:
        """按 ``skills.sh`` 返回的 ``(repo, skill_id)`` 自动定位并安装 ``SKILL.md``。"""
        raw_md, _resolved_url = await resolve_and_download_github_skill_md(repo, skill_id)
        return await self._save_raw_skill_md(raw_md)

    async def import_from_github(self, raw_skill_md_url: str) -> dict[str, Any]:
        """从 GitHub 下载单个 ``SKILL.md``、解析校验并以默认停用状态落盘安装。"""
        raw_md = await download_github_skill_md(raw_skill_md_url)
        return await self._save_raw_skill_md(raw_md)

    async def _save_raw_skill_md(self, raw_md: str) -> dict[str, Any]:
        manifest = parse_skill_markdown(raw_md)
        dest = (self._skills_dir / manifest.name).resolve()
        root = self._skills_dir.resolve()
        if root not in dest.parents:
            raise SkillManifestError(f"非法 Skill 名称路径: {manifest.name}")
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "SKILL.md").write_text(raw_md, encoding="utf-8")
        return await self._repo.save_skill(
            name=manifest.name,
            version=manifest.version,
            description=manifest.description,
            source_path=str(dest),
            sha256=manifest.sha256,
            max_risk_level=manifest.max_risk_level,
            allowed_tools=manifest.allowed_tools,
            enabled=False,
        )

    async def set_enabled(self, skill_id: str, enabled: bool) -> dict[str, Any] | None:
        """启用或停用指定 Skill。"""
        return await self._repo.set_enabled(skill_id, enabled)

    async def delete_skill(self, skill_id: str) -> bool:
        """删除 Skill 记录及其本地文件目录。"""
        removed = await self._repo.delete_skill(skill_id)
        if removed is None:
            return False
        raw_path = str(removed.get("source_path") or "")
        if raw_path:
            target = Path(raw_path).resolve()
            root = self._skills_dir.resolve()
            if root in target.parents and target.exists():
                shutil.rmtree(target, ignore_errors=True)
        return True


__all__ = ["SkillIndexError", "SkillManifestError", "SkillService"]
