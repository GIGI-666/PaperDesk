"""内置 PDF 查看器。

【作用】在窗口内查看 PDF：翻页/跳页、缩放（适应宽度/整页/自定义）、全文搜索并在结果间跳转。
【实现】基于 Qt 自带的 QtPdf（QPdfDocument + QPdfView + QPdfSearchModel），无需额外依赖、完全离线。
【依赖】PySide6.QtPdf / QtPdfWidgets。
【被谁调用】ui.reader_window。
"""

from __future__ import annotations

from math import isfinite

from PySide6.QtCore import QModelIndex, QPointF, QTimer
from PySide6.QtPdf import QPdfDocument, QPdfSearchModel
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox,
                               QVBoxLayout, QWidget)

from .utils import make_button


class PdfViewer(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.doc = QPdfDocument(self)
        self.view = QPdfView(self)
        self.view.setDocument(self.doc)
        self.view.setPageMode(QPdfView.PageMode.MultiPage)
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        self.search_model = QPdfSearchModel(self)
        self.search_model.setDocument(self.doc)
        self.view.setSearchModel(self.search_model)
        self._hit = -1
        self._restore_timer = QTimer(self)
        self._restore_timer.setSingleShot(True)
        self._restore_timer.timeout.connect(self._restore_position)
        self._position = (0, QPointF())
        self.search_model.rowsInserted.connect(self._first_hit)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.page_spin = QSpinBox()
        self.page_spin.setMinimum(1)
        self.page_spin.setKeyboardTracking(False)
        self.page_spin.valueChanged.connect(self._jump)
        self.page_total = QLabel("/ 0")
        bar.addWidget(QLabel("页："))
        bar.addWidget(self.page_spin)
        bar.addWidget(self.page_total)
        for text, fn, tip in (("－", self.zoom_out, "缩小"), ("＋", self.zoom_in, "放大"),
                              ("适应宽度", self.fit_width, ""), ("整页", self.fit_page, "")):
            bar.addWidget(make_button(text, fn, tip))
        bar.addStretch(1)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("在 PDF 中搜索（回车）")
        self.search_edit.setMaximumWidth(220)
        self.search_edit.returnPressed.connect(self._search)
        self.search_info = QLabel("")
        prev_b, next_b = QPushButton("↑"), QPushButton("↓")
        prev_b.clicked.connect(lambda: self._goto_hit(-1))
        next_b.clicked.connect(lambda: self._goto_hit(+1))
        for w in (self.search_edit, prev_b, next_b, self.search_info):
            bar.addWidget(w)
        lay.addLayout(bar)
        lay.addWidget(self.view, 1)

        self.view.pageNavigator().currentPageChanged.connect(self._on_page_changed)

    # ---------- 加载 ----------
    def load(self, path: str) -> bool:
        """加载 PDF，成功返回 True。"""
        self._restore_timer.stop()
        self.search_model.setSearchString("")
        self.search_edit.clear()
        self._hit = -1
        err = self.doc.load(path)
        ok = err == QPdfDocument.Error.None_
        n = self.doc.pageCount() if ok else 0
        self.page_spin.blockSignals(True)
        self.page_spin.setMaximum(max(n, 1))
        self.page_spin.setValue(1)
        self.page_spin.blockSignals(False)
        self.page_total.setText(f"/ {n}")
        self.search_info.setText("" if ok else "无法打开此 PDF")
        return ok

    # ---------- 翻页与缩放 ----------
    def _jump(self, page: int) -> None:
        self._restore_timer.stop()
        self.view.pageNavigator().jump(page - 1, QPointF(0, 0), 0)

    def _on_page_changed(self, page: int) -> None:
        self.page_spin.blockSignals(True)
        self.page_spin.setValue(page + 1)
        self.page_spin.blockSignals(False)

    def zoom_in(self) -> None:
        self.view.setZoomMode(QPdfView.ZoomMode.Custom)
        self.view.setZoomFactor(self.view.zoomFactor() * 1.2)

    def zoom_out(self) -> None:
        self.view.setZoomMode(QPdfView.ZoomMode.Custom)
        self.view.setZoomFactor(self.view.zoomFactor() / 1.2)

    def fit_width(self) -> None:
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)

    def fit_page(self) -> None:
        self.view.setZoomMode(QPdfView.ZoomMode.FitInView)

    # ---------- 阅读状态（供“阅读历史”保存/还原） ----------
    def get_state(self) -> dict:
        """当前阅读位置：页码、页内位置、缩放方式与倍数。"""
        nav = self.view.pageNavigator()
        page, loc = self._position if self._restore_timer.isActive() else (nav.currentPage(), nav.currentLocation())
        return {"page": page, "x": loc.x(), "y": loc.y(),
                "zoom_mode": self.view.zoomMode().name, "zoom": self.view.zoomFactor()}

    def apply_state(self, state: dict) -> None:
        """还原阅读位置。需在 load() 之后调用；窗口布局完成后才能准确跳转，所以稍作延迟。"""
        if not isinstance(state, dict) or not state or self.doc.pageCount() == 0:
            return
        try:
            page = max(0, min(int(state.get("page", 0)), self.doc.pageCount() - 1))
            x, y = float(state.get("x", 0)), float(state.get("y", 0))
            zoom = float(state.get("zoom", 1.0))
        except (ValueError, TypeError, OverflowError):
            return
        if not all(map(isfinite, (x, y, zoom))):
            return
        mode = QPdfView.ZoomMode.__members__.get(str(state.get("zoom_mode", "")))
        if mode is not None:
            self.view.setZoomMode(mode)
            if mode == QPdfView.ZoomMode.Custom and zoom > 0:
                self.view.setZoomFactor(zoom)
        pos = QPointF(x, y)
        self._position = (page, pos)
        self._restore_timer.start(250)

    def _restore_position(self) -> None:
        page, pos = self._position
        if self.doc.pageCount() > page:
            self.view.pageNavigator().jump(page, pos, 0)

    # ---------- 搜索 ----------
    def _search(self) -> None:
        self._hit = -1
        self.search_info.clear()
        self.search_model.setSearchString(self.search_edit.text().strip())
        self._first_hit()

    def _hit_count(self) -> int:
        # PySide6 里 QAbstractItemModel.rowCount 必须显式传入父索引，不能无参调用
        return self.search_model.rowCount(QModelIndex())

    def _first_hit(self, *_a) -> None:
        count = self._hit_count()
        if count and self._hit == -1:
            self._goto_hit(+1)
        elif count:
            self.search_info.setText(f"{self._hit + 1}/{count}")

    def _goto_hit(self, step: int) -> None:
        n = self._hit_count()
        if n == 0:
            self.search_info.setText("无结果" if self.search_edit.text().strip() else "")
            return
        self._hit = (self._hit + step) % n
        link = self.search_model.resultAtIndex(self._hit)
        self.view.pageNavigator().jump(link.page(), link.location(), 0)
        self.view.setCurrentSearchResultIndex(self._hit)
        self.search_info.setText(f"{self._hit + 1}/{n}")
