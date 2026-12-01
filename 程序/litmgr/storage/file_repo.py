"""论文文件仓库（paper_file 表）。

【作用】记录每篇论文关联的文件：卡片、PDF、翻译 md、附件，以及它们在文献库内的相对路径。
【职责】只管数据库记录；真正的文件复制/删除在 storage.library_fs。
【依赖】storage.database；core.models。
【被谁调用】services.paper_service / import_service。
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from ..core.models import PaperFile
from .database import Database, now_str


def _row(r) -> PaperFile:
    return PaperFile(id=r["id"], paper_id=r["paper_id"], kind=r["kind"], subtype=r["subtype"],
                     rel_path=r["rel_path"], display_name=r["display_name"],
                     sha256=r["sha256"], added_at=r["added_at"])


class FileRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    def add(self, paper_id: int, kind: str, rel_path: str, display_name: str,
            subtype: str = "", sha256: str = "") -> int:
        cur = self.db.execute(
            "INSERT INTO paper_file(paper_id,kind,subtype,rel_path,display_name,sha256,added_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (paper_id, kind, subtype, rel_path, display_name, sha256, now_str()))
        return cur.lastrowid

    def get(self, file_id: int) -> PaperFile | None:
        r = self.db.query_one("SELECT * FROM paper_file WHERE id=?", (file_id,))
        return _row(r) if r else None

    def list_kind(self, kind: str) -> list[PaperFile]:
        """按类别一次读取全库登记文件，供重建翻译索引使用。"""
        return [_row(row) for row in self.db.query(
            "SELECT * FROM paper_file WHERE kind=? ORDER BY id", (kind,))]

    def list_for_paper(self, paper_id: int, kind: str | None = None) -> list[PaperFile]:
        sql, params = "SELECT * FROM paper_file WHERE paper_id=?", [paper_id]
        if kind:
            sql += " AND kind=?"
            params.append(kind)
        return [_row(r) for r in self.db.query(sql + " ORDER BY id", params)]

    def update_subtype(self, file_id: int, subtype: str) -> None:
        self.db.execute("UPDATE paper_file SET subtype=? WHERE id=?", (subtype, file_id))

    def delete(self, file_id: int) -> None:
        self.db.execute("DELETE FROM paper_file WHERE id=?", (file_id,))

    def unreferenced(self, rel_paths: Iterable[str]) -> list[str]:
        """一次核对所有候选路径，兼容 Windows 路径大小写及早期分隔符。"""
        pending = {Path(rel): rel for rel in rel_paths}
        if pending:
            for row in self.db.conn.execute("SELECT rel_path FROM paper_file"):
                pending.pop(Path(row[0]), None)
                if not pending:
                    break
        return list(pending.values())

    def all_rel_paths(self) -> set[str]:
        """数据库里登记过的所有库内相对路径（用来找出多余文件）。"""
        return {r["rel_path"] for r in self.db.query("SELECT rel_path FROM paper_file")}
