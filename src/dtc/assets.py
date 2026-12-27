"""前端资源注入：KaTeX 与 Mermaid 的 CDN 引用。

设计决定：服务端只输出带标记的 HTML（``<span class="math">``、
``<div class="mermaid">``），排版画图一律交给浏览器加载 CDN 脚本完成。
所以这一层唯一职责是「往页面里加几行 link/script」，不下载也不内嵌库文件。

片段模式同样注入：``dtc x.md > out.html`` 存下来双击即能看到渲染结果。
若把片段嵌进已有 KaTeX/Mermaid 的宿主页面，会重复加载——这是有意取舍，
换取「产物永远自成一体」。

不加 SRI（integrity）：用户明确认为太冗余。代价是 CDN 若被投毒，
浏览器不会拦下被篡改的脚本；这是有意的取舍，不是遗漏。
"""

from __future__ import annotations

import re
from pathlib import Path

from .logging import get_logger

log = get_logger("assets")

_CDN = "https://unpkg.com"

#: 产物正文的作用域类名。callout.css / highlight.css 的每条规则都以它为
#: 前缀，core._scope() 用它裹住正文——三处必须一致，改名字要同步改 CSS。
#: 原本住在 constants.py，那个模块的唯一任务是打破 assets <-> syntax 的
#: 导入环；高亮改为前端方案后 syntax 模块已删除，环不复存在，收回这里。
SCOPE_CLASS = "dtc"

KATEX_VERSION = "0.16.9"
MERMAID_VERSION = "11"
HIGHLIGHT_VERSION = "11.11.1"

KATEX_CSS = f"{_CDN}/katex@{KATEX_VERSION}/dist/katex.min.css"
#: 只要 katex.min.js 本体。auto-render 扩展（contrib/auto-render.min.js）已移除：
#: 它的工作方式是「在元素文本里扫描 $...$ / $$...$$ 定界符」，而 math.py 产出的
#: <span class="math"> 里 $ 早已被剥掉，扫描必然零命中——公式一个都不渲染，
#: 且 throwOnError 之下连报错都没有。详见 katex_bootstrap() 的注释。
KATEX_JS = f"{_CDN}/katex@{KATEX_VERSION}/dist/katex.min.js"
#: mhchem 扩展：化学式 ``\ce`` / ``\pu`` 等命令不在 KaTeX 本体里，属于
#: contrib。必须在 katex.min.js **之后**加载：UMD 包装读全局 window.katex
#: 调 __defineMacro/__defineFunction 注册宏，反了会拿不到 katex。
#: 缺它时 throwOnError:false 会把 \ce 原样渲染成一段红字，不报错、不抛异常。
KATEX_MHCHEM_JS = f"{_CDN}/katex@{KATEX_VERSION}/dist/contrib/mhchem.min.js"
MERMAID_ESM = f"{_CDN}/mermaid@{MERMAID_VERSION}/dist/mermaid.esm.min.mjs"

#: Obsidian Callout 的样式表。与 plugins/callout.py 同目录，随包分发。
CALLOUT_CSS_PATH = Path(__file__).resolve().parent / "plugins" / "callout.css"

#: 代码排版基线。与 callout.css 同样内联；着色用的 hljs 主题来自 CDN。
HIGHLIGHT_CSS_PATH = Path(__file__).resolve().parent / "plugins" / "highlight.css"

#: 这里**故意没有**"内置主题名"机制。
#:
#: 历史上有个 BUILTIN_THEMES={"obsidian"}，指向随包分发的 styles/ 目录——
#: 那个目录从来没被创建过，于是 --style obsidian 必然走到"文件不存在"
#: 分支，只记一条 WARNING 就静默跳过，用户拿到一份没主题的产物而退出码
#: 仍是 0，CLI help 里还写着这个名字可用。名字换成任何字符串现象完全
#: 一样，等于一个必然失败的假开关。
#:
#: 更根本的是它与本项目的样式约定冲突：除代码块基线外一律裸样式，要
#: 排版样式请自己给 --style / --style-sheets。所以 --style 现在只认
#: URL 与本地路径，与 --style-sheets 语义对齐，不再有"名字"这种第三态。

