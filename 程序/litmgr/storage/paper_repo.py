"""论文与字段值仓库（paper / field_value 表）。

【作用】读写论文主记录及其各字段的值。
【职责】
    - 创建/删除论文，更新阅读状态、星级
    - 读写某篇论文的字段值（value_text + value_json）
    - 批量读取多篇论文的值（列表、对比窗口使用，避免 N+1 查询）；
      可只读取指定字段（如只要标题时不必把所有长文本都读出来）
【依赖】storage.database；core.models。
【被谁调用】services.paper_service / import_service / compare_service / search_service。
"""

from __future__ import annotations

import json
from typing import Iterable

from ..core.models import FieldValue, Paper
from .database import Database, id_batches, now_str


def _to_value(value_text: str, value_json: str | None) -> FieldValue:
    """数据库行 -> FieldValue（value_json 是 JSON 文本或 NULL）。"""
    return FieldValue(value_text, json.loads(value_json) if value_json else None)


class PaperRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ---------- 论文主记录 ----------
    def create(self) -> int:
        t = now_str()
        cur = self.db.execute(
            "INSERT INTO paper(created_at, updated_at) VALUES (?, ?)", (t, t))
        return cur.lastrowid

    def delete(self, paper_id: int) -> None:
        self.db.execute("DELETE FROM paper WHERE id = ?", (paper_id,))

    def exists(self, paper_id: int) -> bool:
        return self.db.query_one("SELECT 1 FROM paper WHERE id=?", (paper_id,)) is not None

    def count(self, include_archived: bool = False) -> int:
        sql = "SELECT COUNT(*) AS n FROM paper" + ("" if include_archived else " WHERE archived=0")
        return self.db.query_one(sql)["n"]

    def touch(self, paper_id: int) -> None:
        self.db.execute("UPDATE paper SET updated_at=? WHERE id=?", (now_str(), paper_id))

    def set_status(self, paper_id: int, status: str) -> None:
        self.db.execute("UPDATE paper SET read_status=?, updated_at=? WHERE id=?",
                        (status, now_str(), paper_id))

    def set_rating(self, paper_id: int, rating: int) -> None:
        self.db.execute("UPDATE paper SET rating=?, updated_at=? WHERE id=?",
                        (rating, now_str(), paper_id))

    def set_archived(self, paper_id: int, archived: bool) -> None:
        self.db.execute("UPDATE paper SET archived=?, updated_at=? WHERE id=?",
                        (int(archived), now_str(), paper_id))

    # ---------- 字段值 ----------
    def set_value(self, paper_id: int, field_id: int, value: FieldValue) -> None:
        self.db.execute(
            "INSERT INTO field_value(paper_id, field_id, value_text, value_json) "
            "VALUES (?,?,?,?) ON CONFLICT(paper_id, field_id) DO UPDATE SET "
            "value_text=excluded.value_text, value_json=excluded.value_json",
            (paper_id, field_id, value.text,
             None if value.json is None else json.dumps(value.json, ensure_ascii=False)),
        )

    def delete_value(self, paper_id: int, field_id: int) -> None:
        self.db.execute("DELETE FROM field_value WHERE paper_id=? AND field_id=?",
                        (paper_id, field_id))

    def get_value(self, paper_id: int, field_id: int) -> FieldValue:
        r = self.db.query_one(
            "SELECT value_text, value_json FROM field_value WHERE paper_id=? AND field_id=?",
            (paper_id, field_id))
        return _to_value(r["value_text"], r["value_json"]) if r else FieldValue()

    def values_of_field(self, field_id: int) -> list[tuple[int, FieldValue]]:
        """某字段在所有论文中的值（改字段类型时批量重解析用）。"""
        rows = self.db.query(
            "SELECT paper_id, value_text, value_json FROM field_value WHERE field_id=?",
            (field_id,))
        return [(r["paper_id"], _to_value(r["value_text"], r["value_json"])) for r in rows]

    def field_texts(self, field_ids: Iterable[int]) -> Iterable[tuple[int, int, str]]:
        """顺序读取指定字段的论文 ID、字段 ID 和原文，不装载论文或解析 JSON。"""
        for ids in id_batches(field_ids):
            if ids:
                marks = ",".join("?" * len(ids))
                rows = self.db.conn.execute(
                    f"SELECT paper_id, field_id, value_text FROM field_value WHERE field_id IN ({marks}) "
                    "ORDER BY paper_id, field_id", ids)
                for pid, fid, text in rows:
                    yield pid, fid, text

    # ---------- 批量读取 ----------
    def load_papers(self, paper_ids: Iterable[int] | None = None,
                    field_ids: Iterable[int] | None = None, *, include_archived: bool = True,
                    read_status: str | None = None, min_rating: int = 0) -> list[Paper]:
        """按库内条件读取论文及所需字段，指定 ID 时保留原顺序与重复项。"""
        order = None if paper_ids is None else list(paper_ids)
        if order == []:
            return []
        conditions, args = [], []
        if not include_archived:
            conditions.append("p.archived=0")
        if read_status:
            conditions.append("p.read_status=?")
            args.append(read_status)
        if min_rating:
            conditions.append("p.rating>=?")
            args.append(min_rating)
        papers: dict[int, Paper] = {}
        for ids in id_batches(order):
            where = conditions.copy()
            params = args.copy()
            if ids is not None:
                where.append(f"p.id IN ({','.join('?' * len(ids))})")
                params.extend(ids)
            sql = "SELECT p.id, p.created_at, p.updated_at, p.read_status, p.rating, p.archived FROM paper p"
            if where:
                sql += " WHERE " + " AND ".join(where)
            for pid, created, updated, status, rating, archived in self.db.conn.execute(sql + " ORDER BY p.id", params):
                papers[pid] = Paper(pid, created, updated, status, rating, bool(archived))
        if not papers:
            return []

        # 列表全量加载顺序读所需字段；小范围检索只读命中行，避免反复解码同一条论文元数据。
        restrict_ids = order is not None or read_status or min_rating
        field_groups = list(id_batches(field_ids))
        for ids in id_batches(papers if restrict_ids else None):
            for fields in field_groups:
                if fields == []:
                    continue
                where, params = [], []
                if ids is not None:
                    where.append(f"paper_id IN ({','.join('?' * len(ids))})")
                    params.extend(ids)
                if fields is not None:
                    where.append(f"field_id IN ({','.join('?' * len(fields))})")
                    params.extend(fields)
                sql = "SELECT paper_id, field_id, value_text, value_json FROM field_value"
                if where:
                    sql += " WHERE " + " AND ".join(where)
                for pid, fid, text, encoded in self.db.conn.execute(sql, params):
                    paper = papers.get(pid)
                    if paper is not None:
                        paper.values[fid] = _to_value(text, encoded)
        return list(papers.values()) if order is None else [papers[i] for i in order if i in papers]
