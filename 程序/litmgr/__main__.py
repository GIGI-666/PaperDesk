"""PaperDesk 程序入口：在项目根目录执行 `python -m 程序.litmgr`。

【作用】启动应用：创建 QApplication，使用项目根目录下的“文献库”，
    装配 AppContext，自动备份，打开主窗口，进入事件循环；退出时关闭数据库。
【依赖】core.config；services.app_context；ui.window_manager / ui.utils。
【扩展点】插件加载：在 main() 里 ctx 创建之后、主窗口打开之前调用插件的 register(ctx, windows)。
"""

from __future__ import annotations

import argparse
import importlib
import logging
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_NAME
from .core.config import AppConfig, config_dir, library_dir
from .services.app_context import AppContext
from .ui.app_icon import configure_app_icon
from .ui.utils import apply_app_style
from .ui.window_manager import WindowManager


def _setup_logging() -> None:
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(d / "litmgr.log", encoding="utf-8"),
                  logging.StreamHandler(sys.stderr)])


def _prewarm_reader() -> None:
    """预热阅读器第一步：提前导入阅读窗口模块（含 QtWebEngine、markdown 库）。失败无影响。

    分两步、间隔一秒做，避免一次性占用界面线程太久；第一次点“阅读”就不用再等这些初始化。
    """
    try:
        importlib.import_module(".ui.reader_window", __package__)   # 只为触发导入
        QTimer.singleShot(1000, _prewarm_engine)
    except Exception:  # noqa: BLE001
        logging.exception("预热阅读器失败（不影响使用）")


def _prewarm_engine() -> None:
    """预热阅读器第二步：启动 QtWebEngine 的浏览器进程。"""
    try:
        from .ui.md_viewer import prewarm
        prewarm()
    except Exception:  # noqa: BLE001
        logging.exception("预热 WebEngine 失败（不影响使用）")


def _release_prewarm() -> None:
    try:
        from .ui.md_viewer import release_prewarm
        release_prewarm()
    except Exception:  # noqa: BLE001
        logging.exception("释放预热资源失败")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="PaperDesk", description=APP_NAME)
    parser.add_argument("--library", type=Path, help="兼容旧启动命令，仅接受本项目的文献库目录")
    args = parser.parse_args(argv)
    library = library_dir()
    if args.library is not None and args.library.resolve() != library.resolve():
        parser.error(f"PaperDesk 使用项目专用文献库：{library}")

    _setup_logging()
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    configure_app_icon(app)
    apply_app_style(app)

    def excepthook(exc_type, exc, tb) -> None:
        logging.error("未捕获异常\n%s", "".join(traceback.format_exception(exc_type, exc, tb)))
        QMessageBox.critical(None, APP_NAME, f"发生未预期的错误：\n{exc}\n\n详情见日志：{config_dir() / 'litmgr.log'}")

    sys.excepthook = excepthook

    library.mkdir(parents=True, exist_ok=True)

    # 单实例保护：同一个文献库同时只允许一个程序打开（各程序的界面不会互相同步，容易混乱）。
    # 程序异常退出遗留的锁文件，QLockFile 会自动判断为失效并接管。
    lock = QLockFile(str(library / ".litmgr.lock"))
    if not lock.tryLock(200):
        QMessageBox.warning(None, APP_NAME, "这个文献库已经在另一个窗口中打开了。\n请切换到已打开的程序窗口。")
        return 0

    config = AppConfig.load()
    ctx = AppContext(library)
    try:
        if config.auto_backup:
            ctx.backup.auto_backup(keep=config.backup_keep)
    except Exception:  # noqa: BLE001 - 备份失败不应阻止使用
        logging.exception("自动备份失败")

    windows = WindowManager(ctx)
    windows.open_main(config)
    QTimer.singleShot(1200, _prewarm_reader)   # 主窗口出来后，空闲时提前准备好阅读器所需的组件
    code = app.exec()
    _release_prewarm()
    ctx.close()
    lock.unlock()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
