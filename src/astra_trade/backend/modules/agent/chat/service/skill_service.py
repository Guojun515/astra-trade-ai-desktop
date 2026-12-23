"""声明式 Skill 管理服务（封装仓储与本地目录/zip 安装）。"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from astra_trade.backend.infra.db import get_sessionmaker
from astra_trade.backend.modules.agent.chat.common.skills import (
    SkillManifestError,
    install_skill_from_path,
)
from astra_trade.backend.modules.agent.repository import SkillPackageRepository
from astra_trade.common.config import get_settings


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


__all__ = ["SkillManifestError", "SkillService"]
