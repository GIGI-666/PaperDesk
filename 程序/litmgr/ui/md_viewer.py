"""Markdown 查看器（支持表格与 LaTeX 公式）。

【作用】显示翻译 md：标题、段落、表格、代码块、行内公式 `$...$` 与块级公式 `$$...$$`。
【实现】
    - markdown-it-py 把 md 转成 HTML（含 dollarmath 插件识别公式）
    - 写入临时 HTML 文件，用 QtWebEngine 加载；公式由本地 KaTeX（assets/katex）渲染，完全离线
    - 内置页内查找、字号缩放
    - 用临时文件而不是 setHtml，避免大文档超过 setHtml 的 2MB 限制
【依赖】PySide6.QtWebEngineWidgets；ui.markdown_page 负责生成阅读页。
【被谁调用】ui.reader_window。
"""

from __future__ import annotations

import hashlib
import html
from pathlib import Path

import shiboken6
from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ..core.config import config_dir
from .markdown_page import KATEX_DIR, build_page, render_markdown
from .utils import open_url

# 保留从阅读器模块直接导入渲染函数的既有接口。
__all__ = ["KATEX_DIR", "build_page", "render_markdown", "MarkdownViewer", "prewarm", "release_prewarm"]

# 用 DOM 中的 CSS 像素恢复页面位置。读取时 Qt 提供了同一比例的滚动坐标。
_JS_SET_FRAC = ("window.scrollTo(0, %r * Math.max(0, document.documentElement.scrollHeight"
                " - window.innerHeight))")

_CACHE_PREFIX = "page_"
_CACHE_VERSION = "v2|"      # 页面模板/渲染方式变化时改动，使旧缓存自动失效
_CACHE_KEEP = 40            # 最多保留多少个缓存页面


def _prune_cache(directory: Path) -> None:
    """清理缓存目录：只保留最近使用的若干页面，并顺手删掉旧版本留下的临时文件。"""
    try:
        pages = sorted(directory.glob(f"{_CACHE_PREFIX}*.html"), key=lambda p: p.stat().st_mtime,
                       reverse=True)
        for old in pages[_CACHE_KEEP:]:
            old.unlink(missing_ok=True)
        for legacy in directory.glob("view_*.html"):
            legacy.unlink(missing_ok=True)
    except OSError:
        pass   # 清理失败不影响阅读


_warm_page: QWebEnginePage | None = None


def prewarm() -> None:
    """提前启动 QtWebEngine（浏览器进程、默认配置），让第一次打开阅读窗口不用再等。

    程序启动、主窗口显示后空闲时调用一次；退出前调用 release_prewarm()。
    """
    global _warm_page
    if _warm_page is None:
        _warm_page = QWebEnginePage()
        _warm_page.setHtml("<html></html>")


def release_prewarm() -> None:
    """释放预热用的页面（必须在 QApplication 结束前，否则 WebEngine 会报告资源未释放）。"""
    global _warm_page
    if _warm_page is not None:
        shiboken6.delete(_warm_page)
        _warm_page = None


class _ReadingPage(QWebEnginePage):
    """允许阅读当前生成的页面，读者主动点击的网页链接交给系统浏览器。"""

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.document_url = QUrl()

    def acceptNavigationRequest(self, url, kind, is_main_frame) -> bool:
        if not is_main_frame:
            return False
        if self.document_url.isEmpty():
            return url.scheme() == "data"
        if url.isLocalFile() and url.toLocalFile() == self.document_url.toLocalFile():
            return True
        if kind == QWebEnginePage.NavigationTypeLinkClicked and url.scheme() in ("https", "http"):
            open_url(url.toString())
        return False


