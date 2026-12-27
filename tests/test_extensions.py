"""Obsidian Callout / Mermaid / KaTeX 三个扩展的专项测试。

重点覆盖两件事：
1. 开关真的有效——关掉后必须退回普通 HTML，而不是照样输出扩展结构
2. 服务端不做渲染——只输出带 class 的标记，排版交给前端
"""

from __future__ import annotations

import json
import re
import tempfile

import pytest

from dtc.assets import build_tail
from dtc.core import RenderOptions, convert
from dtc.site import VENDOR_DIR


def _strip_injected(html: str) -> str:
    """去掉总是被注入的 <style> / <script>，只留正文结构，供结构断言使用。"""
    import re as _re
    html = _re.sub(r"<style\b.*?</style>", "", html, flags=_re.S)
    html = _re.sub(r"<script\b.*?</script>", "", html, flags=_re.S)
    return html

CALLOUT = "> [!warning] 小心\n> 正文内容\n"
MERMAID = "```mermaid\ngraph TD\n  A-->B\n```\n"
MATH = "行内 $a_b$ 公式。\n"
MATH_BLOCK = "$$\nE = mc^2\n$$\n"


# ---------- Callout ----------
#
# 断言锁定的是「与 Obsidian 导出 HTML 同构」这条契约：class 名、data 属性、
# DOM 层级都对得上 Obsidian 官方导出，这样用户的 Obsidian 主题 CSS 能直接套用。
# 所以下面的选择器一律用 .callout / .callout-title-inner 这类 Obsidian 名字，
# 而不是本工具内部的命名。


def test_callout_renders_structure():
    html = convert(CALLOUT)
    assert 'class="callout"' in html
    assert 'data-callout="warning"' in html
    assert 'data-callout-metadata=""' in html
    assert "小心" in html
    assert "正文内容" in html


def test_callout_matches_obsidian_dom():
    """DOM 层级必须与 Obsidian 导出一致：title > (icon, title-inner)，content 平级。"""
    html = convert(CALLOUT)
    assert 'class="callout-title"' in html
    assert 'class="callout-icon"' in html
    assert 'class="callout-title-inner"' in html
    assert 'class="callout-content"' in html
    # 图标是内联 SVG 而非 emoji，颜色才能跟随 --callout-color
    assert "<svg" in html and "lucide-alert-triangle" in html
    # 颜色与图标以 CSS 变量内联，Obsidian 导出同样如此
    assert "--callout-color:var(--callout-warning)" in html
    assert "--callout-icon:lucide-alert-triangle" in html


def test_callout_body_is_really_parsed():
    """正文里的 markdown 必须是真解析，不是原样文本。"""
    html = convert("> [!note] t\n> **粗** 和 `code`\n")
    assert "<strong>粗</strong>" in html
    assert "<code>code</code>" in html


def test_callout_unknown_type_falls_back():
    """未知类型保留原类型名（便于自定义 CSS），样式回退到 note。"""
    html = convert("> [!custom-type] x\n> y\n")
    assert 'data-callout="custom-type"' in html
    assert "--callout-color:var(--callout-default)" in html


def test_callout_type_alias_shares_palette():
    """Obsidian 的别名类型（tip/hint、faq/help）共用同一套色板与图标。"""
    assert "--callout-tip" in convert("> [!hint] x\n> y\n")
    assert "--callout-tip" in convert("> [!tip] x\n> y\n")
    assert "--callout-question" in convert("> [!faq] x\n> y\n")
    assert "--callout-question" in convert("> [!help] x\n> y\n")



def test_callout_fold_uses_details():
    html = convert("> [!faq]- 折叠\n> 内容\n")
    assert "<details" in html
    assert "<summary>" in html
    assert 'is-collapsible' in html
    assert 'class="callout-fold"' in html


