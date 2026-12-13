"""core.convert 的单元测试：不碰 CLI，不碰文件系统。"""

from __future__ import annotations

import pytest

from md2html.core import DEFAULT_PLUGINS, RenderOptions, convert, wrap_document


def test_heading_and_inline():
    html = convert("# 标题\n\n段落里有 **粗体** 和 `code`。")
    assert "<h1>标题</h1>" in html
    assert "<strong>粗体</strong>" in html
    assert "<code>code</code>" in html


def test_fenced_code_keeps_language_class():
    html = convert("```python\nprint(1)\n```")
    assert 'class="language-python"' in html
    assert "print(1)" in html


def test_table_plugin_enabled_by_default():
    src = "| a | b |\n| - | -: |\n| 1 | 2 |\n"
    html = convert(src)
    assert "<table>" in html
    assert "<th" in html
    assert 'text-align:right' in html


def test_task_list_renders_checkbox():
    html = convert("- [x] done\n- [ ] todo\n")
    assert html.count('type="checkbox"') == 2
    assert "checked" in html


def test_strikethrough():
    assert "<del>old</del>" in convert("~~old~~")


def test_footnote():
    html = convert("正文[^1]\n\n[^1]: 注释\n")
    assert "footnote-ref" in html
    assert "注释" in html


def test_escape_html_keeps_raw_tags_by_default():
    assert "<div>raw</div>" in convert("<div>raw</div>")


def test_escape_html_option_escapes_raw_tags():
    html = convert("<div>raw</div>", RenderOptions(escape=True))
    assert "<div>" not in html
    assert "&lt;div&gt;" in html


def test_hard_wrap_inserts_br():
    html = convert("第一行\n第二行", RenderOptions(hard_wrap=True))
    assert "<br" in html
    plain = convert("第一行\n第二行")
    assert "<br" not in plain


def test_document_is_wellformed_shell():
    html = convert("# hi", RenderOptions(title="我的文档"))
    assert html.startswith("<!DOCTYPE html>")
    assert "<title>我的文档</title>" in html
    assert "<h1>hi</h1>" in html
    assert html.rstrip().endswith("</html>")


def test_title_is_escaped():
    html = wrap_document("", "<script>alert(1)</script>")
    assert "<title>&lt;script&gt;" in html
    assert "<script>alert(1)</script>" not in html


def test_empty_input_is_safe():
    """空输入不炸。"""
    assert isinstance(convert(""), str)
    assert isinstance(convert(""), str)


def test_unclosed_fence_does_not_raise():
    # mistune 对畸形输入应当降级而不是抛异常
    assert isinstance(convert("```python\n未闭合"), str)


@pytest.mark.parametrize("name", ["table", "strikethrough", "task_lists", "footnotes"])
def test_expected_plugins_are_declared(name):
    assert name in DEFAULT_PLUGINS
