"""Markdown -> HTML 转换核心。

这一层只依赖 mistune，不认识 CLI，也不做 IO，方便单独测试。

扩展一律常开：GFM 插件 + 三个自研扩展（Callout / Mermaid / KaTeX），
前端资源也总是注入，所以 RenderOptions 里没有它们的开关。
"""

from __future__ import annotations

#: <title> 的默认值。CLI 与 RenderOptions 共用它，保证同一份 Markdown 无论
#: 走命令行还是直接调 convert()，渲染出的 <title> 完全一致。
DEFAULT_TITLE = "Document"

from dataclasses import dataclass
from typing import Callable

import mistune

from .assets import SCOPE_CLASS, build_head, build_tail
from .logging import get_logger
from .plugins.callout import callout
from .plugins.math import math
from .plugins.mermaid import mermaid

log = get_logger("core")

#: 默认代码高亮主题（highlight.js 主题名）。必须与 assets 里的缺省一致。
DEFAULT_THEME = "github-dark"

#: mistune 内置、可按名字启用的 GFM 风格扩展
DEFAULT_PLUGINS: tuple[str, ...] = (
    "table",
    "strikethrough",
    "task_lists",
    "footnotes",
)

#: 本工具自研扩展。名字 -> 插件函数，供 plugins 命令与测试列举。
#:
#: 代码高亮不在这里。着色交给浏览器端的 highlight.js（见 assets），mistune
#: 侧不需要任何插件：围栏块仍由内置 fenced_code 渲染成
#: <pre><code class="language-xxx">，那正是前端库认识的钩子。
#:
#: mermaid 用 before="fenced_code" 抢先把 ```mermaid 挑走，所以不存在
#: 与高亮争夺代码块的顺序问题——它压根不经过 <pre>。
EXTENSIONS: dict[str, Callable[[mistune.Markdown], None]] = {
    "callouts": callout,
    "mermaid": mermaid,
    "math": math,
}


@dataclass(frozen=True)
class RenderOptions:
    """转换开关。"""

    #: False = 原样保留文档里的 HTML 标签；True = 转义成纯文本
    escape: bool = False
    #: 单个换行是否直接变成 <br>
    hard_wrap: bool = False
    #: 输出完整 HTML5 文档，而不只是片段
    full_document: bool = False
    #: <title>
    title: str = DEFAULT_TITLE
    #: `--style` 传进来的附加样式表：内置主题名或本地路径
    styles: tuple[str, ...] = ()
    #: 与 styles 的区别：只认本地文件、只内联，不会把名字当内置主题或 URL。
    sheets: tuple[str, ...] = ()
    #: 代码高亮主题名（highlight.js 主题，名字即其 CSS 文件名）。
    #: None = 不注入高亮资源，代码块只保留基线排版，保持纯文本。
    #: 默认给值而不是 None——「双击即所见」是本工具的既定取向，与
    #: KaTeX / Mermaid 同一待遇。
    highlight: str | None = DEFAULT_THEME

    @property
    def plugins(self) -> tuple[str, ...]:
        """GFM 风格的内置扩展，恒为全部启用。"""
        return tuple(DEFAULT_PLUGINS)

    @property
    def extensions(self) -> tuple[str, ...]:
        """自研扩展名，恒为全部启用。"""
        return tuple(EXTENSIONS)


def create_converter(options: RenderOptions):
    """构造一个可复用的 mistune Markdown 实例。

    插件集合是固定的（见模块 docstring），只随 escape / hard_wrap 变化。
    """
    plugin_specs: list = list(options.plugins)
    plugin_specs.extend(EXTENSIONS[name] for name in options.extensions)
    log.debug(
        "构造转换器: plugins=%s extensions=%s escape=%s hard_wrap=%s",
        options.plugins, options.extensions, options.escape, options.hard_wrap,
    )
    return mistune.create_markdown(
        escape=options.escape,
        hard_wrap=options.hard_wrap,
        plugins=plugin_specs,
    )


def convert(src: str, options: RenderOptions | None = None) -> str:
    """把 Markdown 文本转成 HTML 片段或完整文档。

    这是本包对外的主入口：core 负责转换，是否包成整页由
    ``options.full_document`` 决定。前端资源一律注入（含高亮的 CDN 与主题），
    页面与片段同样对待，保证「存成 .html 双击即所见」。
    """
    opts = options or RenderOptions()
    md = create_converter(opts)
    body = md(src)
    log.debug(
        "转换完成: %d 字符 -> %d 字符, full=%s, title=%r, styles=%d, sheets=%d",
        len(src), len(body), opts.full_document, opts.title,
        len(opts.styles), len(opts.sheets),
    )
    if not opts.full_document:
        return _inject_fragment(body, opts)
    return wrap_document(body, opts.title, opts)


def _inject_fragment(body: str, options: RenderOptions) -> str:
    """片段模式也附带前端资源，保持「存成 .html 双击即渲染」。

    没有 <html> 可挂，就把 style/link 放在片段最前、引导脚本放在最后。
    浏览器对 body 外的 <link>/<style>/<script> 容错良好。
    """
    head = build_head(
        styles=options.styles,
        sheets=options.sheets,
        highlight_theme=options.highlight,
    )
    tail = build_tail()
    # CSS 全部规则收在 .md2html 下（见 assets.SCOPE_CLASS），片段没有外层节点
    # 可挂，就自己裹一层。少了它调色板变量全部失效，callout 会没有颜色。
    return f"{head}{_scope(body)}{tail}"


def wrap_document(body: str, title: str, options: RenderOptions | None = None) -> str:
    """把 HTML 片段包成一个可用的 HTML5 页面。

    ``options`` 给出时会把 KaTeX/Mermaid/代码高亮的资源插进 <head> 与
    </body> 前；不传则不注入，保持旧行为（纯静态页面）。
    """
    opts = options
    head_extra = (
        build_head(
            styles=opts.styles if opts else (),
            sheets=opts.sheets if opts else (),
            highlight_theme=opts.highlight if opts else DEFAULT_THEME,
        )
        if opts
        else ""
    )
    tail = build_tail() if opts else ""
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{mistune.escape(title, quote=False)}</title>\n"
        f"{head_extra}"
        "</head>\n"
        "<body>\n"
        f'{_scope(body)}\n'
        f"{tail}"
        "</body>\n"
        "</html>\n"
    )


def _scope(body: str) -> str:
    """给正文套上作用域节点，让 .md2html 前缀的选择器能命中。"""
    return f'<div class="{SCOPE_CLASS}">\n{body}\n</div>'