def test_callout_fold_default_state():
    """'-' 折叠（无 open）、'+' 展开（有 open）、无符号不可折叠。"""
    folded = convert("> [!faq]- a\n> b\n")
    unfolded = convert("> [!faq]+ a\n> b\n")
    plain = convert("> [!faq] a\n> b\n")
    assert 'data-callout-fold="-"' in folded and "<details" in folded
    assert "<details" in unfolded and " open>" in unfolded
    assert 'data-callout-fold="+"' in unfolded
    assert 'data-callout-fold=""' in plain
    # 只查正文：注入的 Callout CSS 注释里也含 "<details>" 字样，需先剥掉
    assert "<details" not in _strip_injected(plain)


def test_callout_non_fold_has_no_placeholder_paragraph():
    """普通 callout 不该有多余的空 <p> 占位（只有折叠形态才需要）。"""
    html = convert(CALLOUT)
    content = html.split('class="callout-content">')[1]
    assert content.startswith("<p>正文内容")


def test_callout_escapes_title():
    """标题来自用户输入，必须转义，不能击穿结构。"""
    html = convert('> [!note] <b>标题</b> "x"\n> 正文\n')
    assert "&lt;b&gt;标题&lt;/b&gt;" in html
    assert "<b>标题</b>" not in html
    assert "正文" in html


def test_malformed_type_degrades_to_blockquote():
    """类型名含非法字符（引号、尖括号）时不匹配 callout，安全退化成普通引用。"""
    html = convert('> [!x"<script>] 标题\n> 正文\n')
    assert 'class="callout"' not in html
    assert "<blockquote>" in html


def test_plain_quote_unaffected_by_callout_rule():
    """同样 escape 设置下，启用 callouts 不改变普通引用的解析结果。

    对照必须是同一 escape 设置的裸 mistune：默认 escape=False 本来就原样透出
    HTML，不能拿 mistune 默认的 escape=True 当基线，否则会误判成 callout 击穿转义。
    """
    import mistune

    from dtc.core import create_converter
    src = "> 普通 <b>引用</b>\n> [!note] 看着像但不是\n> **粗**\n"
    with_callout = create_converter(RenderOptions())(src)
    without = mistune.create_markdown(
        escape=False, plugins=list(RenderOptions().plugins)
    )(src)
    assert with_callout == without
    assert "callout" not in with_callout


def test_callout_css_injected_by_default():
    """Callout 无需 JS（折叠靠原生 <details>），但必须有内联 CSS，否则裸 div。"""
    html = convert("# hi")
    assert "<style>" in html
    assert ".callout" in html
    assert "--callout-warning" in html
    assert ".dtc .callout" in html  # 作用域收在 .dtc 下，不污染宿主页面
    assert html.count('class="dtc"') == 1  # 正文必须裹一层作用域节点，否则变量全失效


def test_callout_css_scoped_does_not_leak():
    """每条规则的选择器都收在 .dtc 作用域内，不能污染宿主页面。

    用花括号配对粗解析：抽出「{ 之前的那段选择器文本」，逐个逗号片段检查前缀。
    @media 这类嵌套块本身不算规则，其内部规则仍须带作用域。
    """
    import re as _re

    from dtc.assets import CALLOUT_CSS_PATH

    css = CALLOUT_CSS_PATH.read_text(encoding='utf-8')
    # 去掉注释后按规则切：selector { body }
    css_no_comment = _re.sub(r"/\*.*?\*/", "", css, flags=_re.S)
    for selector_part in _re.findall(r"([^{}]*)\{[^{}]*\}", css_no_comment):
        raw = selector_part.strip()
        if not raw or raw.startswith("@"):
            continue
        for sel in raw.split(","):
            sel = sel.strip()
            if not sel:
                continue
            assert sel.startswith(".dtc"), f"未加作用域的选择器: {sel}"


def test_folded_callout_uses_details():
    html = convert("> [!faq]- 折叠\n> 内容\n")
    assert "<details" in html and "<summary>" in html and " open" not in html.split(">")[0]


def test_lazy_continuation_does_not_swallow_next_callout():
    """标题行后紧跟无 '>' 的续行时，不能吞掉后面的块。"""
    html = convert("> [!note] 懒续行\n不是引用。\n\n> [!tip] 第二个\n> 正文\n")
    assert html.count('class="callout"') == 2
    assert "不是引用。" in html


