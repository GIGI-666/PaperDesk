"""将已审阅的单论文文件夹导入指定 PaperDesk 项目自带的文献库。"""

import argparse
import json
from pathlib import Path
import sys


def package_files(folder: Path) -> list[Path]:
    """只接受技能 finalize 交付的单篇目录，避免导入多个目录或中间文件。"""
    stem = folder.name
    required = {stem + ".pdf", stem + "翻译.md", stem + "论文卡片.txt"}
    files = sorted(folder.iterdir())
    names = {path.name for path in files}
    if names not in (required, required | {stem + "补充材料.pdf"}):
        raise ValueError("目录内容与单篇成品不符")
    if not all(path.is_file() and path.stat().st_size for path in files):
        raise ValueError("成品文件缺失或为空")
    return files


def import_bundle(project: Path, folder: Path) -> dict:
    """遵守桌面程序的同库锁，在事务导入后核对库内文件内容。"""
    files = package_files(folder)
    project = project.resolve()
    program = project / "程序"
    if not (program / "litmgr/services/import_service.py").is_file():
        raise ValueError("请用 --project 指定 PaperDesk 项目根目录")
    sys.path.insert(0, str(program))
    try:
        from litmgr.core.config import library_dir, project_root
    except ImportError as exc:
        raise ValueError("所选项目缺少 PaperDesk 独立文献库配置，请核对 --project") from exc
    if project_root().resolve() != project:
        raise ValueError("当前加载的程序与所选 PaperDesk 项目不一致")
    library = library_dir()
    if not (library / "db/litmgr.db").is_file():
        raise ValueError(f"请先启动 PaperDesk 初始化项目文献库：{library}")

    from PySide6.QtCore import QLockFile
    from litmgr.core.models import SUBTYPE_MAIN, SUBTYPE_SUPPLEMENT
    from litmgr.services.app_context import AppContext
    from litmgr.services.import_service import LabelDecision
    from litmgr.storage.library_fs import sha256_of

    lock = QLockFile(str(library / ".litmgr.lock"))
    if not lock.tryLock(200):
        if lock.error() != QLockFile.LockFailedError:
            raise RuntimeError(f"无法创建文献库写入锁，请检查目录权限：{library}")
        raise RuntimeError(f"无法取得文献库锁，请使用该库已打开的导入向导：{library}")
    try:
        ctx = AppContext(library)
        try:
            plan = ctx.imports.build_plan(files)
            if len(plan.items) != 1:
                raise ValueError("文件未配对为一篇论文")
            item = plan.items[0]
            if not item.parsed or not item.parsed.entries or item.group.fuzzy:
                raise ValueError("无法准确配对或解析卡片")
            group = item.group
            # 成品目录的名称已核对，即使论文标题本身以“附录”结尾也能识别正文。
            for pdf in group.pdfs:
                pdf.subtype = SUBTYPE_MAIN if pdf.path.name == folder.name + ".pdf" else SUBTYPE_SUPPLEMENT
            members = [*group.cards, *group.translations, *group.pdfs]
            if {entry.path for entry in members} != set(files):
                raise ValueError("导入预览没有包含成品目录中的全部文件")
            # 成品命名规则保证每个角色只有一份文件。
            expected = {(entry.kind, entry.subtype): sha256_of(entry.path) for entry in members}

            def verify_files(paper_id: int) -> None:
                """按文件种类和 PDF 角色核对内容，允许已有记录附带额外的个人文件。"""
                remaining = expected.copy()
                # 登记过的哈希只影响核对顺序，命中的文件仍逐一从磁盘校验。
                entries = sorted(ctx.files.list(paper_id),
                                 key=lambda f: f.sha256 != expected.get((f.kind, f.subtype)))
                for entry in entries:
                    role = (entry.kind, entry.subtype)
                    if role not in remaining:
                        continue
                    try:
                        digest = sha256_of(ctx.files.abs_path(entry))
                    except FileNotFoundError:
                        continue
                    if digest == remaining[role]:
                        del remaining[role]
                        if not remaining:
                            break
                if remaining:
                    raise ValueError(f"论文 #{paper_id} 的文件种类或内容与成品不一致")

            paper_id = item.duplicate_of
            if paper_id is None:
                if item.warnings or item.action != "import":
                    raise ValueError(f"导入预览异常：{item.warnings}")
                decisions = {label.key: LabelDecision() for label in plan.unknown}
                result = ctx.imports.execute(plan, decisions, verify_created=verify_files)
                if result.errors or len(result.created) != 1:
                    raise RuntimeError(f"导入失败：{result.errors}")
                paper_id = result.created[0]
            else:
                verify_files(paper_id)
            return {"status": "duplicate" if item.duplicate_of else "imported",
                    "library": str(library), "paper_id": paper_id, "title": item.title,
                    "verified_files": len(files),
                    "pending_labels": [] if item.duplicate_of else [u.label for u in plan.unknown]}
        finally:
            ctx.close()
    finally:
        lock.unlock()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path,
                        help="PaperDesk 项目根目录（随项目使用时自动定位，单独解压后请指定）")
    parser.add_argument("folder", type=Path, help="finalize 返回的成品文件夹")
    args = parser.parse_args()
    project = args.project
    if project is None:
        skill_parent = Path(__file__).resolve().parents[2]
        if skill_parent.name != "论文翻译技能":
            parser.error("单独使用技能时请用 --project 指定 PaperDesk 项目根目录")
        project = skill_parent.parent
    try:
        print(json.dumps(import_bundle(project, args.folder.resolve()), ensure_ascii=False))
    except (ImportError, OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
