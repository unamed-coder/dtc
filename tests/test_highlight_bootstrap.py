"""前端高亮引导脚本的边界：哪些代码块交给 hljs，哪些故意不动。

这里测的是**注入的 JS 源码**，不是渲染效果——沙盒里没有浏览器，
DOM 行为测不到。所以断言落在选择器与产物结构上：选择器决定了哪些节点
会被 hljs 处理，是"没指定语种却被染色"这类 bug 的唯一防线。
"""
from __future__ import annotations

import re

from md2html.assets import SCOPE_CLASS, highlight_bootstrap
from md2html.core import RenderOptions, convert

SCRIPT = highlight_bootstrap()
_BODY = f'<div class="{SCOPE_CLASS}">'


def _selector() -> str:
    # 选择器内部用的是单引号，外层是双引号，所以按双引号切
    m = re.search(r"querySelectorAll\((.+?)\)", SCRIPT)
    assert m is not None, f"引导脚本里找不到 querySelectorAll 调用：\n{SCRIPT}"
    raw = m.group(1).strip()
    # 取 JS 字符串字面量的内容，去掉它的定界引号
    return raw[1:-1] if len(raw) > 1 and raw[0] == raw[-1] in "\"'" else raw


def _code_open_tag(src: str) -> str:
    body = convert(src).split(_BODY)[1]
    m = re.search(r"<code([^>]*)>", body)
    assert m is not None, body
    return m.group(1)


def test_selector_is_scoped_to_our_output():
    """选择器必须收在本工具的作用域内，否则会去染宿主页面的代码块。"""
    assert _selector().startswith(f".{SCOPE_CLASS} ")


def test_selector_requires_language_class():
    """回归：原先选择器是 `pre>code`，hljs 对无语种的代码块会自动猜语言，
    裸 ``` 与缩进代码块因此被莫名染色。现在必须要求 language-* 类。
    """
    sel = _selector()
    assert re.search(r"\[class\*=['\"]?language-", sel), (
        f"选择器没按语种过滤：{sel}"
    )


def test_selector_string_delimiters_do_not_collide():
    """回归：选择器曾写成 '...[class*='language-']'，外内都是单引号，
    JS 字符串在 [class*=' 处提前闭合，整段脚本语法错误、代码块全不着色。

    本文件其它断言用正则匹配源码，对这类词法错误完全无感（当初就是
    7 条全绿而 node --check 报错）。这里按 JS 的引号规则切一刀：
    定界引号必须在**末尾**，中间不得再出现同一个引号。
    """
    # 只吃到字符串字面量为止：用 [^)] 且非贪婪，避免把后面的
    # .forEach(function(el){...}) 一起吞进来（贪心的 .+ 会截到行尾的 }）
    m = re.search(r"querySelectorAll\(\s*([^)]+?)\)\s*\.", SCRIPT)
    assert m is not None, SCRIPT
    raw = m.group(1).strip()
    quote = raw[0]
    assert quote in "\"'", f"选择器不是字符串字面量：{raw}"
    assert raw[-1] == quote, f"字符串未在末尾闭合，引号提前撞上了：{raw}"
    body = raw[1:-1]
    assert quote not in body, f"选择器内部出现了定界引号 {quote}：{body}"
    assert "language-" in body


def test_bare_fence_has_no_language_class():
    """mistune 对无 info string 的围栏不写 language-* —— 这是选择器能
    区分"用户指没指定语种"的前提。它若变了，上面的过滤就失效。
    """
    assert "language-" not in _code_open_tag("```\nx=1\n```\n")


def test_indented_code_has_no_language_class():
    assert "language-" not in _code_open_tag("    indented = 1\n")


def test_fenced_code_with_lang_keeps_language_class():
    """指定语种的代码块必须仍带 language-*，否则会被新选择器漏掉。"""
    assert "language-python" in _code_open_tag("```python\nx=1\n```\n")


def test_unknown_language_still_matches_selector():
    """未登记的语种名也照常带类，交给 hljs 自己退成纯文本——不阻断。"""
    assert "language-no-such-lang-xyz" in _code_open_tag(
        "```no-such-lang-xyz\nx=1\n```\n"
    )


def test_bootstrap_injected_in_full_mode():
    html = convert("# t\n```\nx\n```\n", RenderOptions(full_document=True))
    assert _selector() in html