def test_two_callouts_in_a_row():
    html = convert("> [!note] 一\n> a\n\n> [!tip] 二\n> b\n")
    assert html.count('class="callout"') == 2
    assert "<p>b</p>" in html


# ---------- KaTeX 窄规则（对齐 Obsidian / Pandoc）----------
# 判定表：金额与带空格的伪公式必须保持纯文本，真公式必须渲染。
# 任何一条翻转都意味着用户文档里的价格会被吃进 KaTeX。

@pytest.mark.parametrize(
    ("src", "want_math"),
    [
        ("价格 $5 和 $10", False),      # 闭 $ 后紧跟数字
        ("花了 $5，赚了 $10", False),    # 同上，多个金额
        ("$5", False),                 # 开 $ 后是数字
        ("$ x+1 $", False),            # 两端带空格
        ("$x+1", False),               # 不成对
        ("$x$2", False),               # 公式紧贴数字（已知取舍）
        ("$E=mc^2$", True),
        ("中文$\\alpha+\\beta$测试", True),   # 紧贴中文要能过
        ("a$bc$def", True),            # 非标准紧贴
        ("2 + $x$", True),
        ("$a_{i+1}$", True),
        ("**$x$**", True),             # 加粗内嵌公式
    ],
)
def test_math_dollar_rule(src, want_math):
    html = convert(src + "\n")
    assert ('class="math"' in html) is want_math, f"{src!r} -> {html!r}"


@pytest.mark.parametrize("src", ["价格 $5 和 $10", "花了 $5，赚了 $10", "$x$2"])
def test_dollar_amount_keeps_every_character(src):
    """被判为文本的 $ 必须原样留在产物里，一个都不能吞。"""
    html = convert(src + "\n")
    assert src in html


def test_katex_bootstrap_is_valid_js():
    """产物里的引导脚本必须能过 JS 语法检查。

    这里曾长期带着 f-string 残留的 "{{left: ...}}"，整段脚本语法错误、
    公式一个都不渲染，而所有字符串断言都照样通过——只有真去 parse 才抓得到。
    """
    import shutil
    import subprocess

    if not shutil.which("node"):
        pytest.skip("需要 node 做 JS 语法校验")

    html = convert("# hi")
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert scripts, "产物里没有内联引导脚本"

    for i, body in enumerate(scripts):
        proc = subprocess.run(
            ["node", "--check"], input=body, text=True, capture_output=True
        )
        assert proc.returncode == 0, f"第 {i} 段内联 JS 语法错误: {proc.stderr}"


#: 真实运行引导脚本，断言公式确实变成了 .katex 节点。
#: 静态断言（结构/CSS/脚本顺序/node --check）对下面这个 bug 全部无能为力：
#: 引导脚本曾用 renderMathInElement() 去扫描 .math 节点的文本找 $ 定界符，
#: 而服务端早已把 $ 剥掉，扫描零命中、静默不渲染，HTML 结构却完全正确。
#: 只有真在 DOM 里跑一遍才暴露。需要 node + jsdom + 本地 katex.min.js。
_KATEX_RUNTIME_JS = """
const fs = require('fs');
const {JSDOM} = require('jsdom');
const src = fs.readFileSync(process.argv[2], 'utf8');
const katexJs = fs.readFileSync(process.argv[3], 'utf8');
// 第 4 个参数留空 = 模拟「没加载 mhchem 扩展」，用来对照 \\ce 的差异
const mhchemJs = process.argv[4] ? fs.readFileSync(process.argv[4], 'utf8') : '';
const bs = String.fromCharCode(92);
const html = '<!DOCTYPE html><body><div class="dtc">'
  + '<p>行内 $x$ 与金额 $5 和 $10</p>'
  + '<span class="math">e^{i\\pi}+1=0</span>'
  + '<div class="math">\\int_0^1 x^2\\,dx</div>'
  + '<span class="math" id="ce">' + bs + 'ce{H2O}</span>'
  + '</div></body>';
const dom = new JSDOM(html, {runScripts: 'outside-only', pretendToBeVisual: true});
const w = dom.window;
const warns = [];
w.console.warn = (...a) => warns.push(a.join(' '));
w.eval(katexJs);
if (mhchemJs) {
  // 浏览器里这是单独一个 <script>，报错不会阻断后面的 bootstrap.js
  try { w.eval(mhchemJs); }
  catch (e) { warns.push('[dtc] mhchem 未加载: ' + e.message); }
}
w.eval(src);
w.document.dispatchEvent(new w.Event('DOMContentLoaded'));
const ce = w.document.getElementById('ce');
const out = {
  katex: w.document.querySelectorAll('.katex').length,
  mathNodes: w.document.querySelectorAll('.math').length,
  warns: warns,
  amountKept: /[$]5 和 [$]10/.test(w.document.querySelector('.dtc').innerHTML),
  ce: {
    katex: !!ce.querySelector('.katex'),
    // throwOnError:false 下未定义的控制序列会被染成红色原文（#cc0000）
    red: ce.innerHTML.indexOf('#cc0000') >= 0,
    text: ce.textContent,
  },
};
console.log('RESULT ' + JSON.stringify(out));
"""


