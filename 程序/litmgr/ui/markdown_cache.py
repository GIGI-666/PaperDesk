"""译文阅读页的磁盘缓存，供阅读窗口在后台读文件、解析和写入页面。"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

from ..core.textutil import decode_text
from .markdown_page import KATEX_DIR, build_page

_CACHE_KEEP = 40
_CACHE_VERSION = "v2|"


def _prune_cache(directory: Path) -> None:
    """保留最近使用的阅读页，清理旧版本的临时文件。"""
    try:
        pages = sorted(directory.glob("page_*.html"), key=lambda p: p.stat().st_mtime,
                       reverse=True)
        for old in pages[_CACHE_KEEP:]:
            old.unlink(missing_ok=True)
        for legacy in directory.glob("view_*.html"):
            legacy.unlink(missing_ok=True)
    except OSError:
        pass  # 某页正在使用时，留到下次清理。


def cached_page(directory: Path, source: str | Path) -> Path:
    """按正文和 KaTeX 路径复用 HTML，渲染完整后再发布到缓存目录。"""
    text = decode_text(source.read_bytes()) if isinstance(source, Path) else source
    digest = hashlib.sha1(f"{_CACHE_VERSION}{KATEX_DIR}|".encode())
    digest.update(text.encode("utf-8", "surrogatepass"))
    page = directory / f"page_{digest.hexdigest()}.html"
    try:
        # touch() 的缺省行为会创建空文件；只对确实存在的页面更新使用时间。
        os.utime(page)
        return page
    except FileNotFoundError:
        pass
    markup = build_page(text)
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        pending.write_text(markup, encoding="utf-8")
        pending.replace(page)
    finally:
        pending.unlink(missing_ok=True)
    _prune_cache(directory)
    return page
