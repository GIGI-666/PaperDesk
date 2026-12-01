"""SQLite 备份副本的准备与校验。

【职责】以只读方式复制来源，在临时库执行迁移，核对表、字段和外键。
【依赖】标准库 sqlite3、storage.database 和 core.errors。
【被谁调用】services.backup_service，用于恢复和失败回退。
【扩展点】数据库结构校验集中在 _validate_schema，备份保留策略由服务层管理。
"""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator

from ..core.errors import ValidationError
from .database import Database


def copy_snapshot(source: Path, destination: sqlite3.Connection) -> None:
    """以只读方式打开源快照，将一致的数据库内容复制到指定连接。"""
    uri = source.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as original:
        original.backup(destination)


@contextmanager
def restore_candidate(source: Path, staged: Path, current: Database) -> Iterator[Database]:
    """先在临时副本完成完整性检查与旧版迁移，调用方可再核对业务数据。"""
    try:
        with closing(sqlite3.connect(staged)) as dst:
            copy_snapshot(source, dst)
            version = dst.execute("PRAGMA user_version").fetchone()[0]
            if not 0 < version <= current.query_one("PRAGMA user_version")[0]:
                raise ValidationError("备份的数据库版本不受支持。")
            if dst.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise ValidationError("备份未通过完整性检查。")
        candidate = Database(staged, backup_dir=staged.parent / "migrations")
    except sqlite3.Error as exc:
        raise ValidationError(f"无法读取或升级备份：{exc}") from exc
    with closing(candidate):
        _validate_schema(candidate, current)
        yield candidate


def _validate_schema(candidate: Database, current: Database) -> None:
    if candidate.query("PRAGMA foreign_key_check"):
        raise ValidationError("备份中存在失效的数据库关联。")
    actual_tables = {row["name"]: row["type"] for row in candidate.query("PRAGMA table_list")}
    for table in current.query("PRAGMA table_list"):
        name = table["name"]
        if table["type"] not in ("table", "virtual") or name.startswith("sqlite_"):
            continue
        if actual_tables.get(name) != table["type"]:
            raise ValidationError(f"备份缺少文献库表或结构异常：{name}")
        for sql in ("SELECT name, type, pk, [notnull] FROM pragma_table_info(?)",
                    'SELECT "from", "table", "to", on_delete FROM pragma_foreign_key_list(?)'):
            required = {tuple(row) for row in current.query(sql, (name,))}
            actual = {tuple(row) for row in candidate.query(sql, (name,))}
            if not required <= actual:
                raise ValidationError(f"备份的字段或关联与文献库不兼容：{name}")
