"""模板层：位置/关键字/默认/不限量传参、嵌套、上下文、三条调用路径。

只验证「生成了什么内容」：不开端口、不监听、不发起任何网络请求。
模板目录固定叫 templates（不带下划线），与 dtc.toml 同级平放。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from dtc import core
from dtc.cli import app
from dtc.config import ConfigError, load_config
from dtc.diagnose import check_repository
from dtc.template import (
    DEFAULT_FUEL,
    TemplateRenderError,
    build_environment,
    make_renderer,
    page_context,
)

runner = CliRunner()


@pytest.fixture(autouse=True)
def _cwd(tmp_path: Path, monkeypatch):
    """build 以 cwd 为源目录、配置也从 cwd 向上找。"""
    monkeypatch.chdir(tmp_path)


def _outside(tmp_path: Path) -> Path:
    return tmp_path.parent / (tmp_path.name + "-site")


def _config(tmp_path: Path, extra: str = "") -> Path:
    out = _outside(tmp_path)
    (tmp_path / "dtc.toml").write_text(
        f'output = "{out.as_posix()}"\nrecursive = true\n' + extra, encoding="utf-8"
    )
    return out


def _tpl(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / "templates" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _md(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _build(*extra: str):
    return runner.invoke(app, ["build", "--no-progress", *extra])


def _env(*dirs: Path):
    return build_environment(list(dirs))


def _render(env, src: str, **ctx) -> str:
    return make_renderer(env, ctx)(src)


# ---------- 环境与薄层定界符 ----------


def test_missing_template_dir_is_not_an_error(tmp_path: Path):
    """裸仓库不必先建空文件夹：不存在的搜索路径直接跳过。"""
    env = _env(tmp_path / "templates")
    assert _render(env, "# Hello\n") == "# Hello\n"


def test_plain_markdown_passes_through_byte_identical(tmp_path: Path):
    """薄层定界符不跟既有语法抢字符，末尾换行也不被吞掉。"""
    env = _env(tmp_path / "templates")
    src = (
        "# 标题\n\n公式 $x^2$ 与 $$E=mc^2$$、{{ 普通花括号 }}、"
        "[[a]]、{% raw %}、`{{tpl` 之外的东西\n"
    )
    assert _render(env, src) == src


def test_custom_delimiters_only_pick_up_tpl_prefix(tmp_path: Path):
    env = _env(tmp_path / "templates")
    assert _render(env, "{{ 原样 }} 与 {{tpl: 1 + 2 }}") == "{{ 原样 }} 与 3"
    assert _render(env, "{#tpl 注释 #}正文") == "正文"


def test_markdown_output_is_not_html_escaped(tmp_path: Path):
    """模板产出的 Markdown/HTML 标签要原样进 mistune，不能被自动转义。"""
    env = _env(tmp_path / "templates")
    assert _render(env, '{{tpl: "<b>&**粗**" }}') == "<b>&**粗**"


def test_environment_rejects_path_traversal(tmp_path: Path):
    """load_from_path 挡住模板名里的 .. 与反斜杠。"""
    _tpl(tmp_path, "ok.j2", "OK")
    _tpl(_outside(tmp_path), "secret.j2", "SECRET")
    env = _env(tmp_path / "templates")
    with pytest.raises(TemplateRenderError):
        _render(env, '{%tpl include "../secret.j2" %}')
    with pytest.raises(TemplateRenderError):
        _render(env, '{%tpl include "sub\\ok.j2" %}')


def test_fuel_guards_recursive_include(tmp_path: Path):
    """互相 include 的模板不会无限渲染下去。"""
    _tpl(tmp_path, "loop.j2", 'X{%tpl include "loop.j2" %}')
    env = build_environment([tmp_path / "templates"], fuel=200)
    with pytest.raises(TemplateRenderError) as exc:
        _render(env, '{%tpl include "loop.j2" %}')
    assert "模板展开失败" in str(exc.value)
    assert DEFAULT_FUEL > 200


# ---------- 四类传参 ----------


def test_positional_keyword_and_default_args(tmp_path: Path):
    _tpl(tmp_path, "ui.j2", '{%tpl macro note(title, tone="tip") %}'
         '[!{{tpl: tone }}] {{tpl: title }}{%tpl endmacro %}')
    env = _env(tmp_path / "templates")
    src = ('{%tpl import "ui.j2" as ui %}'
           '{{tpl: ui.note("位置", tone="warning") }}\n'
           '{{tpl: ui.note("默认色调") }}')
    out = _render(env, src)
    assert "[!warning] 位置" in out
    assert "[!tip] 默认色调" in out


def test_unbounded_args_via_collection(tmp_path: Path):
    """MiniJinja 没有语法级 varargs：用 items=[...]/opts={...} 装任意多项。"""
    _tpl(tmp_path, "ui.j2",
         '{%tpl macro tags(name, items=[], opts={}) %}'
         '{{tpl: name }}:{%tpl for it in items %} {{tpl: it }}{%tpl endfor %}'
         '/{{tpl: opts | length }}{%tpl endmacro %}')
    env = _env(tmp_path / "templates")
    src = ('{%tpl import "ui.j2" as ui %}'
           '{{tpl: ui.tags("零") }}|'
           '{{tpl: ui.tags("多", ["a","b","c","d","e"], {"x":1,"y":2}) }}')
    assert "零:/0|多: a b c d e/2" in _render(env, src)


def test_macro_varargs_is_rejected_with_clear_error(tmp_path: Path):
    """把引擎边界钉住：真写 *args 会当场语法错，而不是静默变行为。"""
    env = _env(tmp_path / "templates")
    with pytest.raises(TemplateRenderError) as exc:
        _render(env, '{%tpl macro m(a, *rest) %}x{%tpl endmacro %}')
    assert "SyntaxError" in str(exc.value)


# ---------- 嵌套 ----------


def test_nested_call_blocks_and_macro_interop(tmp_path: Path):
    _tpl(tmp_path, "ui.j2",
         '{%tpl macro a() %}A{{tpl: b() }}{%tpl endmacro %}'
         '{%tpl macro b() %}B{%tpl endmacro %}'
         '{%tpl macro box(title) %}<{{tpl: title }}>{{tpl: caller() }}'
         '</{{tpl: title }}>{%tpl endmacro %}')
    env = _env(tmp_path / "templates")
    src = ('{%tpl import "ui.j2" as ui %}'
           '{%tpl call ui.box("out") %}O'
           '{%tpl call ui.box("in") %}I{%tpl endcall %}{%tpl endcall %}'
           '{{tpl: ui.a() }}')
    out = _render(env, src)
    assert "<out>O<in>I</in></out>" in out
    assert out.rstrip().endswith("AB")


def test_include_and_import_across_multiple_dirs(tmp_path: Path):
    d1, d2 = tmp_path / "templates", tmp_path / "shared"
    d1.mkdir()
    (d1 / "ui.j2").write_text('{%tpl macro hi() %}HI{%tpl endmacro %}', encoding="utf-8")
    (d2 / "partials").mkdir(parents=True)
    (d2 / "partials" / "head.j2").write_text("## 头部\n", encoding="utf-8")
    env = _env(d1, d2)
    src = ('{%tpl include "partials/head.j2" %}'
           '{%tpl import "ui.j2" as ui %}{{tpl: ui.hi() }}')
    assert "## 头部" in _render(env, src)
    assert "HI" in _render(env, src)
    # 顺序即优先级：同名文件取先给的目录
    (d2 / "ui.j2").write_text('{%tpl macro hi() %}WRONG{%tpl endmacro %}', encoding="utf-8")
    assert "HI" in _render(build_environment([d1, d2]), src)


# ---------- 上下文与报错 ----------


def test_page_context_is_plain_data_with_page_relative_hrefs(tmp_path: Path):
    ctx = page_context(
        title="A", src=tmp_path / "a.md", dst=tmp_path / "site" / "notes" / "a.html",
        root=tmp_path,
        pages=[("A", tmp_path / "site" / "notes" / "a.html"),
               ("B", tmp_path / "site" / "b.html")],
        output_root=tmp_path / "site", asset_base="../_dtc",
    )
    assert ctx["page"] == {"title": "A", "src": "a.md", "out": "site/notes/a.html",
                           "asset_base": "../_dtc", "root": ".."}
    assert ctx["site"]["name"] == tmp_path.name
    assert ctx["site"]["pages"] == [
        {"title": "A", "href": "a.html"}, {"title": "B", "href": "../b.html"}
    ]


def test_context_is_usable_from_template(tmp_path: Path):
    env = _env(tmp_path / "templates")
    ctx = page_context(title="A", src=tmp_path / "a.md", dst=tmp_path / "o" / "a.html",
                       root=tmp_path, pages=[("B", tmp_path / "o" / "b.html")],
                       output_root=tmp_path / "o")
    out = _render(env, '{{tpl: page.title }}/{{tpl: site.name }}/'
                  '{%tpl for p in site.pages %}{{tpl: p.href }}{%tpl endfor %}', **ctx)
    assert out.startswith(f"A/{tmp_path.name}/b.html")


def test_template_error_has_kind_name_and_line(tmp_path: Path):
    env = _env(tmp_path / "templates")
    with pytest.raises(TemplateRenderError) as exc:
        _render(env, "line1\n{{tpl: nope_var }}\n")
    msg = str(exc.value)
    assert "模板展开失败" in msg and "UndefinedError" in msg and ":2" in msg


def test_page_context_without_site_tree_has_empty_pages(tmp_path: Path):
    ctx = page_context(title="x", src=tmp_path / "x.md", dst=tmp_path / "o" / "x.html",
                       root=tmp_path)
    assert ctx["page"]["root"] == "" and ctx["page"]["asset_base"] == ""
    assert ctx["site"]["pages"] == []


# ---------- 配置 ----------


def test_templates_config_resolves_relative_to_config_dir(tmp_path: Path):
    path = _write_config(tmp_path, 'templates = ["shared", "../global-tpl"]\n')
    cfg = load_config(path)
    assert cfg.templates == (tmp_path.resolve() / "shared",
                             tmp_path.resolve().parent / "global-tpl")


def _write_config(root: Path, text: str) -> Path:
    path = root / "dtc.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_config_rejects_bad_templates_values(tmp_path: Path):
    for body in ('templates = "ui"\n', 'templates = [""]\n',
                 'templates = [1]\n', 'templates = ["https://x/y"]\n'):
        with pytest.raises(ConfigError):
            load_config(_write_config(tmp_path, body))


def test_default_template_dir_is_templates(tmp_path: Path):
    cfg = load_config(_write_config(tmp_path, "recursive = true\n"))
    assert cfg.templates == (tmp_path.resolve() / "templates",)


def test_diagnose_exempts_default_templates_dir(tmp_path: Path):
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "ui.j2").write_text("x", encoding="utf-8")
    (tmp_path / "13").mkdir()
    report = check_repository(tmp_path)
    assert not any("templates" in str(issue.rel) for issue in report.issues)


# ---------- 三条调用路径 ----------


def test_batch_mode_expands_templates(tmp_path: Path):
    _config(tmp_path)
    _tpl(tmp_path, "ui.j2",
         '{%tpl macro note(title, tone="tip") %}'
         '> [!{{tpl: tone }}] {{tpl: title }}{%tpl endmacro %}')
    _md(tmp_path / "a.md",
        '{%tpl import "ui.j2" as ui %}\n{{tpl: ui.note("提醒", "warning") }}\n')
    res = _build()
    assert res.exit_code == 0, res.output
    page = (_outside(tmp_path) / "a.html").read_text(encoding="utf-8")
    assert 'data-callout="warning"' in page and "提醒" in page
    assert "{%tpl" not in page


def test_template_output_is_parsed_as_markdown_not_literal_text(tmp_path: Path):
    """展开发生在 mistune 之前：组件产出的 Markdown 要真的被渲染。"""
    _config(tmp_path)
    _tpl(tmp_path, "head.j2", "## 模板生成的标题\n\n**粗体**\n")
    _md(tmp_path / "a.md", '{%tpl include "head.j2" %}')
    assert _build().exit_code == 0
    page = (_outside(tmp_path) / "a.html").read_text(encoding="utf-8")
    assert "<h2>模板生成的标题</h2>" in page
    assert "<strong>粗体</strong>" in page


def test_template_generated_wiki_link_is_resolved(tmp_path: Path):
    """顺序守卫：模板在 wiki 之前，组件产出的 [[...]] 也会被按构建树解析。"""
    _config(tmp_path)
    _tpl(tmp_path, "link.j2", "见 [[b]]。\n")
    _md(tmp_path / "a.md", '{%tpl include "link.j2" %}')
    _md(tmp_path / "notes" / "b.md", "# B\n")
    assert _build().exit_code == 0
    page = (_outside(tmp_path) / "a.html").read_text(encoding="utf-8")
    assert 'href="notes/b.html"' in page


def test_nested_calls_survive_end_to_end(tmp_path: Path):
    _config(tmp_path)
    _tpl(tmp_path, "ui.j2",
         '{%tpl macro box(title) %}<{{tpl: title }}>{{tpl: caller() }}'
         '</{{tpl: title }}>{%tpl endmacro %}')
    _md(tmp_path / "a.md",
        '{%tpl import "ui.j2" as ui %}'
        '{%tpl call ui.box("out") %}外'
        '{%tpl call ui.box("in") %}内{%tpl endcall %}{%tpl endcall %}')
    assert _build().exit_code == 0
    page = (_outside(tmp_path) / "a.html").read_text(encoding="utf-8")
    assert "外" in page and "内" in page
    assert "{%tpl" not in page


def test_templates_dir_is_not_published(tmp_path: Path):
    _config(tmp_path)
    _tpl(tmp_path, "ui.j2", '{%tpl macro hi() %}HI{%tpl endmacro %}')
    _tpl(tmp_path, "nested.md", "# 不该被当成日记发布\n")
    _md(tmp_path / "a.md", "# A\n")
    assert _build().exit_code == 0
    root = _outside(tmp_path)
    assert not (root / "templates").exists()
    index = (root / "index.html").read_text(encoding="utf-8")
    assert 'href="templates/' not in index
    assert "nested.html" not in index


def test_custom_dirs_via_config(tmp_path: Path):
    _config(tmp_path, 'templates = ["shared/components"]\n')
    d = tmp_path / "shared" / "components"
    d.mkdir(parents=True)
    (d / "h.j2").write_text("## 来自 shared\n", encoding="utf-8")
    _md(tmp_path / "a.md", '{%tpl include "h.j2" %}')
    assert _build().exit_code == 0
    assert "<h2>来自 shared</h2>" in (_outside(tmp_path) / "a.html").read_text(encoding="utf-8")


def test_single_mode_uses_templates(tmp_path: Path):
    _config(tmp_path)
    _tpl(tmp_path, "h.j2", "## {{tpl: page.title }}\n")
    _md(tmp_path / "a.md", '{%tpl include "h.j2" %}')
    res = _build("a.md")
    assert res.exit_code == 0, res.output
    page = (_outside(tmp_path) / "single" / "a.html").read_text(encoding="utf-8")
    assert "<h2>a</h2>" in page


def test_library_convert_accepts_renderer(tmp_path: Path):
    env = build_environment([])
    r = make_renderer(env, {"x": "来自上下文"})
    html = core.convert('{{tpl: x }} **粗体**',
                        core.RenderOptions(template_renderer=r))
    assert "来自上下文 <strong>粗体</strong>" in html


def test_bad_template_syntax_isolates_one_file(tmp_path: Path):
    """文档里的模板错误属于该文件失败：退出 1，同批其它文件照常产出。"""
    _config(tmp_path)
    _md(tmp_path / "good.md", "# Good\n")
    _md(tmp_path / "bad.md", "{{tpl: undefined_thing }}\n")
    res = _build()
    assert res.exit_code == 1
    assert "模板展开失败" in res.output
    root = _outside(tmp_path)
    assert (root / "good.html").exists()
    assert not (root / "bad.html").exists()


def test_template_dir_that_is_a_file_fails_before_writing(tmp_path: Path):
    _config(tmp_path)
    (tmp_path / "templates").write_text("not a dir", encoding="utf-8")
    _md(tmp_path / "a.md", "# A\n")
    res = _build()
    assert res.exit_code == 2
    assert "不是目录" in res.output
    assert not (_outside(tmp_path) / "a.html").exists()
