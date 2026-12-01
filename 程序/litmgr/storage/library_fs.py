"""文献库文件夹管理。

【作用】管理“文献库”这个文件夹的目录结构，负责把外部文件复制进库、解析库内路径。
【文献库结构】
    <文献库>/
        db/litmgr.db          数据库
        papers/<paper_id>/    每篇论文一个目录
            card/ pdf/ translation/ attachments/
        backups/              数据库自动备份
    整个文件夹复制走即可完成备份/迁移（数据库里只存相对路径）。
【依赖】仅标准库；core.models（文件种类常量）、core.textutil。
【被谁调用】services.app_context（创建）、import_service / paper_service（复制、删除文件）、
    ui（取绝对路径打开文件）。
【扩展点】新增文件种类时在 KIND_DIRS 增加映射。
"""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path
from typing import Callable

from ..core.models import KIND_ATTACHMENT, KIND_CARD, KIND_PDF, KIND_TRANSLATION
from ..core.errors import ValidationError
from ..core.textutil import decode_text, safe_filename

KIND_DIRS = {
    KIND_CARD: "card",
    KIND_PDF: "pdf",
    KIND_TRANSLATION: "translation",
    KIND_ATTACHMENT: "attachments",
}


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class LibraryFS:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.db_dir = self.root / "db"
        self.papers_dir = self.root / "papers"
        self.backups_dir = self.root / "backups"
        for d in (self.db_dir, self.papers_dir, self.backups_dir):
            if d.resolve() != d:
                raise ValidationError(f"文献库子目录必须位于库内：{d}")
            d.mkdir(parents=True, exist_ok=True)

    @property
    def db_path(self) -> Path:
        return self.abs_path("db/litmgr.db")

    def abs_path(self, rel_path: str) -> Path:
        """库内相对路径 -> 绝对路径。"""
        path = self.root / rel_path
        if Path(rel_path).anchor or path.resolve() != path or not path.is_relative_to(self.root):
            raise ValidationError(f"库内路径无效：{rel_path}")
        return path

    def add_file(self, paper_id: int, kind: str, src: Path | str, *,
                 on_created: Callable[[str], None] | None = None) -> tuple[str, str]:
        """把外部文件复制进该论文目录。返回 (库内相对路径(POSIX 风格), sha256)。

        原名主干和内容哈希生成库内文件名；兼容历史八位哈希文件名。
        """
        src = Path(src)
        stem = safe_filename(src.stem, limit=40, default="file")
        target_dir = self.abs_path(f"papers/{int(paper_id)}/{KIND_DIRS[kind]}")
        target_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target_dir, suffix=".part", delete=False) as staged:
            temp = Path(staged.name)
        try:
            digest = hashlib.sha256()
            with src.open("rb") as source, temp.open("wb") as output:
                for chunk in iter(lambda: source.read(1 << 20), b""):
                    output.write(chunk)
                    digest.update(chunk)
            hexdigest = digest.hexdigest()
            suffix = src.suffix.lower()
            target = target_dir / f"{stem}_{hexdigest[:8]}{suffix}"
            self.abs_path(target.relative_to(self.root))
            existing_hash = sha256_of(target) if target.exists() else None
            if existing_hash and existing_hash != hexdigest and existing_hash[:8] == hexdigest[:8]:
                # 合法文件的八位前缀碰撞时保留原件；损坏或截断的同名副本可原地修复。
                target = target_dir / f"{stem}_{hexdigest}{suffix}"
                self.abs_path(target.relative_to(self.root))
                existing_hash = sha256_of(target) if target.exists() else None
            rel = target.relative_to(self.root).as_posix()
            if existing_hash != hexdigest:
                temp.replace(target)
            if existing_hash is None and on_created:
                on_created(rel)
            return rel, hexdigest
        finally:
            temp.unlink(missing_ok=True)
            self._prune_empty_parents(target_dir)

    def remove_file(self, rel_path: str) -> None:
        p = self.abs_path(rel_path)
        if self.papers_dir not in p.parents:
            raise ValidationError("只允许移除 papers 目录中的论文文件")
        p.unlink(missing_ok=True)
        self._prune_empty_parents(p.parent)

    def _prune_empty_parents(self, directory: Path) -> None:
        while self.papers_dir in directory.parents:
            try:
                directory.rmdir()
            except FileNotFoundError:
                pass
            except OSError:
                break
            directory = directory.parent

    def iter_library_files(self):
        """遍历 papers/ 下的所有文件，产出 (绝对路径, 库内相对路径)。"""
        for p in self.papers_dir.rglob("*"):
            if p.is_file():
                yield p, p.relative_to(self.root).as_posix()

    def read_text(self, rel_path: str) -> str:
        """读取库内文本文件（翻译 md、卡片 txt），自动处理常见编码。"""
        return decode_text(self.abs_path(rel_path).read_bytes())
