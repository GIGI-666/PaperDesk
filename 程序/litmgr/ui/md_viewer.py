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

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from ..core.config import config_dir
from .markdown_cache import cached_page
from .markdown_page import KATEX_DIR, build_page, render_markdown

# 保留从阅读器模块直接导入渲染函数的既有接口。
__all__ = ["KATEX_DIR", "build_page", "render_markdown", "MarkdownViewer"]

# 用 DOM 中的 CSS 像素恢复页面位置。读取时 Qt 提供了同一比例的滚动坐标。
_JS_SET_FRAC = ("window.scrollTo(0, %r * Math.max(0, document.documentElement.scrollHeight"
                " - window.innerHeight))")

# 串行解析，避免多个译文同时争用 CPU；只有收到第一项任务才启动线程。
_RENDERER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="PaperDesk-Markdown")


class _PageResult(QObject):
    ready = Signal(int, str, str)


def _prepare_page(result: _PageResult, request: int, directory: Path, source: Path | str) -> None:
    try:
        page = cached_page(directory, source)
    except Exception as exc:
        result.ready.emit(request, "", f"无法加载翻译：{exc}")
    else:
        result.ready.emit(request, str(page), "")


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
        self._web = None
        self._zoom_factor = 1.0
        self._message = QLabel()
        self._message.setTextFormat(Qt.PlainText)
        self._message.setAlignment(Qt.AlignCenter)
        self._stack = QStackedWidget()
        self._stack.addWidget(self._message)
        lay.addWidget(self._stack, 1)
        self._dir = config_dir() / "阅读缓存"
        self._result = _PageResult()
        self._result.ready.connect(self._page_ready)
        self._request = 0
        self._future = None
        # 阅读位置：用“滚动比例(0~1)”表示，缩放后也仍然对得上
        self._pending_frac: float | None = None
        self._restore_timer = QTimer(self)
        self._restore_timer.setSingleShot(True)
        self._restore_timer.setInterval(150)
        self._restore_timer.timeout.connect(self._restore_scroll)

    @property
    def web(self):
        """首次显示译文时初始化浏览器，让窗口和 PDF 可以先显示。"""
        if self._web is None:
            from .reading_web import create_reading_view
            self._web = create_reading_view(self)
            self._stack.addWidget(self._web)
            self._web.setZoomFactor(self._zoom_factor)
            self._web.loadFinished.connect(self._on_load_finished)
        return self._web

    # ---------- 阅读状态（供“阅读历史”保存/还原） ----------
    def get_state(self) -> dict:
        frac = self._pending_frac or 0.0
        if self._pending_frac is None and self._web is not None:
            page = self._web.page()
            if not page.document_url.isEmpty() and page.url() == page.document_url:
                distance = max(1.0, page.contentsSize().height() - self._web.height())
                frac = page.scrollPosition().y() / distance
        return {"frac": max(0.0, min(1.0, frac)), "zoom": self._zoom_factor}

    def apply_state(self, state: dict) -> None:
        """还原滚动位置与字号；需在 load_text() 之前或之后紧接着调用。"""
        if not isinstance(state, dict) or not state:
            return
        try:
            zoom = float(state.get("zoom", 1.0))
            frac = float(state.get("frac", 0.0))
        except (ValueError, TypeError, OverflowError):
            return
        self._set_zoom(zoom)
        self._pending_frac = max(0.0, min(1.0, frac))
        if (self._web is not None and self._stack.currentWidget() is self._web
                and self._web.url() == self._web.page().document_url and not self._web.page().isLoading()):
            self._restore_timer.start()

    def _on_load_finished(self, ok: bool) -> None:
        page = self.web.page()
        if page.document_url.isEmpty() or page.isLoading() or page.url() != page.document_url:
            return
        if not ok:
            self.show_message("无法打开翻译缓存，请重新选择这份译文。")
        elif self._pending_frac is not None:
            self._restore_timer.start()

    def _restore_scroll(self) -> None:
        if self._pending_frac is not None:
            self.web.page().runJavaScript(_JS_SET_FRAC % self._pending_frac)
            self._pending_frac = None

    def cancel_load(self) -> None:
        """取消排队中的任务，并丢弃仍在运行的旧结果。"""
        self._request += 1
        if self._future is not None:
            self._future.cancel()
            self._future = None
        self._restore_timer.stop()
        self._pending_frac = None
        if self._web is not None:
            self._web.page().document_url = QUrl()

    def show_message(self, text: str) -> None:
        """用纯文本提示替换当前页面，忽略此前尚未结束的加载。"""
        self.cancel_load()
        self._message.setText(text)
        self._stack.setCurrentWidget(self._message)

    def load_text(self, source: str | Path) -> None:
        """显示 Markdown 文本或本地译文。文件读取和长文渲染在后台进行。"""
        initial_frac = self._pending_frac if self._request == 0 else None
        self.show_message("正在加载翻译…")
        self._pending_frac = initial_frac
        if isinstance(source, str) and len(source) <= 2048:
            _prepare_page(self._result, self._request, self._dir, source)
        else:
            self._future = _RENDERER.submit(_prepare_page, self._result, self._request,
                                            self._dir, source)

    @Slot(int, str, str)
    def _page_ready(self, request: int, path: str, error: str) -> None:
        if request != self._request:
            return
        self._future = None
        if error:
            self.show_message(error)
            return
        url = QUrl.fromLocalFile(path)
        self.web.page().document_url = url
        self._stack.setCurrentWidget(self.web)  # 隐藏的 Chromium 页面会延后首次排版。
        if self.web.url() == url and not self.web.page().isLoading():
            self._on_load_finished(True)
        else:
            self.web.setUrl(url)

    def find(self, forward: bool = True) -> None:
        if self._web is not None:
            flags = self._web.page().FindFlag
            self._web.findText(self.find_edit.text(), flags(0) if forward else flags.FindBackward)

    def zoom(self, factor: float) -> None:
        self._set_zoom(self._zoom_factor * factor)

    def _set_zoom(self, zoom: float) -> None:
        self._zoom_factor = max(0.4, min(3.0, zoom))
        if self._web is not None:
            self._web.setZoomFactor(self._zoom_factor)