#: highlight.js 本体。必须用 @highlightjs/cdn-assets 这个**官方预构建
#: 浏览器包**，不能用 unpkg 上 highlight.js@x 的 lib/index.js——后者是裸
#: CJS（内容就是一串 require('./languages/...')），浏览器 <script src>
#: 加载会立刻抛 "require is not defined"，一个代码块都不会着色，而且这个
#: 错误只在真实浏览器里出现，转换成 HTML 的断言全都能过。
#: 该包是 UMD，会把 hljs 挂成全局变量，正合 defer + 普通 script 的用法。
HIGHLIGHT_JS = f"{_CDN}/@highlightjs/cdn-assets@{HIGHLIGHT_VERSION}/highlight.min.js"

#: 可选高亮主题的白名单。名字即 cdnjs 上 styles/ 下的文件名（不含 .css）。
#:
#: 这张表是**权威清单**，不是提示用的建议列表：config 层拿它校验
#: dtc.toml 里的 highlight 值，不在表内直接报错退出 2。
#:
#: 为什么必须校验：拼错的主题名会被原样拼成 URL，cdnjs 返回 404，页面
#: 拿到空样式表——代码块不报错、不抛异常，只是安静地没有颜色。产物
#: 其他部分完全正常，这种"半对的产物"最难发现。在开写之前拦下只要
#: 一行配置改动，等到浏览器里才发现要重新走一遍完整流程。
#:
#: **不要凭印象往这里加名字**。曾按记忆写过 dracula，它在 11.x 的
#: styles/ 下并不存在（404）；one-dark-pro / solarized-* / catppuccin-*
#: 同理。新增条目必须先实测地址可达（见 tests 里那条 network 用例）。
HIGHLIGHT_THEMES: tuple[str, ...] = (
    "agate",
    "atom-one-dark",
    "atom-one-light",
    "github",
    "github-dark",
    "github-dark-dimmed",
    "monokai",
    "nord",
    "obsidian",
    "tokyo-night-dark",
    "tokyo-night-light",
    "vs2015",
)

#: 默认主题。必须与 core.DEFAULT_THEME 一致。
DEFAULT_HIGHLIGHT_THEME = "github-dark"


def highlight_theme_url(theme: str) -> str:
    """拼出主题样式表地址。调用方应保证 theme 已通过 is_known_highlight_theme()
    校验（config 层负责）；这里不再兜底，拼不出来属于上游的 bug。"""
    return f"{_CDN}/@highlightjs/cdn-assets@{HIGHLIGHT_VERSION}/styles/{theme}.min.css"


def is_known_highlight_theme(theme: str) -> bool:
    """主题名是否在白名单内。大小写不敏感——配置里写 GitHub-Dark 不该失败。"""
    folded = theme.strip().lower()
    return any(name == folded for name in HIGHLIGHT_THEMES)


def normalize_highlight_theme(theme: str) -> str:
    """把主题名归一到白名单里的规范拼写，未登记的原样返回。"""
    folded = theme.strip().lower()
    for name in HIGHLIGHT_THEMES:
        if name == folded:
            return name
    return theme.strip()


def katex_head() -> str:
    """KaTeX 的样式表 + 本体 + mhchem 扩展。

    顺序不能变：CSS 先于脚本，本体先于扩展。三个都是 defer，浏览器按
    文档顺序执行，所以 bootstrap 跑起来时 ``\\ce`` 已经注册好了。
    """
    return (
        f'<link rel="stylesheet" href="{KATEX_CSS}">\n'
        f'<script src="{KATEX_JS}" defer></script>\n'
        f'<script src="{KATEX_MHCHEM_JS}" defer></script>\n'
    )


def katex_bootstrap_js() -> str:
    """KaTeX 引导脚本的纯 JS 正文，不含 <script> 外壳。

    内联模式用 ``katex_bootstrap()`` 包一层标签；站点模式把它写进
    ``bootstrap.js`` 再由页面引用。两条路径共用同一份逻辑，避免引导
    脚本在「内联」与「外链」之间出现行为分叉。
    """
    return (
        "document.addEventListener('DOMContentLoaded',function(){"
        "if(typeof window.katex==='undefined'||typeof window.katex.render!=='function'){"
        "console.warn('[dtc] KaTeX 未加载，公式保持原文（检查 CDN 是否可达）');"
        "return;}"
        "document.querySelectorAll('.math').forEach(function(el){"
        "try{window.katex.render(el.textContent,el,{"
        "displayMode:el.tagName==='DIV',throwOnError:false});}"
        "catch(e){console.warn('[dtc] 公式渲染失败:',e&&e.message);}"
        "});"
        "});\n"
    )


