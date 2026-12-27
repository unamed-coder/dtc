"""Markdown -> HTML 转换核心。

这一层只依赖 mistune，不认识 CLI，也不做 IO，方便单独测试。

扩展一律常开：GFM 插件 + 三个自研扩展（Callout / Mermaid / KaTeX），
前端资源也总是注入，所以 RenderOptions 里没有它们的开关。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

import mistune

from . import site
from .assets import SCOPE_CLASS, build_head, build_tail
from .links import rewrite_wiki_links
from .logging import get_logger
from .plugins.callout import callout
from .plugins.math import math
from .plugins.mermaid import mermaid

log = get_logger("core")

#: <title> 的默认值。CLI 与 RenderOptions 共用它，保证同一份 Markdown 无论
#: 走命令行还是直接调 convert()，渲染出的 <title> 完全一致。
DEFAULT_DOC_TITLE = "Converted Document"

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
    #: <title>
    title: str = DEFAULT_DOC_TITLE
    #: `--style` 传进来的附加样式表：内置主题名或本地路径
    styles: tuple[str, ...] = ()
    #: 与 styles 的区别：只认本地文件、只内联，不会把名字当内置主题或 URL。
    sheets: tuple[str, ...] = ()
    #: 代码高亮主题名（highlight.js 主题，名字即其 CSS 文件名）。
    #: None = 不注入高亮资源，代码块只保留基线排版，保持纯文本。
    #: 默认给值而不是 None——「双击即所见」是本工具的既定取向，与
    #: KaTeX / Mermaid 同一待遇。
    highlight: str | None = DEFAULT_THEME
    #: 站点模式：从当前页面到产物 _dtc/ 的相对前缀；None = 内联模式（默认）。
    #: 给值后 <head>/tail 只输出 <link>/<script src>，不再内联任何 CSS/JS。
    asset_base: str | None = None
    #: 站点模式下要引用的用户样式表（相对 _dtc/ 的文件名或完整 URL）。
    site_styles: tuple[str, ...] = ()
    #: [[...]] wiki 链接的解析器；None = 不改写。按页面注入，见 links.py。
    wiki_resolver: Callable[[str], str] | None = None
    #: 模板层预处理函数（Markdown -> Markdown）；None = 不展开。按页面注入，
    #: 见 template.py。core 只认 callable，不依赖模板引擎本身。
    template_renderer: Callable[[str], str] | None = None

    @property
    def plugins(self) -> tuple[str, ...]:
        """GFM 风格的内置扩展，恒为全部启用。"""
        return tuple(DEFAULT_PLUGINS)

    @property
    def extensions(self) -> tuple[str, ...]:
        """自研扩展名，恒为全部启用。"""
        return tuple(EXTENSIONS)


#: Frontmatter 的分隔行。判定口径必须与 frontmatter.parse_frontmatter 一致：
#: 文档开头由 ``---`` 包裹的 YAML 块。诊断层负责校验它的内容，渲染层只负责
#: 不把它当 Markdown 交给 mistune。
_FRONTMATTER_DELIM = "---"


def strip_frontmatter(text: str) -> str:
    """去掉文档开头的 YAML Frontmatter，返回真正要渲染的正文。

    为什么必须在解析前剥掉：mistune 会把开头的 ``---`` 当作分隔线
    (``<hr>``)，紧接着的 ``key: value`` 行又会被结束处的 ``---`` 解释成
    Setext 标题，于是 frontmatter 变成页面顶上一个大号 ``<h2>``，字段名
    和值全部泄漏进产物。

    判定与 :func:`dtc.frontmatter.parse_frontmatter` 保持同一套规则（去 BOM、
    首行 ``---``、找结束行 ``---``），但这里**不解析 YAML**：渲染层不需要
    知道字段是否合法，也不该因为 YAML 里写了花哨语法就改变正文。

    找不到结束分隔行时整篇原样返回。此时它不是一块合法的 Frontmatter，
    diagnose 会报「缺少结束的 --- 行」；渲染层若擅自吞掉开头，反而会把
    一篇畸形笔记静默变成没有开头的文档，掩盖问题。
    """
    clean = text.lstrip("\ufeff")
    # keepends=True 保留 CRLF 与末尾换行，不做任何换行符归一化
    lines = clean.splitlines(keepends=True)
    if not lines or lines[0].strip() != _FRONTMATTER_DELIM:
        return text
    for i in range(1, len(lines)):
        if lines[i].strip() == _FRONTMATTER_DELIM:
            body = "".join(lines[i + 1:])
            log.debug("忽略 Frontmatter: 剥去 %d 字符，正文 %d 字符",
                      len(clean) - len(body), len(body))
            return body
    return text


@lru_cache(maxsize=8)
def _build_converter(escape: bool, hard_wrap: bool, plugin_specs: tuple):
    """真正构造 mistune 实例，只随解析参数变化。

    插件注册是一次性的构造期动作（见各 plugins 下的 ``register`` 调用），
    构造完成后实例不再持有与单次输入相关的状态，可以安全复用；实测同一
    实例连续渲染同一段文本结果完全一致。

    缓存键不含 ``RenderOptions`` 整体：title、styles、sheets、highlight 在
    ``wrap_document`` 阶段消费，wiki_resolver / template_renderer 在解析前
    的文本预处理阶段消费，都与解析器无关，拿整个 options 当键会为每个
    不同标题白建一个实例。插件集合恒为固定几项，故实际组合数有限。
    """
    return mistune.create_markdown(
        escape=escape,
        hard_wrap=hard_wrap,
        plugins=list(plugin_specs),
    )


def create_converter(options: RenderOptions):
    """取一个可复用的 mistune Markdown 实例。

    插件集合是固定的（见模块 docstring），只随 escape / hard_wrap 变化，
    因此同参数的实例只构造一次。批量转换时 ``convert()`` 会对每个文件调用
    这里，缓存让插件注册与大正则拼装只发生在第一批。
    """
    log.debug(
        "构造转换器: plugins=%s extensions=%s escape=%s hard_wrap=%s",
        options.plugins, options.extensions, options.escape, options.hard_wrap,
    )
    specs = tuple(options.plugins) + tuple(EXTENSIONS[name] for name in options.extensions)
    return _build_converter(options.escape, options.hard_wrap, specs)


def convert(src: str, options: RenderOptions | None = None) -> str:
    """把 Markdown 文本转成一个完整的 HTML5 页面。

    这是本包对外的主入口。产物恒为完整文档——本工具的定位是「把笔记发布
    成可打开的页面」，片段模式没有对应场景，留着只会让两处代码路径需要
    同步维护。前端资源一律注入（高亮的 CDN 与主题），保证
    「存成 .html 双击即所见」。
    """
    opts = options or RenderOptions()
    # Frontmatter 是笔记的元数据，不属于要发布的正文；在交给 mistune 之前
    # 整块丢掉。字段校验是 diagnose 的职责，两者互不影响。
    src = strip_frontmatter(src)
    if opts.template_renderer is not None:
        # 先展开模板：组件产出的仍是 Markdown（含嵌套组件与 [[...]]），
        # 要整体交给 mistune 解析；wiki 改写排在后面才能按构建树解析它们。
        src = opts.template_renderer(src)
    if opts.wiki_resolver is not None:
        # 站点模式：把 [[...]] 先变成标准 Markdown 链接，交给 mistune 渲染。
        # 解析器按页面绑定，因此只在启用站点模式时才走这一步。
        src = rewrite_wiki_links(src, opts.wiki_resolver)
    md = create_converter(opts)
    body = md(src)
    log.debug(
        "转换完成: %d 字符 -> %d 字符, title=%r, styles=%d, sheets=%d",
        len(src), len(body), opts.title, len(opts.styles), len(opts.sheets),
    )
    return wrap_document(body, opts.title, opts)


def wrap_document(body: str, title: str, options: RenderOptions | None = None) -> str:
    """把 HTML 片段包成一个可用的 HTML5 页面。

    ``options`` 给出时会把 KaTeX/Mermaid/代码高亮的资源插进 <head> 与
    </body> 前；不传则不注入，保持旧行为（纯静态页面）。
    """
    opts = options
    if opts and opts.asset_base is not None:
        # 站点模式：产物是可直接当服务器根目录的目录树，资源一律引用
        # _dtc/ 下的本地文件，页面里不留内联 <style>/<script>。
        head_extra = site.site_head(opts.asset_base, opts.highlight, opts.site_styles)
        tail = site.site_tail(opts.asset_base, opts.highlight)
    else:
        head_extra = (
            build_head(
                styles=opts.styles if opts else (),
                sheets=opts.sheets if opts else (),
                highlight_theme=opts.highlight if opts else DEFAULT_THEME,
            )
            if opts
            else ""
        )
        tail = build_tail(highlight=opts.highlight if opts else DEFAULT_THEME) if opts else ""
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
    """给正文套上作用域节点，让 .dtc 前缀的选择器能命中。"""
    return f'<div class="{SCOPE_CLASS}">\n{body}\n</div>'
