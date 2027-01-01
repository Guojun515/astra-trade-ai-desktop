"""方言无关批量 UPSERT 助手（0.2.3 SQLite，0.3.1 可直接切换 MySQL 8.0）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession


async def upsert_rows(
    session: AsyncSession,
    model: type[Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    index_elements: Sequence[str],
    update_fields: Sequence[str] | None = None,
    static_updates: Mapping[str, Any] | None = None,
    chunk_size: int = 50,
    ignore_conflicts: bool = False,
) -> None:
    """按批执行方言无关的批量 UPSERT 或 INSERT IGNORE。

    Args:
        session: 异步 SQLAlchemy 会话。
        model: ORM 模型类。
        rows: 待写入的字段字典序列。
        index_elements: 冲突唯一键列名列表。
        update_fields: 冲突时用新行值覆盖的列名（为空且 ``static_updates`` 为空时忽略冲突）。
        static_updates: 冲突时用固定值覆盖的列映射（如 ``{"updated_at_ms": now}``）。
        chunk_size: 每批行数（兼顾 SQLite 绑定变量上限与低写锁争抢）。
        ignore_conflicts: 为 True 时冲突行直接忽略（ON CONFLICT DO NOTHING / INSERT IGNORE）。
    """
    if not rows:
        return
    bind = session.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "sqlite"
    eff_chunk = max(1, int(chunk_size))

    for start in range(0, len(rows), eff_chunk):
        chunk = [dict(item) for item in rows[start : start + eff_chunk]]
        if dialect_name in {"mysql", "mariadb"}:
            stmt_m = mysql_insert(model).values(chunk)
            if ignore_conflicts or (not update_fields and not static_updates):
                stmt_m = stmt_m.prefix_with("IGNORE")
            else:
                set_map: dict[str, Any] = {
                    col: stmt_m.inserted[col] for col in (update_fields or ())
                }
                if static_updates:
                    set_map.update(static_updates)
                stmt_m = stmt_m.on_duplicate_key_update(**set_map)
            await session.execute(stmt_m)
        else:
            stmt_s = sqlite_insert(model).values(chunk)
            index_cols = [getattr(model, col) for col in index_elements]
            if ignore_conflicts or (not update_fields and not static_updates):
                stmt_s = stmt_s.on_conflict_do_nothing(index_elements=index_cols)
            else:
                set_map_s: dict[str, Any] = {
                    col: getattr(stmt_s.excluded, col) for col in (update_fields or ())
                }
                if static_updates:
                    set_map_s.update(static_updates)
                stmt_s = stmt_s.on_conflict_do_update(
                    index_elements=index_cols,
                    set_=set_map_s,
                )
            await session.execute(stmt_s)


__all__ = ["upsert_rows"]