def katex_bootstrap() -> str:
    """页面末尾执行：把 .math 节点交给 KaTeX 排版。

    必须用底层 ``katex.render()`` 直接对节点操作，不能用 auto-render 的
    ``renderMathInElement()``。后者是**文本扫描器**：它在给定元素的文本节点里
    找 ``$...$`` / ``$$...$$`` 定界符再替换。而 math.py 已经把定界符剥掉，
    节点文本是裸的 ``e^{i\\pi}+1=0``，扫描必然零命中、静默什么都不做——
    页面留下裸公式，没有任何报错。这个 bug 所有静态断言都测不出来
    （HTML 结构、CSS、脚本顺序全都正确），只有真在 DOM 里跑一遍才暴露。

    直接对节点渲染还顺带保住两件事：金额（$5）在服务端就已被判为纯文本、
    根本不会生成 .math 节点，所以这里不存在误伤风险；同时少一个 CDN 请求。
    """
    return "<script>\n" + katex_bootstrap_js() + "</script>\n"


def highlight_bootstrap_js() -> str:
    """代码高亮引导的纯 JS 正文，不含 <script> 外壳。"""
    return (
        "document.addEventListener('DOMContentLoaded',function(){"
        "if(typeof window.hljs==='undefined'||typeof window.hljs.highlightElement!=='function'){"
        "console.warn('[dtc] highlight.js 未加载，代码块保持纯文本（检查 CDN 是否可达）');"
        "return;}"
        # 选择器字符串用**双引号**包：属性值那层是单引号 language-'...'，
        # 外层若也用单引号，JS 字符串会在 [class*=' 处提前闭合，整段脚本
        # 语法错误、代码块一个都不着色。这类错误正则断言看不出来，
        # 只有 node --check 抓得到（test_katex_bootstrap_is_valid_js 覆盖）。
        f'document.querySelectorAll(".{SCOPE_CLASS} pre>code[class*=\'language-\']").forEach(function(el){{'
        "try{window.hljs.highlightElement(el);}"
        "catch(e){console.warn('[dtc] 代码块高亮失败:',e&&e.message);}"
        "});"
        "});\n"
    )


def highlight_bootstrap() -> str:
    """hljs 解析完成后，只渲染本工具产出的代码块。

    为什么需要这段脚本而不是 hljs 的自动初始化：产物正文被裹在
    ``<div class="dtc">`` 里（见 core._scope），页面可能还嵌着别人的
    代码块。把选择器收到本工具自己产出的节点上，才不会去动宿主的代码。

    用 defer + DOMContentLoaded 双保险：hljs 是 defer 脚本，执行时文档已
    解析完，但保险起见仍在 DOMContentLoaded 里跑。失败只 warn——没颜色
    不等于坏页面，与 KaTeX / Mermaid 的降级口径一致。

    未指定语种的代码块（裸 ``` 与缩进代码块）**故意不着色**，只是纯文本
    等宽排版。原因见下面选择器上的注释：hljs 会自动猜语言，猜错比不染
    更糟。
    """
    # 只处理带 language-* 的代码块。**必须**跳过没有语言类的：
    # hljs.highlightElement 在元素无 language-* 时会走自动猜测
    # （等价于 highlightAuto），裸 ``` 与缩进代码块就会被猜出一身
    # 颜色——短样本上猜得极不可靠，而"染错色"比"没颜色"糟得多：
    # 读者会以为那些被染色的词真有语法含义。
    # mistune 只在 info string 有语种时才写 language-*（见其
    # HTMLRenderer.block_code），所以"有没有类"就是"用户指没指定"的
    # 准确判据，不必再解析 info string。
    return "<script>\n" + highlight_bootstrap_js() + "</script>\n"


def mermaid_bootstrap() -> str:
    """Mermaid 的 ESM 引导：只渲染本工具产出的 <div class="mermaid">。"""
    return '<script type="module">\n' + mermaid_bootstrap_js() + "</script>\n"


def _anchor_scope(css: str) -> str:
    """给每条规则的**首个** .dtc 选择器套上 :is()，使其以作用域根自身为准。

    只替换第一个出现处：后续出现的是真正的后代约束（如
    ".dtc .callout-content .callout" 的嵌套间距），必须保留。
    """
    out: list[str] = []
    for line in css.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("@") or stripped.startswith("/*") or "{" not in line:
            out.append(line)
            continue
        head, sep, tail = line.partition("{")
        replaced = head.replace(f".{SCOPE_CLASS}", f":is(.{SCOPE_CLASS})", 1)
        out.append(f"{replaced}{sep}{tail}")
    return "\n".join(out)