def test_katex_renders_in_real_dom(tmp_path):
    """回归：公式必须真的被渲染成 .katex，而不只是结构看着对。"""
    import json
    import shutil
    import subprocess

    if not shutil.which("node"):
        pytest.skip("需要 node")
    katex_js = VENDOR_DIR / "katex.min.js"
    mhchem_js = VENDOR_DIR / "mhchem.min.js"
    if not katex_js.is_file() or not mhchem_js.is_file():
        pytest.skip("需要随包分发的 katex.min.js / mhchem.min.js")

    tail = build_tail()
    boot = re.search(r"<script>(.*?)</script>", tail, re.S)
    if not boot:
        pytest.skip("没有找到引导脚本")

    runner = tmp_path / "run.js"
    runner.write_text(_KATEX_RUNTIME_JS, encoding="utf-8")
    proc = subprocess.run(
        ["node", str(runner), "/dev/stdin", str(katex_js), str(mhchem_js)],
        input=boot.group(1), text=True, capture_output=True,
    )
    assert proc.returncode == 0, f"jsdom 运行失败: {proc.stderr}"

    line = next((cand for cand in proc.stdout.splitlines() if cand.startswith("RESULT ")), None)
    assert line, f"没有拿到结果: {proc.stdout} {proc.stderr}"
    out = json.loads(line[len("RESULT "):])

    assert out["katex"] == 3, (
        f"三个 .math 节点都应被渲染成 .katex，实际 {out['katex']} 个。"
        f"warns={out['warns']}"
    )
    assert out["warns"] == [], f"引导脚本不应报警: {out['warns']}"
    assert out["amountKept"], "金额 $5 和 $10 必须原样保留"
    assert out["ce"]["katex"] and not out["ce"]["red"], (
        "\\ce{H2O} 必须被 mhchem 展开成真正的化学式，而不是红色原文"
    )


def test_mhchem_is_what_makes_ce_work(tmp_path):
    """回归：\\ce 不属于 KaTeX 本体，缺 contrib/mhchem.min.js 就退化成红字。

    同一份引导脚本、同一份 KaTeX，只差 mhchem 这一个扩展，跑两遍真实 DOM
    对照。这样「补齐差异」有可执行的证据，而不是只断言某个 URL 出现了。
    """
    import json
    import shutil
    import subprocess

    if not shutil.which("node"):
        pytest.skip("需要 node")
    katex_js = VENDOR_DIR / "katex.min.js"
    mhchem_js = VENDOR_DIR / "mhchem.min.js"
    if not katex_js.is_file() or not mhchem_js.is_file():
        pytest.skip("需要随包分发的 katex.min.js / mhchem.min.js")

    boot = re.search(r"<script>(.*?)</script>", build_tail(), re.S).group(1)
    runner = tmp_path / "run.js"
    runner.write_text(_KATEX_RUNTIME_JS, encoding="utf-8")

    def run(mhchem: str | None) -> dict:
        proc = subprocess.run(
            ["node", str(runner), "/dev/stdin", str(katex_js), *([mhchem] if mhchem else [])],
            input=boot, text=True, capture_output=True,
        )
        assert proc.returncode == 0, f"jsdom 运行失败: {proc.stderr}"
        line = next(c for c in proc.stdout.splitlines() if c.startswith("RESULT "))
        return json.loads(line[len("RESULT "):])

    without = run(None)
    with_mhchem = run(str(mhchem_js))
    assert without["ce"]["katex"] and without["ce"]["red"], (
        "对照组应复现 bug：没有 mhchem 时 \\ce 被渲染成红色未定义控制序列"
    )
    assert with_mhchem["ce"]["katex"] and not with_mhchem["ce"]["red"], (
        "加载 mhchem 后 \\ce 必须真正展开成化学式"
    )


