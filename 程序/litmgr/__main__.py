"""PaperDesk 程序入口：在项目根目录执行 `python -m 程序.litmgr`。

【作用】启动应用：创建 QApplication，使用项目根目录下的“文献库”，
    装配 AppContext，自动备份，打开主窗口，进入事件循环；退出时关闭数据库。
【依赖】core.config；services.app_context；ui.window_manager / ui.utils。
【职责】处理库锁、启动失败提示和退出时的资源清理。
"""

from __future__ import annotations

import argparse
import importlib
import logging
import sys
from contextlib import ExitStack
from pathlib import Path

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_NAME, __version__
from .core.config import AppConfig, config_dir, library_dir
from .services.app_context import AppContext
from .ui.app_icon import configure_app_icon
from .ui.utils import apply_app_style
from .ui.window_manager import WindowManager


def _setup_logging() -> None:
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    handlers = [logging.FileHandler(d / "litmgr.log", encoding="utf-8")]
    if sys.stderr is not None:  # 双击启动使用 pythonw，没有控制台输出流
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers)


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
    viewer = sys.modules.get(f"{__package__}.ui.md_viewer")
    if viewer is not None:  # 用户快速退出时，阅读引擎可能尚未加载
        viewer.release_prewarm()


def main(argv: list[str] | None = None) -> int:
    """启动 PaperDesk，按窗口、数据库和库锁的生命周期依次释放资源。"""
    parser = argparse.ArgumentParser(prog="PaperDesk", description=APP_NAME)
    parser.add_argument("--library", type=Path, help="兼容旧启动命令，仅接受本项目的文献库目录")
    args = parser.parse_args(argv)
    library = library_dir()
    if args.library is not None and args.library.resolve() != library.resolve():
        parser.error(f"PaperDesk 使用项目专用文献库：{library}")

    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    configure_app_icon(app)
    apply_app_style(app)

    def excepthook(exc_type, exc, tb) -> None:
        logging.error("未捕获异常", exc_info=(exc_type, exc, tb))
        QMessageBox.critical(None, APP_NAME, f"发生未预期的错误：\n{exc}\n\n详情见日志：{config_dir() / 'litmgr.log'}")

    try:
        _setup_logging()
        with ExitStack() as cleanup:
            cleanup.callback(setattr, sys, "excepthook", sys.excepthook)
            sys.excepthook = excepthook
            library.mkdir(parents=True, exist_ok=True)
            lock = QLockFile(str(library / ".litmgr.lock"))
            if not lock.tryLock(200):
                if lock.error() == QLockFile.LockError.LockFailedError:
                    QMessageBox.warning(None, APP_NAME, "这个文献库已经打开了，请切换到已打开的窗口。")
                    return 0
                raise OSError(f"无法在文献库创建运行锁，请检查目录和写入权限。\n{library}")
            cleanup.callback(lock.unlock)

            config = AppConfig.load()
            ctx = AppContext(library)
            cleanup.callback(ctx.close)
            cleanup.callback(_release_prewarm)
            if config.auto_backup:
                try:
                    ctx.backup.auto_backup(keep=config.backup_keep)
                except Exception:  # 备份失败不应阻止使用
                    logging.exception("自动备份失败")

            windows = WindowManager(ctx)
            windows.open_main(config)
            QTimer.singleShot(1200, _prewarm_reader)
            return app.exec()
    except Exception as exc:
        logging.exception("PaperDesk 运行失败")
        QMessageBox.critical(None, APP_NAME, f"PaperDesk 无法继续运行。\n{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
