"""翻译阅读页的 HTML 生成。

【作用】解析 Markdown 表格与公式，保留原始排版，为正文套用带脚本执行限制的页面。
【依赖】标准库、markdown-it-py 和 dollarmath 插件。
【被谁调用】ui.md_viewer 构建阅读缓存时调用。
【扩展点】新增排版规则或调整 KaTeX 初始化时更新页面模板。
"""

from __future__ import annotations

import secrets
from pathlib import Path

from markdown_it import MarkdownIt
from mdit_py_plugins.dollarmath import dollarmath_plugin

KATEX_DIR = Path(__file__).resolve().parent.parent / "assets" / "katex"

_PAGE = """<!doctype html>
<html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';
      script-src 'nonce-{nonce}'; style-src 'unsafe-inline' file:; img-src data: file:;
      font-src data: file:; base-uri 'none'; form-action 'none'">
<link rel="stylesheet" href="{katex_css}">
<style>
  body {{ font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif; line-height: 1.75;
         max-width: 920px; margin: 0 auto; padding: 18px 26px 80px; color: #222; }}
  h1, h2, h3, h4 {{ line-height: 1.35; margin: 1.4em 0 .6em; }}
  h1 {{ font-size: 1.6em; border-bottom: 2px solid #e3e7ee; padding-bottom: .25em; }}
  h2 {{ font-size: 1.35em; border-bottom: 1px solid #e3e7ee; padding-bottom: .2em; }}
  table {{ border-collapse: collapse; margin: 1em 0; font-size: .95em; }}
  th, td {{ border: 1px solid #ccd3de; padding: 5px 10px; }}
  th {{ background: #f1f4f9; }}
  code {{ background: #f3f4f6; padding: 1px 4px; border-radius: 3px; }}
  pre {{ background: #f3f4f6; padding: 10px; overflow-x: auto; border-radius: 4px; }}
  blockquote {{ border-left: 4px solid #cfd6e2; margin-left: 0; padding-left: 14px; color: #555; }}
  .math.block {{ overflow-x: auto; margin: .8em 0; text-align: center; }}
  img {{ max-width: 100%; }}
</style></head>
<body>{body}
<script nonce="{nonce}" src="{katex_js}"></script>
<script nonce="{nonce}">
  document.querySelectorAll('.math').forEach(function (el) {{
    try {{
      katex.render(el.textContent, el, {{displayMode: el.classList.contains('block'),
                                         throwOnError: false}});
    }} catch (e) {{ /* 公式有误时保留原文 */ }}
  }});
</script></body></html>"""


_MD: MarkdownIt | None = None


def render_markdown(text: str) -> str:
    """md -> HTML 片段（公式保留为 .math 元素，交给页面里的 KaTeX 渲染）。"""
    global _MD
    if _MD is None:      # 解析器配置一次即可复用，不必每次打开都重新构建
        _MD = (MarkdownIt("commonmark", {"html": True, "breaks": False})
               .enable("table").enable("strikethrough")
               .use(dollarmath_plugin, allow_space=True, allow_digits=True, double_inline=True))
    return _MD.render(text)


def build_page(text: str) -> str:
    """生成独立阅读页，为本地 KaTeX 脚本分配本页专用的执行许可。"""
    return _PAGE.format(nonce=secrets.token_urlsafe(24), katex_css=(KATEX_DIR / "katex.min.css").as_uri(),
                        katex_js=(KATEX_DIR / "katex.min.js").as_uri(),
                        body=render_markdown(text))
