"""渲染时忽略 YAML Frontmatter 的回归测试。

约定：Frontmatter 是笔记元数据，diagnose 负责校验其内容，build / convert
只发布它之后的正文。这里的重点不是"能剥掉一块标准 frontmatter"，而是
**不能误伤正文**：水平线、后文里的 --- 块、畸形 frontmatter 都要保持原样。

mistune 会把开头的 --- 当 <hr>，把结束 --- 当 Setext 下划线，于是字段行
变成 <h2>。这类泄漏只有真跑一遍 convert() 才看得见。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from dtc.cli import app
from dtc.core import RenderOptions, convert, strip_frontmatter
from dtc.logging import reset_cli_logging

runner = CliRunner()

#: 覆盖 YAML 里各种容易外泄的形态：字段值、引号、列表、井号行、公式
FM = """---
title: 发布流程
date: 261220Sun
tags: [origin, manual]
note: "# 这不是标题"
formula: $x^2$
---
"""


def _body(html: str) -> str:
    """只取作用域节点里的正文，避开 <head> 里的样式表文本干扰断言。"""
    return html.split('<div class="dtc">', 1)[1].rsplit("</div>", 1)[0]


# ---------------- 纯函数层：剥离规则 ----------------

def test_strip_standard_frontmatter():
    assert strip_frontmatter(FM + "# 正文\n") == "# 正文\n"


def test_strip_returns_original_when_no_frontmatter():
    for src in ("# 正文\n", "", "\n---\n不是开头\n", "正文\n\n---\n"):
        assert strip_frontmatter(src) == src


def test_strip_requires_closing_delimiter():
    """没有结束 --- 不是合法 Frontmatter：保守整篇保留，别静默吞掉开头。"""
    src = "---\ntitle: x\n\n# 正文\n"
    assert strip_frontmatter(src) == src


def test_strip_handles_bom():
    assert strip_frontmatter("\ufeff" + FM + "# 正文\n") == "# 正文\n"


def test_strip_handles_crlf_without_normalizing():
    src = "---\r\ntitle: x\r\n---\r\n# 正文\r\n"
    assert strip_frontmatter(src) == "# 正文\r\n"


def test_blank_line_after_delimiter_is_kept():
    """结束行之后的空行属于正文排版，不该被顺手删掉。"""
    assert strip_frontmatter(FM + "\n# 正文\n") == "\n# 正文\n"


def test_strip_empty_frontmatter():
    assert strip_frontmatter("---\n---\n正文\n") == "正文\n"


def test_strip_matches_diagnose_delimiter_rules():
    """.strip() 判定：与 parse_frontmatter 一样容忍分隔行的前后空白。"""
    assert strip_frontmatter(" --- \ntitle: x\n --- \n# 正文\n") == "# 正文\n"


# ---------------- 渲染层：不能泄漏、不能误伤 ----------------

def test_frontmatter_is_not_rendered():
    html = convert(FM + "# 正文\n\nhello\n")
    body = _body(html)
    assert "<h1>正文</h1>" in body
    assert "hello" in body
    # 关键回归：分隔线与字段名/值一个都不能出现在产物正文里
    assert "<hr" not in body
    assert "title:" not in body
    assert "发布流程" not in body
    assert "# 这不是标题" not in body
    assert "<h2>" not in body
    # frontmatter 里的 $x^2$ 也不该被 math 插件画成公式
    assert 'class="math' not in body


def test_frontmatter_content_does_not_become_title():
    """<title> 仍由 RenderOptions.title 决定，不受 frontmatter 的 title 影响。"""
    html = convert(FM + "# 正文\n", RenderOptions(title="我的站点"))
    assert "<title>我的站点</title>" in html
    assert "<title>发布流程</title>" not in html


def test_horizontal_rule_in_body_still_renders():
    """正文里的 --- 必须还是 <hr>，不能因为剥离逻辑被误删。"""
    html = convert(FM + "第一段\n\n---\n\n第二段\n")
    body = _body(html)
    assert "<hr" in body
    assert "第一段" in body and "第二段" in body


def test_later_delimiter_block_is_kept():
    """只有文档开头那一块算 Frontmatter；后文出现的不动。"""
    html = convert("# 开头\n\n---\ntitle: 后文\n---\n\n收尾\n")
    body = _body(html)
    assert "<h1>开头</h1>" in body
    assert "title: 后文" in body


def test_malformed_frontmatter_still_renders_conservatively():
    """缺少结束行时 diagnose 会报错；渲染层照原样出，不假装没问题。"""
    body = _body(convert("---\ntitle: x\n\n# 正文\n"))
    assert "<hr" in body          # 原来的 <hr> 还在，行为未变
    assert "title: x" in body


def test_frontmatter_only_document_is_safe():
    """整篇只有元数据：产物是合法空页面，不炸也不残留字段。"""
    html = convert(FM.rstrip() + "\n")
    assert html.startswith("<!DOCTYPE html>")
    assert "发布流程" not in _body(html)


def test_diagnose_parser_still_sees_frontmatter(tmp_path: Path):
    """渲染忽略 ≠ 诊断失效：frontmatter.parse_frontmatter 读的是同一份源文本。"""
    from dtc.frontmatter import parse_frontmatter

    src = FM + "# 正文\n"
    data, problems = parse_frontmatter(src)
    assert problems == []
    assert data["title"] == "发布流程"
    # 而交给渲染层的已经只剩正文
    assert strip_frontmatter(src) == "# 正文\n"


# ---------------- build 端到端 ----------------

@pytest.fixture(autouse=True)
def _isolate(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("DTC_TEST_CEILING", str(tmp_path_factory.mktemp("ceiling")))
    monkeypatch.setenv("DTC_LOG_DIR", str(tmp_path_factory.mktemp("logs")))
    yield
    reset_cli_logging()


def test_build_ignores_frontmatter_in_output(tmp_path: Path):
    (tmp_path / "dtc.toml").write_text('output = "dist"\n', encoding="utf-8")
    (tmp_path / "a.md").write_text(FM + "# 正文\n", encoding="utf-8")
    res = runner.invoke(app, ["build", str(tmp_path), "--no-progress"])
    assert res.exit_code == 0, res.output
    text = (tmp_path / "dist" / "a.html").read_text(encoding="utf-8")
    assert "<h1>正文</h1>" in text
    assert "<hr" not in _body(text)
    assert "发布流程" not in text
