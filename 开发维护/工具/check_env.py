"""运行 `python 开发维护/工具/check_env.py` 检查 PaperDesk 的依赖。

检查项：SQLite FTS5 trigram（中文全文检索）、PySide6、QtPdf（PDF 查看）、
QtWebEngine（Markdown + 公式渲染）、markdown-it-py、KaTeX 资源。
"""

import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def check(name, fn):
    try:
        detail = fn()
        print(f"[OK]   {name}" + (f"  {detail}" if detail else ""))
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[FAIL] {name}: {e}")
        return False


def sqlite_trigram():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("create virtual table t using fts5(a, tokenize='trigram')")
        db.execute("insert into t values ('文档版面分析')")
        if db.execute("select count(*) from t where t match '\"版面分\"'").fetchone()[0] != 1:
            raise ValueError("SQLite trigram 未能匹配中文测试词")
    return f"SQLite {sqlite3.sqlite_version}"


def pyside():
    import PySide6
    return PySide6.__version__


def qtpdf():
    from PySide6.QtPdf import QPdfDocument
    from PySide6.QtPdfWidgets import QPdfView
    return f"{QPdfDocument.__name__}, {QPdfView.__name__}"


def webengine():
    from PySide6.QtWebEngineWidgets import QWebEngineView
    return QWebEngineView.__name__


def md():
    import markdown_it
    import mdit_py_plugins
    return f"markdown-it-py {markdown_it.__version__}, {mdit_py_plugins.__name__}"


def katex():
    d = Path(__file__).resolve().parents[2] / "程序/litmgr/assets/katex"
    for name in ("katex.min.js", "katex.min.css"):
        if not (d / name).is_file():
            raise FileNotFoundError(f"缺少 {d / name}")


if __name__ == "__main__":
    results = [check("SQLite trigram 全文检索", sqlite_trigram), check("PySide6", pyside),
               check("QtPdf (PDF 查看)", qtpdf), check("QtWebEngine (网页渲染)", webengine),
               check("markdown-it-py", md), check("KaTeX 本地资源", katex)]
    sys.exit(0 if all(results) else 1)
