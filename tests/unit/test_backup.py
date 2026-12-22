"""数据库备份与恢复测试。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from astra_trade.backend.infra.db.backup import backup_database, restore_database


def test_backup_and_restore(tmp_path: Path) -> None:
    """验证在线备份与恢复保留数据。"""
    source = tmp_path / "source.db"
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE demo (id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO demo (value) VALUES ('hello')")
        connection.commit()

    backup = backup_database(source, tmp_path / "backup.db")
    assert backup.exists()

    with sqlite3.connect(source) as connection:
        connection.execute("DELETE FROM demo")
        connection.commit()

    target = tmp_path / "restored.db"
    restore_database(backup, target)
    with sqlite3.connect(target) as connection:
        value = connection.execute("SELECT value FROM demo").fetchone()[0]
    assert value == "hello"


def test_restore_refuses_overwrite(tmp_path: Path) -> None:
    """验证默认不允许覆盖现有数据库。"""
    source = tmp_path / "source.db"
    source.write_bytes(b"")
    target = tmp_path / "target.db"
    target.write_bytes(b"")
    try:
        restore_database(source, target)
    except FileExistsError:
        pass
    else:  # pragma: no cover
        raise AssertionError("应拒绝覆盖现有数据库")
