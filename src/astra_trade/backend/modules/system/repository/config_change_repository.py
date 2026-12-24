"""系统参数变更留痕仓储。"""

from __future__ import annotations

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.system.models.entity import ConfigChangeLog


class ConfigChangeLogRepository(BaseRepository[ConfigChangeLog]):
    """``config_change_log`` 仓储，写操作复用泛型仓储的写锁重试与事务上下文。"""

    model = ConfigChangeLog

    async def recent(self, limit: int = 100) -> list[ConfigChangeLog]:
        """按变更时间倒序返回最近的变更记录。"""
        return await self.list(
            order_by=ConfigChangeLog.changed_at_ms.desc(),
            limit=limit,
        )

    async def recent_for_key(self, config_key: str, limit: int = 100) -> list[ConfigChangeLog]:
        """按配置键过滤并按变更时间倒序返回记录。"""
        return await self.list(
            ConfigChangeLog.config_key == config_key,
            order_by=ConfigChangeLog.changed_at_ms.desc(),
            limit=limit,
        )

    async def mark_rolled_back(
        self,
        change_id: int,
        *,
        rolled_back_by: str,
        rolled_back_at_ms: int,
    ) -> bool:
        """把指定变更标记为已回滚，返回是否命中记录。"""
        return await self.update_by_id(
            change_id,
            status="rolled_back",
            rolled_back_by=rolled_back_by,
            rolled_back_at_ms=rolled_back_at_ms,
        )


__all__ = ["ConfigChangeLogRepository"]
