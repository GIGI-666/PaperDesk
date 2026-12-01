"""备份服务。

【作用】保护数据库：手动/自动备份、列出备份、从备份恢复。
【说明】文献库里的 PDF/翻译等文件本来就是普通文件，整个文献库文件夹复制即可备份；
    这里负责的是 SQLite 数据库（字段值、标签、笔记等）的一致性快照。
    使用 sqlite3 的 backup API，即使数据库正在使用也能得到一致的备份。
【机制】
    - 备份文件：<文献库>/backups/litmgr_YYYYmmdd_HHMMSS.微秒.db
    - 自动备份：启动时若最近一次备份超过 min_hours 小时则备份，并只保留最近 keep 份
    - 恢复：把备份内容写回当前数据库（不替换文件，因此无需重启），随后重建全文索引
【依赖】storage.database / library_fs；services.paper_service（重建索引）。
【被谁调用】services.app_context（启动时自动备份）；ui.backup_dialog。
"""

from __future__ import annotations

import re
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from ..core.errors import NotFoundError, ValidationError
from ..core.events import EventBus, Events
from ..storage.backup_store import copy_snapshot, restore_candidate
from ..storage.database import Database
from ..storage.file_repo import FileRepo
from ..storage.library_fs import LibraryFS
from .paper_service import PaperService


_AUTO_NAME = re.compile(r"litmgr_\d{8}_\d{6}(?:\.\d{6})?\.db")


class BackupService:
    def __init__(self, db: Database, fs: LibraryFS, papers: PaperService,
                 events: EventBus) -> None:
        self.db = db
        self.fs = fs
        self.papers = papers
        self.events = events

    @property
    def directory(self) -> Path:
        """返回当前文献库的备份目录，供界面打开。"""
        return self.fs.backups_dir

    def list_backups(self) -> list[Path]:
        return sorted(self.directory.glob("litmgr_*.db"), reverse=True)

    def backup_now(self, label: str = "") -> Path:
        if self.db.conn.in_transaction:
            raise ValidationError("请等待当前数据库操作结束，再创建备份。")
        if re.search(r'[\\/:*?"<>|\x00-\x1f]', label):
            raise ValidationError("备份标签含有不能用于文件名的字符")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S.%f")
        name = f"litmgr_{stamp}{('_' + label) if label else ''}.db"
        path = self.fs.backups_dir / name
        with tempfile.TemporaryDirectory(prefix=".backup-", dir=self.fs.backups_dir) as temp:
            staged = Path(temp) / "backup.db"
            with closing(sqlite3.connect(staged)) as dst:
                self.db.conn.backup(dst)
            # 同一文件系统内改名，失败时列表不会出现半成品。在 Windows 上目标存在时拒绝改名。
            if path.exists():
                raise ValidationError("备份文件已存在，请重试。")
            staged.rename(path)
        return path

    def auto_backup(self, keep: int = 10, min_hours: float = 12) -> Path | None:
        """启动时调用：距上次备份足够久才备份；超出 keep 份的旧备份会被清理。"""
        backups = self.list_backups()
        if backups and (time.time() - backups[0].stat().st_mtime) < min_hours * 3600:
            return None
        if not backups and self.papers.count(include_archived=True) == 0:
            return None   # 空库不必备份
        path = self.backup_now()
        # 只清理纯时间戳命名的自动备份；带标签的（手动、恢复前、迁移前快照）一律保留
        autos = [b for b in self.list_backups() if _AUTO_NAME.fullmatch(b.name)]
        for old in autos[max(1, keep):]:
            old.unlink(missing_ok=True)
        return path

    def restore(self, backup_path: Path) -> None:
        """从备份恢复。恢复前会先自动为当前状态做一次备份，防止误操作。"""
        if self.db.conn.in_transaction:
            raise ValidationError("请等待当前数据库操作结束，再恢复备份。")
        backup_path = Path(backup_path)
        if not backup_path.exists():
            raise NotFoundError("备份文件不存在")
        if backup_path.samefile(self.fs.db_path):
            raise ValidationError("请选择备份文件。")
        with tempfile.TemporaryDirectory(prefix=".restore-", dir=self.fs.backups_dir) as temp:
            staged = Path(temp) / "candidate.db"
            migration_backups = staged.parent / "migrations"
            with restore_candidate(backup_path, staged, self.db) as candidate:
                for rel_path in FileRepo(candidate).all_rel_paths():
                    if self.fs.papers_dir not in self.fs.abs_path(rel_path).parents:
                        raise ValidationError("备份包含不在 papers 目录中的文件记录")
                previous = self.backup_now("restore_before")
                for checkpoint in migration_backups.glob("*.db"):
                    target = self.fs.backups_dir / checkpoint.name
                    if target.exists():
                        raise ValidationError("迁移前备份文件已存在，请重试。")
                    checkpoint.rename(target)
                try:
                    candidate.conn.backup(self.db.conn)
                    self.db.after_replace()
                    self.papers.reindex_all()
                except BaseException:
                    copy_snapshot(previous, self.db.conn)
                    self.db.after_replace()
                    raise
        self.events.publish(Events.FIELDS_CHANGED)
        self.events.publish(Events.LIBRARY_CHANGED)
