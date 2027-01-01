"""SQLite 备份与恢复。

备份使用 sqlite3 在线备份 API，能在 WAL 模式下生成一致快照。
恢复前应先停止后台服务及其模块运行时。
"""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from astra_trade.common.config import get_settings
from astra_trade.common.utils.time import utc_now_ms


def backup_database(source: Path, destination: Path) -> Path:
    """把数据库在线备份到目标文件。

    Args:
        source: 源数据库路径。
        destination: 目标文件；目录会自动创建，已存在文件会被覆盖。

    Returns:
        备份文件路径。

    Raises:
        FileNotFoundError: 源数据库不存在。
    """
    if not source.exists():
        raise FileNotFoundError(f"数据库不存在: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()
    with (
        sqlite3.connect(str(source)) as source_connection,
        sqlite3.connect(str(destination)) as target_connection,
    ):
        source_connection.backup(target_connection)
    return destination


def restore_database(backup: Path, target: Path, *, overwrite: bool = False) -> Path:
    """从备份文件恢复数据库。

    恢复前必须停止后台服务与全部模块运行时。

    Args:
        backup: 备份文件。
        target: 目标数据库。
        overwrite: 目标存在时是否覆盖。

    Returns:
        目标数据库路径。

    Raises:
        FileNotFoundError: 备份文件不存在。
        FileExistsError: 目标存在且未允许覆盖。
    """
    if not backup.exists():
        raise FileNotFoundError(f"备份文件不存在: {backup}")
    if target.exists() and not overwrite:
        raise FileExistsError(f"目标数据库已存在: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with (
        sqlite3.connect(str(backup)) as backup_connection,
        sqlite3.connect(str(target)) as target_connection,
    ):
        backup_connection.backup(target_connection)
    return target


async def backup_default() -> Path:
    """备份默认数据库到 ``data/backups/``。"""
    settings = get_settings()
    timestamp = utc_now_ms()
    destination = settings.data_dir / "backups" / f"astra_trade_{timestamp}.db"
    return await asyncio.to_thread(backup_database, settings.database_path, destination)


def database_status() -> dict[str, object]:
    """返回数据库文件与 WAL 状态。"""
    settings = get_settings()
    path = settings.database_path
    wal = path.with_suffix(path.suffix + "-wal")
    return {
        "path": str(path),
        "exists": path.exists(),
        "size": path.stat().st_size if path.exists() else 0,
        "wal_exists": wal.exists(),
        "wal_size": wal.stat().st_size if wal.exists() else 0,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """命令行入口：备份或恢复数据库。"""
    parser = argparse.ArgumentParser(prog="astra-backup", description="SQLite 备份/恢复")
    parser.add_argument("--backup", action="store_true", help="备份默认数据库")
    parser.add_argument("--restore", type=Path, help="从指定文件恢复数据库")
    parser.add_argument("--output", type=Path, help="备份输出路径")
    parser.add_argument("--status", action="store_true", help="显示数据库状态")
    parser.add_argument("--force", action="store_true", help="恢复时覆盖现有数据库")
    args = parser.parse_args(argv)
    settings = get_settings()

    if args.status:
        sys.stdout.write(f"{database_status()}\n")
        return 0
    if args.restore is not None:
        restore_database(args.restore, settings.database_path, overwrite=args.force)
        sys.stdout.write(f"已恢复: {settings.database_path}\n")
        return 0
    destination = args.output or (settings.data_dir / "backups" / f"astra_trade_{utc_now_ms()}.db")
    backup_database(settings.database_path, destination)
    sys.stdout.write(f"已备份: {destination}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "backup_database",
    "backup_default",
    "database_status",
    "main",
    "restore_database",
]