def test_katex_bootstrap_survives_missing_katex(tmp_path):
    """CDN 不通时不能抛异常把整页脚本带崩，要留下可诊断的 warn。"""
    import json
    import shutil
    import subprocess

    if not shutil.which("node"):
        pytest.skip("需要 node")

    tail = build_tail()
    boot = re.search(r"<script>(.*?)</script>", tail, re.S).group(1)
    runner = tmp_path / "run.js"
    runner.write_text(_KATEX_RUNTIME_JS, encoding="utf-8")
    # 传一个空文件冒充 katex.min.js == CDN 完全不可达
    empty = tmp_path / "empty.js"
    empty.write_text("/* CDN 不可达 */\n", encoding="utf-8")
    proc = subprocess.run(
        ["node", str(runner), "/dev/stdin", str(empty)],
        input=boot, text=True, capture_output=True,
    )
    assert proc.returncode == 0, f"脚本不应抛崩: {proc.stderr}"
    out = json.loads(
        next(cand for cand in proc.stdout.splitlines() if cand.startswith("RESULT "))[7:]
    )
    assert out["katex"] == 0
    assert out["warns"], "CDN 不通时应留下 warn 便于诊断"


def test_callout_has_color_in_browser():
    """回归：callout 必须有真实颜色。

    曾经因为产物缺少 .dtc 外壳节点、以及 CSS 锚定方式把选择器
    展开成 ".dtc .dtc .callout"，导致调色板变量全部失效、
    底色算成透明。只断言 CSS 文本里含 ".dtc" 是抓不到的——
    文本一直在，只是选择器不命中。这里用真实浏览器读计算样式。
    """
    import shutil
    import subprocess

    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("无 Chrome，跳过计算样式校验")

    html = convert("> [!warning] 注意\n> 内容\n", RenderOptions())
    with tempfile.NamedTemporaryFile(suffix=".html", delete=False, mode="w", encoding="utf-8") as f:
        f.write(html)
        path = f.name
    script = (
        "const p=require('/usr/local/lib/node_modules/puppeteer');"
        "(async()=>{const b=await p.launch({args:['--no-sandbox'],"
        "executablePath:" + repr(chrome) + "});"
        "const pg=await b.newPage();await pg.goto('file://" + path + "',{waitUntil:'load'});"
        "const r=await pg.evaluate(()=>{const c=document.querySelector('.callout');"
        "const t=c.querySelector('.callout-title');"
        "return [getComputedStyle(c).getPropertyValue('--callout-color').trim(),"
        "getComputedStyle(c).backgroundColor,getComputedStyle(t).color];});"
        "console.log(JSON.stringify(r));await b.close();})();"
    )
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-400:]
    color, bg, title = json.loads(out.stdout.strip().splitlines()[-1])
    assert color, "--callout-color 未解析：调色板变量失效"
    assert bg not in ("rgba(0, 0, 0, 0)", "transparent"), f"callout 底色透明: {bg}"
    assert title != "rgb(0, 0, 0)", f"标题色未生效: {title}"
    assert color == "#ec7500", f"warning 应为橙色，实得 {color}"


def test_callout_scoped_selector_anchored_to_root():
    """锚定后的选择器不得要求 .dtc 嵌套在自身之内。"""
    from dtc.assets import callout_style

    css = callout_style()
    assert ":is(.dtc) .callout" in css
    # 展开后不能出现 ".dtc .dtc" 这种自嵌套
    assert ".dtc .dtc" not in css.replace(":is(.dtc) .dtc", "")
