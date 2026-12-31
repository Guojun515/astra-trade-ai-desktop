"""数据库基础设施包：引擎、事务、泛型仓储与迁移入口。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.infra.db.base import Base as Base
    from astra_trade.backend.infra.db.base_repository import BaseRepository as BaseRepository
    from astra_trade.backend.infra.db.engine import SessionFactory as SessionFactory
    from astra_trade.backend.infra.db.engine import dispose_engine as dispose_engine
    from astra_trade.backend.infra.db.engine import get_engine as get_engine
    from astra_trade.backend.infra.db.engine import get_sessionmaker as get_sessionmaker
    from astra_trade.backend.infra.db.engine import session_scope as session_scope
    from astra_trade.backend.infra.db.engine import shrink_memory as shrink_memory
    from astra_trade.backend.infra.db.migrate import upgrade as upgrade
    from astra_trade.backend.infra.db.unit_of_work import unit_of_work as unit_of_work
    from astra_trade.backend.infra.db.upsert import upsert_rows as upsert_rows
    from astra_trade.backend.infra.db.writer import DatabaseWriter as DatabaseWriter

_EXPORT_MODULES: dict[str, str] = {
    "Base": "astra_trade.backend.infra.db.base",
    "BaseRepository": "astra_trade.backend.infra.db.base_repository",
    "DatabaseWriter": "astra_trade.backend.infra.db.writer",
    "SessionFactory": "astra_trade.backend.infra.db.engine",
    "dispose_engine": "astra_trade.backend.infra.db.engine",
    "get_engine": "astra_trade.backend.infra.db.engine",
    "get_sessionmaker": "astra_trade.backend.infra.db.engine",
    "session_scope": "astra_trade.backend.infra.db.engine",
    "shrink_memory": "astra_trade.backend.infra.db.engine",
    "unit_of_work": "astra_trade.backend.infra.db.unit_of_work",
    "upgrade": "astra_trade.backend.infra.db.migrate",
    "upsert_rows": "astra_trade.backend.infra.db.upsert",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "Base",
    "BaseRepository",
    "DatabaseWriter",
    "dispose_engine",
    "get_engine",
    "get_sessionmaker",
    "session_scope",
    "shrink_memory",
    "unit_of_work",
    "upgrade",
    "upsert_rows",
]