class MarkdownViewer(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("在翻译中查找（回车下一个）")
        self.find_edit.setMaximumWidth(260)
        self.find_edit.returnPressed.connect(lambda: self.find(True))
        prev_b, next_b = QPushButton("↑"), QPushButton("↓")
        prev_b.clicked.connect(lambda: self.find(False))
        next_b.clicked.connect(lambda: self.find(True))
        zin, zout = QPushButton("A＋"), QPushButton("A－")
        zin.clicked.connect(lambda: self.zoom(1.1))
        zout.clicked.connect(lambda: self.zoom(1 / 1.1))
        for w in (QLabel("翻译："), self.find_edit, prev_b, next_b, zout, zin):
            bar.addWidget(w)
        bar.addStretch(1)
        lay.addLayout(bar)
        self.web = QWebEngineView()
        self.web.setPage(_ReadingPage(self.web))
        lay.addWidget(self.web, 1)
        self._dir = config_dir() / "阅读缓存"
        self._dir.mkdir(parents=True, exist_ok=True)
        _prune_cache(self._dir)
        # 阅读位置：用“滚动比例(0~1)”表示，缩放后也仍然对得上
        self._pending_frac: float | None = None
        self._restore_timer = QTimer(self)
        self._restore_timer.setSingleShot(True)
        self._restore_timer.setInterval(150)
        self._restore_timer.timeout.connect(self._restore_scroll)
        self.web.loadFinished.connect(self._on_load_finished)

    # ---------- 阅读状态（供“阅读历史”保存/还原） ----------
    def get_state(self) -> dict:
        page = self.web.page()
        distance = max(1.0, page.contentsSize().height() - self.web.height())
        frac = self._pending_frac
        if frac is None:
            frac = page.scrollPosition().y() / distance if page.url() == page.document_url else 0.0
        return {"frac": max(0.0, min(1.0, frac)), "zoom": self.web.zoomFactor()}

    def apply_state(self, state: dict) -> None:
        """还原滚动位置与字号；需在 load_text() 之前或之后紧接着调用。"""
        if not isinstance(state, dict) or not state:
            return
        try:
            zoom = float(state.get("zoom", 1.0))
            frac = float(state.get("frac", 0.0))
        except (ValueError, TypeError, OverflowError):
            return
        self.web.setZoomFactor(max(0.4, min(3.0, zoom)))
        self._pending_frac = max(0.0, min(1.0, frac))
        if self.web.page().document_url.isValid() and not self.web.page().isLoading():
            self._restore_timer.start()

    def _on_load_finished(self, ok: bool) -> None:
        if ok and self._pending_frac is not None:
            # 等公式及本地字体排版完成，再按比例恢复滚动位置。
            self._restore_timer.start()

    def _restore_scroll(self) -> None:
        if self._pending_frac is not None:
            self.web.page().runJavaScript(_JS_SET_FRAC % self._pending_frac)
            self._pending_frac = None

    def load_text(self, text: str) -> None:
        """显示一段 markdown 文本。"""
        # 页面按“内容哈希”缓存：同一份翻译再次打开（如从最近阅读还原）直接复用，跳过耗时的渲染；
        # 文件名由内容决定，也就不会出现加载时被覆盖的问题
        # （KaTeX 的路径也计入：程序文件夹挪动后，页面里写死的资源路径会变，旧缓存要失效）
        key = hashlib.sha1(
            f"{_CACHE_VERSION}{KATEX_DIR}|{text}".encode("utf-8", "surrogatepass")).hexdigest()
        f = self._dir / f"{_CACHE_PREFIX}{key}.html"
        if not f.exists():
            f.write_text(build_page(text), encoding="utf-8")
            _prune_cache(self._dir)
        else:
            f.touch()    # 刷新“最近使用”时间，清理时优先保留
        url = QUrl.fromLocalFile(str(f))
        page = self.web.page()
        if not page.document_url.isEmpty() and page.document_url != url:
            self._restore_timer.stop()
            self._pending_frac = None
        page.document_url = url
        self.web.setUrl(url)

    def show_message(self, text: str) -> None:
        self._restore_timer.stop()
        self._pending_frac = None
        self.web.page().document_url = QUrl()
        self.web.setHtml(f"<body style='font-family:sans-serif;color:#777;padding:30px'>"
                         f"{html.escape(text)}</body>")

    def find(self, forward: bool = True) -> None:
        text = self.find_edit.text()
        flags = QWebEnginePage.FindFlag(0) if forward else QWebEnginePage.FindFlag.FindBackward
        self.web.findText(text, flags)

    def zoom(self, factor: float) -> None:
        self.web.setZoomFactor(max(0.4, min(3.0, self.web.zoomFactor() * factor)))
