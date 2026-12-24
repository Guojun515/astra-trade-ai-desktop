"""一次性迁移脚本：把旧独立舆情库 ``astra_intel.db`` 数据并入主库。

用法::

    python scripts/migrate_intel_db.py --dry-run
    python scripts/migrate_intel_db.py

脚本会先对主库做一份时间戳备份，再按表列交集逐行 ``INSERT OR IGNORE``
写入主库的 sentiment_* 表；旧库文件保留待人工确认后再删除。
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import time
from typing import Any

from astra_trade.common.config import get_settings

_INTEL_TABLES = (
    "sentiment_item",
    "sentiment_metric",
    "sentiment_snapshot",
    "sentiment_fetch_log",
    "sentiment_trigger_log",
)


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    """返回表的列名列表，表不存在时返回空列表。"""
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [str(row[1]) for row in rows]


def migrate(*, dry_run: bool = False) -> dict[str, int]:
    """执行旧库到主库的数据合并，返回各表迁移行数。"""
    settings = get_settings()
    old_path = settings.intel_database_path
    main_path = settings.database_path
    if not old_path.exists():
        raise FileNotFoundError(f"未找到旧舆情库: {old_path}")
    if not main_path.exists():
        raise FileNotFoundError(f"未找到主库，请先执行迁移: {main_path}")

    if not dry_run:
        backup = main_path.with_name(
            f"{main_path.name}.bak_{time.strftime('%Y%m%d%H%M%S')}"
        )
        shutil.copy2(main_path, backup)

    old = sqlite3.connect(old_path)
    new = sqlite3.connect(main_path)
    moved: dict[str, int] = {}
    try:
        for table in _INTEL_TABLES:
            src_cols = _columns(old, table)
            dst_cols = _columns(new, table)
            cols = [c for c in src_cols if c in set(dst_cols)]
            if not cols:
                moved[table] = 0
                continue
            placeholders = ", ".join("?" for _ in cols)
            col_sql = ", ".join(cols)
            select_sql = f"SELECT {col_sql} FROM {table}"
            rows: list[Any] = old.execute(select_sql).fetchall()
            if not dry_run and rows:
                insert_sql = (
                    f"INSERT OR IGNORE INTO {table} ({col_sql}) VALUES ({placeholders})"
                )
                new.executemany(insert_sql, rows)
            moved[table] = len(rows)
        if not dry_run:
            new.commit()
    finally:
        old.close()
        new.close()
    return moved


def main() -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="合并旧 astra_intel.db 到主库")
    parser.add_argument("--dry-run", action="store_true", help="只统计行数，不写入主库")
    args = parser.parse_args()
    result = migrate(dry_run=args.dry_run)
    for table, count in result.items():
        print(f"{table}: {count} rows")
    if args.dry_run:
        print("dry-run 完成，未修改主库")
    else:
        print("迁移完成（旧库文件仍保留，请确认后手动删除）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
