"""SQLite 连接与迁移管理。

【作用】封装数据库连接，并在打开时自动执行迁移脚本（migrations/*.sql），
    让数据库结构可以随版本平滑升级而不丢用户数据。
【职责】
    - 打开数据库（WAL、外键）
    - 提供 query / execute / transaction 等简洁接口，供各仓库使用
      （单条 execute 在最外层会立即提交；批量操作请包在 transaction() 里，快得多）
    - 按 PRAGMA user_version 顺序执行尚未执行的迁移（原子执行，升级前自动备份）
【依赖】标准库 sqlite3；core.errors。
【被谁调用】所有 storage.*_repo；services.app_context 创建它。
【扩展点】要改表结构：新增 migrations/NNNN_说明.sql（NNNN 递增），不要修改旧迁移。
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import ExitStack, contextmanager, nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_MIGRATION_RE = re.compile(r"^(\d{4})_.*\.sql$")
ID_BATCH_SIZE = 400


def now_str() -> str:
    """统一的时间戳格式（本地时间，到秒）。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def id_batches(ids: Iterable[int] | None) -> Iterator[list[int] | None]:
    """将 ID 条件分批绑定；两组条件同用时仍低于 SQLite 的 999 参数兼容下限。"""
    if ids is None:
        yield None
        return
    unique = list(dict.fromkeys(ids))
    if not unique:
        yield []
    for start in range(0, len(unique), ID_BATCH_SIZE):
        yield unique[start:start + ID_BATCH_SIZE]


class Database:
    """对 sqlite3 连接的薄封装。GUI 单线程使用。"""

    def __init__(self, path: Path | str, backup_dir: Path | str | None = None) -> None:
        """backup_dir：升级数据库结构前，把旧库快照存到这里（None 则不备份）。"""
        self.path = str(path)
        self.backup_dir = Path(backup_dir) if backup_dir else None
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._depth = 0
        self._committed: list[Callable[[], None]] = []
        self._rolled_back: list[Callable[[], None]] = []
        try:
            self._configure()
            self.migrate()
        except BaseException:
            self.conn.close()
            raise

    def _configure(self) -> None:
        """连接级设置。整库被替换（如恢复备份）后也要重新执行。"""
        self.conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
            # WAL 模式下 NORMAL 仍能保证数据库不损坏，只是极端断电时可能丢最后几次提交，
            # 换来写入速度大幅提升
            self.conn.execute("PRAGMA synchronous = NORMAL")
        self.conn.execute("PRAGMA cache_size = -32000")      # 页缓存约 32MB（默认仅约 2MB）
        self.conn.execute("PRAGMA temp_store = MEMORY")      # 排序/临时表放内存

    def after_replace(self) -> None:
        """整库内容被替换后调用（恢复备份）：重设连接参数，并把旧结构的库升级到当前版本。"""
        self._configure()
        self.migrate()

    # ---------- 迁移 ----------
    def migrate(self) -> None:
        """执行所有版本号大于当前 user_version 的迁移脚本。

        每个迁移脚本与“版本号更新”放在同一个事务里：要么整个迁移成功，要么完全不生效。
        升级一个已有数据的库之前，会先自动做一份快照备份。
        """
        current = self.conn.execute("PRAGMA user_version").fetchone()[0]
        scripts = sorted(
            (int(m.group(1)), p)
            for p in MIGRATIONS_DIR.glob("*.sql")
            if (m := _MIGRATION_RE.match(p.name))
        )
        pending = [(v, p) for v, p in scripts if v > current]
        if current > max((v for v, _ in scripts), default=0):
            raise ValueError(f"当前程序无法打开版本为 {current} 的新数据库")
        if not pending:
            return
        if current > 0:
            self._snapshot_before_migrate(current)
        for version, script in pending:
            sql = (f"BEGIN;\n{script.read_text(encoding='utf-8')}\n"
                   f"PRAGMA user_version = {version};\nCOMMIT;")
            try:
                self.conn.executescript(sql)
            except Exception:
                if self.conn.in_transaction:
                    self.conn.rollback()
                raise

    def _snapshot_before_migrate(self, from_version: int) -> None:
        """升级前备份：升级出问题时可以从这份快照恢复。"""
        if self.backup_dir is None or self.path == ":memory:":
            return
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S.%f")
        target = self.backup_dir / f"litmgr_{stamp}_premigrate_v{from_version}.db"
        self.conn.commit()
        dst = sqlite3.connect(target)
        try:
            self.conn.backup(dst)
        finally:
            dst.close()

    # ---------- 查询接口 ----------
    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, tuple(params)).fetchall()

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, tuple(params)).fetchone()

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self.conn if self._depth == 0 else nullcontext():
            return self.conn.execute(sql, tuple(params))

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self.conn if self._depth == 0 else nullcontext():
            self.conn.executemany(sql, rows)

    def on_commit(self, callback: Callable[[], None]) -> None:
        """最外层提交后再执行文件删除；当前没有事务时立即执行。"""
        if self._depth:
            self._committed.append(callback)
        else:
            callback()

    def on_rollback(self, callback: Callable[[], None]) -> None:
        """当前操作被撤销时清理本次新建的文件。"""
        if self._depth:
            self._rolled_back.append(callback)

    @staticmethod
    def _finish_callbacks(callbacks: Iterable[Callable[[], None]]) -> None:
        """按栈顺序清理。某个附件清理失败时仍尝试其余回调，并向调用方报告错误。"""
        with ExitStack() as stack:
            for callback in callbacks:
                stack.callback(callback)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """使用保存点隔离嵌套操作，最外层提交后执行配套的文件操作。"""
        name = f"paperdesk_{self._depth}"
        commit_start, rollback_start = len(self._committed), len(self._rolled_back)
        self.conn.execute(f"SAVEPOINT {name}")
        self._depth += 1
        try:
            yield
            self.conn.execute(f"RELEASE {name}")
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute(f"ROLLBACK TO {name}")
                self.conn.execute(f"RELEASE {name}")
            callbacks = self._rolled_back[rollback_start:]
            del self._rolled_back[rollback_start:]
            del self._committed[commit_start:]
            self._finish_callbacks(callbacks)
            raise
        finally:
            self._depth -= 1
        if self._depth == 0:
            callbacks, self._committed = self._committed, []
            self._rolled_back.clear()
            self._finish_callbacks(reversed(callbacks))

    def close(self) -> None:
        try:
            self.conn.commit()
        finally:
            self.conn.close()