def callout_style() -> str:
    """内联 Obsidian Callout 的样式表。

    故意内联而不是给个 CDN 链接：Callout 是本文档自身的结构样式，
    外链会让它依赖网络和 jsdelivr 可用性，离线打开就变回一堆裸 div。
    体积约 5KB，换来的是「双击即所见」。
    """
    css = CALLOUT_CSS_PATH.read_text(encoding="utf-8").strip()
    # 把样式表锚在 .dtc 上，但不写成 ":where(.dtc){...}" 那种嵌套：
    # 样式表内部规则自带 .dtc 前缀，嵌套会展开成
    # ":where(.dtc) .dtc .callout"，要求 .dtc 嵌套在自身之内，
    # 永不命中，callout 会静默丢掉全部颜色。@scope 也不行——本沙盒的 Chrome
    # 尚不支持，整块规则被丢弃。
    # 这里改成逐条把首个 .dtc 换成 :is(.dtc)：外壳不存在时整条失配
    # （不污染宿主页面），存在时 :is() 不增加特异性，用户主题仍能覆盖。
    css = _anchor_scope(css)

    return f"<style>\n{css}\n</style>\n"


def highlight_head(theme: str | None = DEFAULT_HIGHLIGHT_THEME) -> str:
    """代码高亮的 <head> 部分：先主题样式表，再 hljs 本体（defer）。

    ``theme`` 为 None 表示关闭高亮：此时**仍然内联代码块基线排版**——
    缩进代码块与没有语言标注的围栏块本来就没有语言信息，前端也无从着色，
    但它们同样需要等宽字体、换行和内边距，否则会糊成正文段落。

    顺序不能颠倒：主题表先到，脚本 defer 到解析完成后才执行，两者不会
    互相阻塞渲染。
    """
    base = HIGHLIGHT_CSS_PATH.read_text(encoding="utf-8").strip()
    if theme is None:
        log.debug("语法高亮关闭：只注入代码基线排版，不加载 highlight.js")
        return f"<style>\n{base}\n</style>\n"
    url = highlight_theme_url(theme)
    return (
        f"<style>\n{base}\n</style>\n"
        f'<link rel="stylesheet" href="{url}">\n'
        f'<script src="{HIGHLIGHT_JS}" defer></script>\n'
    )


def _inline_sheet(path: Path) -> str:
    """把一个本地 CSS 文件读成 <style> 标签；读不到就报错退出，不静默降级。

    用户显式点名的样式表是硬需求：拼错路径却被换成 <link> 会让产物双击
    打开时样式静默消失，比直接报错难排查得多。
    """
    import typer

    try:
        css = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        log.error("样式表读取失败 %s: %s", path, exc.strerror)
        typer.echo(f"error: 样式表读不了 {path}: {exc.strerror}", err=True)
        raise typer.Exit(code=2) from None
    log.debug("内联样式表: %s（%d 字符）", path, len(css))
    return f"<style>\n{css}\n</style>\n"


def _read_sheets(sheets: tuple[str, ...]) -> str:
    """``--style-sheets`` 的取值：本地 CSS 文件路径，可多个，按序内联。"""
    if not sheets:
        return ""
    return "\n".join(_inline_sheet(Path(s).expanduser()) for s in sheets)


def _read_user_styles(styles: tuple[str, ...]) -> str:
    """把 ``--style`` 给出的样式表渲染成 <head> 片段。

    两类取值：
      * URL（http:// / https:// / //）——输出 <link>
      * 本地路径——读文件内联；读不到就退回 <link>，让浏览器去解析

    内联优先，因为产物常被当作单文件双击打开，外链会随文件移动而失效。

    不再有"内置主题名"这一类：见模块常量处的说明。不带协议前缀的串
    一律按本地路径处理，不存在就走下面的 <link> 回退分支并 WARNING，
    行为与 --style-sheets 完全一致。
    """
    if not styles:
        return ""
    parts: list[str] = []
    for spec in styles:
        name = spec.strip()
        if not name:
            continue
        if re.match(r"^(?:https?:)?//", name):
            parts.append(f'<link rel="stylesheet" href="{name}">\n')
            continue
        path = Path(name).expanduser()
        if path.is_file():
            css = path.read_text(encoding="utf-8").strip()
            parts.append(f"<style>\n{css}\n</style>\n")
        else:
            # 不存在的本地路径也照原样输出 <link>：相对路径在最终
            # 产物旁边有同名文件时仍能生效，且便于排查。
            log.warning("--style 指向的本地文件不存在，回退为 <link>: %s", name)
            parts.append(f'<link rel="stylesheet" href="{name}">\n')
    return "\n".join(parts)


