"""论文文件服务。

【作用】管理论文附带的文件（卡片 txt / PDF / 翻译 md / 附件）：复制进文献库、登记、
    设置子类型、移除、读取内容。翻译文件会同时建立全文索引，使其能被搜索。
    从 PaperService 中拆出：论文字段管理与文件管理是两件事，互不依赖对方。
【依赖】storage.file_repo / search_repo / library_fs；core.events。
【被谁调用】ui.file_panel / reader_window / main_window；services.import_service、paper_service
    （删除论文、重建索引时需要文件列表与翻译索引）。
"""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from typing import Iterable

from ..core.events import EventBus, Events
from ..core.models import KIND_TRANSLATION, PaperFile
from ..storage.file_repo import FileRepo
from ..storage.library_fs import LibraryFS
from ..storage.search_repo import SearchRepo


class FileService:
    def __init__(self, file_repo: FileRepo, search_repo: SearchRepo, fs: LibraryFS,
                 events: EventBus) -> None:
        self.files = file_repo
        self.search = search_repo
        self.fs = fs
        self.events = events

    # ---------- 读取 ----------
    def list(self, paper_id: int, kind: str | None = None) -> list[PaperFile]:
        return self.files.list_for_paper(paper_id, kind)

    def abs_path(self, f: PaperFile) -> Path:
        return self.fs.abs_path(f.rel_path)

    def read_text(self, f: PaperFile) -> str:
        return self.fs.read_text(f.rel_path)

    # ---------- 修改 ----------
    def add(self, paper_id: int, kind: str, src: Path | str, *, subtype: str = "",
            display_name: str | None = None, publish: bool = True) -> PaperFile:
        """把外部文件复制进文献库并登记。翻译文件会同时建立正文索引。"""
        src = Path(src)
        db = self.files.db
        with db.transaction():
            rel, digest = self.fs.add_file(
                paper_id, kind, src,
                on_created=lambda path: db.on_rollback(lambda: self._remove_unreferenced([path])))
            fid = self.files.add(paper_id, kind, rel, display_name or src.name, subtype, digest)
            if kind == KIND_TRANSLATION:
                self.index_translation(paper_id, fid, rel)
        if publish:
            self.events.publish(Events.FILES_CHANGED, paper_id=paper_id)
        return self.files.get(fid)

    def remove(self, file_id: int) -> None:
        f = self.files.get(file_id)
        if not f:
            return
        self.fs.abs_path(f.rel_path)
        with self.files.db.transaction():
            self.search.remove_file(file_id)
            self.files.delete(file_id)
            self.files.db.on_commit(lambda: self._remove_unreferenced([f.rel_path]))
        self.events.publish(Events.FILES_CHANGED, paper_id=f.paper_id)

    def _remove_unreferenced(self, rel_paths: Iterable[str]) -> None:
        with ExitStack() as cleanup:
            for rel_path in self.files.unreferenced(rel_paths):
                cleanup.callback(self.fs.remove_file, rel_path)

    def set_subtype(self, file_id: int, subtype: str) -> None:
        f = self.files.get(file_id)
        if f:
            self.files.update_subtype(file_id, subtype)
            self.events.publish(Events.FILES_CHANGED, paper_id=f.paper_id)

    # ---------- 索引 ----------
    def index_translation(self, paper_id: int, file_id: int, rel_path: str) -> None:
        try:
            self.search.index_file(paper_id, file_id, self.fs.read_text(rel_path))
        except OSError:
            pass  # 文件读不到时不影响其他功能

    def remove_for_paper(self, paper_id: int) -> None:
        """清除文件索引，待论文删除提交后移除其已登记、且不再共享的文件。"""
        records = self.files.list_for_paper(paper_id)
        for f in records:
            self.search.remove_file(f.id)
        self.files.db.on_commit(lambda: self._remove_unreferenced(f.rel_path for f in records))

    def reindex_translations(self, paper_id: int | None = None) -> None:
        """重建指定论文的翻译索引；全库重建时一次读取所有翻译记录。"""
        files = (self.files.list_kind(KIND_TRANSLATION) if paper_id is None else
                 self.files.list_for_paper(paper_id, KIND_TRANSLATION))
        for f in files:
            self.index_translation(f.paper_id, f.id, f.rel_path)

    # ---------- 多余文件 ----------
    def find_orphans(self) -> list[Path]:
        """找出文献库 papers/ 下“数据库里没有登记”的文件（例如恢复旧备份后遗留的文件）。"""
        known = {self.fs.abs_path(rel) for rel in self.files.all_rel_paths()}
        return [p for p, _ in self.fs.iter_library_files()
                if p not in known and p.resolve() == p]

    def delete_orphans(self, paths: list[Path]) -> int:
        """删除 find_orphans 找到的文件，并清理空目录。返回实际删除的个数。"""
        n = 0
        for p in set(paths).intersection(self.find_orphans()):
            try:
                self.fs.remove_file(p.relative_to(self.fs.root).as_posix())
                n += 1
            except OSError:
                pass
        return n
