"""阅读窗口：PDF 与翻译左右并排对照。

【作用】阅读一篇论文：左边 PDF（可选正文/补充材料等多个 PDF），右边翻译 md（含公式）。
    两边可单独隐藏（只看 PDF 或只看翻译），也可用系统默认程序打开 PDF。
    不同论文可各开一个阅读窗口并排比较。
【同步】订阅事件：论文文件增删时刷新文件列表；论文删除时自动关闭。
【阅读历史】打开时登记到“最近阅读”；关闭时保存页面状态（capture_state），
    之后从历史记录打开会带着这份状态（apply_state）还原到关闭时的样子。
【依赖】ui.pdf_viewer / md_viewer；services.paper_service、reading_history_service（通过 AppContext）。
【被谁调用】ui.window_manager.open_reader。
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QByteArray, Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QMainWindow,
                               QPushButton, QSplitter, QVBoxLayout, QWidget)

from ..core.errors import NotFoundError
from ..core.events import Events
from ..core.models import KIND_PDF, KIND_TRANSLATION
from ..services.app_context import AppContext
from .md_viewer import MarkdownViewer
from .pdf_viewer import PdfViewer
from .utils import EventSubscriberMixin, guarded, open_path

log = logging.getLogger(__name__)


class ReaderWindow(EventSubscriberMixin, QMainWindow):
    closed = Signal()

    def __init__(self, ctx: AppContext, windows, paper_id: int, file_id: int | None = None,
                 restore_state: dict | None = None) -> None:
        super().__init__()
        self.ctx, self.windows, self.paper_id = ctx, windows, paper_id
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(1500, 900)
        if not self._update_title():
            raise NotFoundError(f"论文不存在：{self.paper_id}")

        central = QWidget()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)
        lay.setContentsMargins(6, 6, 6, 6)

        bar = QHBoxLayout()
        self.pdf_box = QComboBox()
        self.md_box = QComboBox()
        self.pdf_box.setMinimumWidth(260)
        self.md_box.setMinimumWidth(260)
        self.pdf_box.activated.connect(lambda _i: self._load_pdf())
        self.md_box.activated.connect(lambda _i: self._load_md())
        self.show_pdf = QCheckBox("显示 PDF")
        self.show_md = QCheckBox("显示翻译")
        for cb in (self.show_pdf, self.show_md):
            cb.setChecked(True)
            cb.toggled.connect(self._apply_visibility)
        ext = QPushButton("用系统程序打开 PDF")
        ext.clicked.connect(self._open_external)
        bar.addWidget(QLabel("PDF："))
        bar.addWidget(self.pdf_box)
        bar.addWidget(QLabel("翻译："))
        bar.addWidget(self.md_box)
        bar.addWidget(self.show_pdf)
        bar.addWidget(self.show_md)
        bar.addStretch(1)
        bar.addWidget(ext)
        lay.addLayout(bar)

        self.split = QSplitter(Qt.Horizontal)
        self.pdf = PdfViewer()
        self.md = MarkdownViewer()  # 此时只有工具栏，实际显示译文时才会初始化浏览器。
        self._loaded_pdf = self._loaded_md = None
        self._saved_positions = {}
        self.split.addWidget(self.pdf)
        self.split.addWidget(self.md)
        self.split.setSizes([750, 750])
        lay.addWidget(self.split, 1)

        self.subscribe(ctx.events, Events.FILES_CHANGED, self._on_files_changed)
        self.subscribe(ctx.events, Events.LIBRARY_CHANGED, self._on_library_changed)
        self.subscribe(ctx.events, Events.PAPER_DELETED, self._on_deleted)
        self.subscribe(ctx.events, Events.PAPER_CHANGED, self._on_paper_changed)
        self._reload_lists(load=False)   # 初次只填充下拉框；真正的加载在下面统一做一次，避免重复加载
        if file_id is not None:
            self.show_file(file_id, load=False)
        if restore_state:
            self._select_files_from_state(restore_state)
        if restore_state:
            self.apply_state(restore_state)
        else:
            self._apply_visibility()
        # 记入“最近阅读”（保留这篇论文上次关闭时的状态，直到本次关闭时覆盖）
        self.ctx.reading.record_open(self.paper_id)

    # ---------- 阅读状态：保存与还原 ----------
    def _position(self, box, loaded, viewer) -> dict:
        fid = box.currentData()
        if fid in self._saved_positions:
            return self._saved_positions[fid]
        if loaded is not None and loaded[0] == fid:
            return viewer.get_state()
        return {}

    def capture_state(self) -> dict:
        """收集当前页面状态：选了哪些文件、显示哪几栏、两栏比例、PDF 页码/缩放、翻译滚动位置、窗口位置大小。"""
        return {
            "pdf_file": self.pdf_box.currentData(),
            "md_file": self.md_box.currentData(),
            "show_pdf": self.show_pdf.isChecked(),
            "show_md": self.show_md.isChecked(),
            "sizes": self.split.sizes(),
            "pdf": self._position(self.pdf_box, self._loaded_pdf, self.pdf),
            "md": self._position(self.md_box, self._loaded_md, self.md),
            "geometry": bytes(self.saveGeometry().toBase64()).decode("ascii"),
        }

    def _select_files_from_state(self, st: dict) -> None:
        """在加载前选中上次看的 PDF/翻译（文件已被删除则保持默认）。"""
        for box, key in ((self.pdf_box, "pdf_file"), (self.md_box, "md_file")):
            i = box.findData(st.get(key))
            if i >= 0:
                box.setCurrentIndex(i)

    def apply_state(self, st: dict) -> None:
        """还原窗口与两个查看器的状态（文件选择已在加载前完成）。"""
        geo = st.get("geometry")
        if isinstance(geo, str) and geo.isascii():
            self.restoreGeometry(QByteArray.fromBase64(geo.encode("ascii")))
        for cb, key in ((self.show_pdf, "show_pdf"), (self.show_md, "show_md")):
            if cb.isEnabled() and key in st:
                cb.blockSignals(True)
                cb.setChecked(bool(st[key]))
                cb.blockSignals(False)
        sizes = st.get("sizes")
        if (isinstance(sizes, list) and len(sizes) == 2
                and all(isinstance(s, int) and 0 <= s < 2**31 for s in sizes) and any(sizes)):
            # 窗口显示出来、宽度确定之后，按保存时的比例分配两栏宽度
            total = float(sum(sizes))
            ratio = [s / total for s in sizes]
            QTimer.singleShot(0, self, lambda: self._apply_split_ratio(ratio))
        for box, key in ((self.pdf_box, "pdf"), (self.md_box, "md")):
            fid = box.currentData()
            if fid is not None and fid == st.get(key + "_file"):
                self._saved_positions[fid] = st.get(key) or {}
        self._apply_visibility()

    def _apply_split_ratio(self, ratio: list[float]) -> None:
        total = max(self.split.width(), 2)
        self.split.setSizes([int(total * r) for r in ratio])

    # ---------- 文件列表 ----------
    def _reload_lists(self, load: bool = True) -> None:
        cur_pdf, cur_md = self.pdf_box.currentData(), self.md_box.currentData()
        self.pdf_box.clear()
        self.md_box.clear()
        self._files = {f.id: f for f in self.ctx.files.list(self.paper_id)}
        for f in self._files.values():
            if f.kind == KIND_PDF:
                self.pdf_box.addItem(f"[{f.subtype or 'PDF'}] {f.display_name}", f.id)
            elif f.kind == KIND_TRANSLATION:
                self.md_box.addItem(f.display_name, f.id)
        self.pdf_box.setCurrentIndex(max(self.pdf_box.findData(cur_pdf), 0))
        self.md_box.setCurrentIndex(max(self.md_box.findData(cur_md), 0))
        self.show_pdf.setEnabled(self.pdf_box.count() > 0)
        self.show_md.setEnabled(self.md_box.count() > 0)
        if load:
            self._apply_visibility()

    def _apply_visibility(self, *_a) -> None:
        pdf = self._files.get(self.pdf_box.currentData())
        md = self._files.get(self.md_box.currentData())
        self.pdf.setVisible(self.show_pdf.isChecked() and pdf is not None)
        self.md.setVisible(self.show_md.isChecked() and md is not None)
        if pdf is None and self._loaded_pdf is not None:
            self.pdf.doc.close()
            self._loaded_pdf = None
        if md is None and self._loaded_md is not None:
            self.md.cancel_load()
            self._loaded_md = None
        if pdf and self.show_pdf.isChecked():
            if self._loaded_pdf != (pdf.id, pdf.rel_path, pdf.sha256):
                self._load_pdf()
            self.pdf.apply_state(self._saved_positions.pop(pdf.id, {}))
        if md and self.show_md.isChecked():
            if self._loaded_md != (md.id, md.rel_path, md.sha256):
                self._load_md()
            self.md.apply_state(self._saved_positions.pop(md.id, {}))

    def show_file(self, file_id: int, load: bool = True) -> None:
        """切换到指定文件（PDF 或翻译）。load=False 时只选中不加载（由调用方随后统一加载）。"""
        for box, cb in ((self.pdf_box, self.show_pdf), (self.md_box, self.show_md)):
            i = box.findData(file_id)
            if i >= 0:
                box.setCurrentIndex(i)
                cb.setChecked(True)
                if load:
                    self._apply_visibility()
                return

    # ---------- 加载 ----------
    @guarded
    def _load_pdf(self) -> None:
        f = self._files.get(self.pdf_box.currentData())
        if f and self.show_pdf.isChecked():
            self._loaded_pdf = (f.id, f.rel_path, f.sha256)
            self.pdf.load(str(self.ctx.files.abs_path(f)))

    @guarded
    def _load_md(self) -> None:
        f = self._files.get(self.md_box.currentData())
        if f and self.show_md.isChecked():
            self._loaded_md = (f.id, f.rel_path, f.sha256)
            self.md.load_text(self.ctx.files.abs_path(f))

    @guarded
    def _open_external(self) -> None:
        f = self._files.get(self.pdf_box.currentData())
        if f:
            open_path(self.ctx.files.abs_path(f))

    def _update_title(self) -> bool:
        title = self.ctx.papers.titles_of([self.paper_id]).get(self.paper_id)
        if title is None:
            return False
        self.setWindowTitle(f"阅读 - {title}")
        return True

    # ---------- 事件 ----------
    def _on_library_changed(self, **_kw) -> None:
        if self._update_title():
            self._reload_lists()
        else:
            self.close()

    def _on_files_changed(self, paper_id=None, **_kw) -> None:
        if paper_id in (None, self.paper_id):
            self._reload_lists()

    def _on_paper_changed(self, paper_id=None, **_kw) -> None:
        if paper_id in (None, self.paper_id):
            self._update_title()

    def _on_deleted(self, paper_id=None, **_kw) -> None:
        if paper_id == self.paper_id:
            self.close()

    def closeEvent(self, e) -> None:
        # 关闭前保存页面状态，供“最近阅读”还原；保存失败不能阻止窗口关闭
        try:
            self.ctx.reading.save_state(self.paper_id, self.capture_state())
        except Exception:  # noqa: BLE001
            log.exception("保存阅读状态失败")
        self.md.cancel_load()
        self.unsubscribe_all()
        self.closed.emit()
        super().closeEvent(e)