MERMAID_CSS = """
/* Mermaid 图的宿主样式。
   宿主是 <div class="mermaid">（不是 <pre>），所以不必剥离 pre 的
   white-space/monospace。这里只保证一件事：JS 没跑成（断网、CDN 被拦）
   时，宿主里剩下的图源仍按代码排版可读。渲染完成后该规则立即失效，
   不会作用于 svg。 */
.dtc div.mermaid:not([data-processed]) {
	white-space: pre;
	font-family: var(--dtc-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
	font-size: 0.9em;
}

.dtc div.mermaid[data-processed] {
	text-align: center;
}
"""


def mermaid_style() -> str:
    """Mermaid 的宿主样式。与 Callout CSS 一样内联进 <head>，不依赖主题。"""
    return f"<style>\n{MERMAID_CSS.strip()}\n</style>\n"


def dtc_style_css() -> str:
    """本工具自带的结构样式（纯 CSS，无 <style> 外壳）。

    站点模式把原本内联的三块样式合成一个 ``dtc.css`` 引用；顺序与
    :func:`build_head` 内联时一致，用户样式排在它之后才能覆盖变量。
    """
    return "\n".join([
        _anchor_scope(CALLOUT_CSS_PATH.read_text(encoding="utf-8").strip()),
        HIGHLIGHT_CSS_PATH.read_text(encoding="utf-8").strip(),
        MERMAID_CSS.strip(),
    ]) + "\n"


def mermaid_bootstrap_js(import_path: str = MERMAID_ESM) -> str:
    """Mermaid ESM 引导的纯 JS 正文。``import_path`` 可换成本地相对路径。"""
    return (
        f"import mermaid from '{import_path}';\n"
        "mermaid.initialize({startOnLoad:false});\n"
        "try{await mermaid.run({querySelector:'div.mermaid[data-dtc-mermaid]'});}"
        "catch(e){console.warn('[dtc] Mermaid 渲染失败，图源保持原文:',e&&e.message);}\n"
    )


def build_head(
    styles: tuple[str, ...] = (),
    sheets: tuple[str, ...] = (),
    highlight_theme: str | None = DEFAULT_HIGHLIGHT_THEME,
) -> str:
    """拼出 <head> 资源标签：Callout / 代码高亮 / Mermaid 的样式，KaTeX，
    随后是用户样式。

    Callout 不需要前端 JS（折叠靠原生 <details>）；代码高亮需要，但它的
    <script> 随 highlight_head() 一起出在这里（defer），不在 tail 里。

    ``styles`` 是 ``--style`` 传进来的附加样式表，排在内置样式
    **之后**，因此可以直接覆盖它的变量与规则——包括高亮主题的底色变量。
    """
    parts: list[str] = [
        callout_style(),
        highlight_head(highlight_theme),
        mermaid_style(),
        katex_head(),
    ]
    parts.append(_read_user_styles(styles))
    parts.append(_read_sheets(sheets))
    return "".join(parts)


def build_tail(*, highlight: str | None = DEFAULT_HIGHLIGHT_THEME) -> str:
    """拼出要放在 </body> 前的引导脚本：KaTeX 排版 + Mermaid 画图 + 代码高亮。

    顺序无所谓：三者操作互不重叠的节点（.math / div.mermaid / pre>code）。

    ``highlight=None`` 时不产出高亮引导脚本。这不是省几行字节的问题：
    那段脚本会去查 window.hljs，而关闭高亮时 head 里没有 highlight.js，
    于是每个页面打开都会在控制台留一条「highlight.js 未加载」的警告——
    用户明明主动关掉了高亮，却被告知检查 CDN 是否可达，属于误导。
    """
    tail = katex_bootstrap() + mermaid_bootstrap()
    if highlight is not None:
        tail += highlight_bootstrap()
    return tail
