"""译文浏览器的导航规则。仅在实际显示译文时加载 QtWebEngine。"""

from PySide6.QtCore import QUrl
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView

from .utils import open_url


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


def create_reading_view(parent):
    """创建仅显示本地阅读页的浏览器视图。"""
    view = QWebEngineView(parent)
    view.setPage(_ReadingPage(view))
    return view
