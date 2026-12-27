"""build 的站点模式：静态服务器根目录、本地资源、目录树索引、wiki 链接。

只验证「生成了什么内容」：不开端口、不监听、不发起任何网络请求。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dtc import core
from dtc.cli import app
from dtc.links import WikiResolver, rewrite_wiki_links
from dtc.site import ASSET_DIRNAME, asset_base_for, site_head, site_tail, write_index

runner = CliRunner()


@pytest.fixture(autouse=True)
def _cwd(tmp_path: Path, monkeypatch):
    """批量模式以 cwd 为源目录、配置也从 cwd 向上找。"""
    monkeypatch.chdir(tmp_path)


def _outside(tmp_path: Path) -> Path:
    """用同级的独立目录，让产物树与源树分开，便于逐项核对。"""
    return tmp_path.parent / (tmp_path.name + "-site")


def _config(tmp_path: Path, body: str = "") -> None:
    (tmp_path / "dtc.toml").write_text(body or "output = \"dist\"\n", encoding="utf-8")


def _site_config(tmp_path: Path, extra: str = "") -> Path:
    out = _outside(tmp_path)
    (tmp_path / "dtc.toml").write_text(
        f'output = "{out.as_posix()}"\nrecursive = true\n' + extra, encoding="utf-8"
    )
    return out


def _md(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _build(*extra: str):
    return runner.invoke(app, ["build", "--no-progress", *extra])


@pytest.fixture
def site_project(tmp_path: Path) -> Path:
    """带一层子目录的小仓库，页面里含各种 wiki 链接写法。"""
    _site_config(tmp_path)
    _md(tmp_path / "a.md", "# A\n\n见 [[b]]、[[notes/c]]、[[a#top]] 与 [[nope]]。\n")
    _md(tmp_path / "b.md", "# B\n\n回 [[a|首页]]，外链 [[https://example.com/x?y=1&z=2|例子]]。\n")
    _md(tmp_path / "notes" / "c.md", "# C\n\n看 [[a]]、[[b|别名]]、[[c]]、[[nope#frag]]。\n")
    return tmp_path


# ---------- 产物根目录与资源落地 ----------


def test_output_is_server_root_with_index(site_project: Path):
    res = _build()
    assert res.exit_code == 0, res.output
    root = _outside(site_project)
    assert (root / "index.html").exists()
    assert (root / "a.html").exists()
    assert (root / "notes" / "c.html").exists()
    assert (root / ASSET_DIRNAME).is_dir()


def test_all_frontend_assets_are_local(site_project: Path):
    """CDN 依赖全部落地，构建期不需要联网、产物不依赖外网。"""
    assert _build().exit_code == 0
    a = _outside(site_project) / ASSET_DIRNAME
    for name in ("dtc.css", "bootstrap.js", "mermaid-bootstrap.mjs",
                 "katex.min.css", "katex.min.js", "mhchem.min.js",
                 "highlight.min.js", "mermaid.esm.min.mjs"):
        assert (a / name).is_file(), name
    assert (a / "themes" / "github-dark.min.css").is_file()
    assert len(list((a / "fonts").glob("*.woff2"))) > 0
    # KaTeX 的 CSS 引用的是同目录 fonts/，随包拷过来才能离线显示公式
    assert "fonts/KaTeX_Main-Regular.woff2" in (a / "katex.min.css").read_text(encoding="utf-8")


def _esm_closure(root: Path, entry: Path) -> set[Path]:
    """从入口开始递归收集所有相对 import 的目标，模拟浏览器的 ESM 解析。"""
    spec = re.compile(r'(?:from\s*|import\s*\(?\s*)["\']([^"\']+)["\']')
    seen: set[Path] = set()
    queue = [entry.resolve()]
    while queue:
        p = queue.pop()
        if p in seen:
            continue
        # 不存在的目标也要留在闭包里，交给调用方断言「浏览器会 404」
        seen.add(p)
        if not p.is_file():
            continue
        for s in spec.findall(p.read_text(encoding="utf-8", errors="replace")):
            if s.startswith("."):
                queue.append((p.parent / s).resolve())
    return seen


def test_mermaid_esm_chunks_are_complete(site_project: Path):
    """回归：mermaid.esm.min.mjs 只是入口，54+ 个分片必须一起落地。

    曾经只拷了入口，浏览器 import ./chunks/mermaid.esm.min/chunk-*.mjs
    拿到 404 回退的 index.html（text/html），整个 Mermaid 全部 not found。
    这里按浏览器实际解析方式走一遍依赖闭包，任何缺失的分片都会立刻暴露。
    """
    assert _build().exit_code == 0
    a = _outside(site_project) / ASSET_DIRNAME
    entry = a / "mermaid.esm.min.mjs"
    chunk_dir = a / "chunks" / "mermaid.esm.min"
    assert chunk_dir.is_dir()
    assert (chunk_dir / "chunk-STOV2HOB.mjs").is_file()

    closure = _esm_closure(a, entry)
    assert len(closure) > 50, f"ESM 依赖闭包异常地小：{len(closure)}"
    missing = [p for p in closure if not p.is_file()]
    assert not missing, f"浏览器会请求到不存在的文件：{missing[:5]}"
    # 所有解析目标都必须还在服务器根目录内，不能越出 _dtc/ 指向别处
    assert all(a.resolve() in p.parents for p in closure)

    # 引导模块自身的 import 也必须闭合
    boot = a / "mermaid-bootstrap.mjs"
    assert _esm_closure(a, boot) <= set(closure | {boot.resolve()})


def test_pages_reference_files_not_inline_css_js(site_project: Path):
    assert _build().exit_code == 0
    root = _outside(site_project)
    for page in (root / "a.html", root / "b.html", root / "notes" / "c.html"):
        text = page.read_text(encoding="utf-8")
        assert "<style>" not in text and "<script>" not in text
        assert '<link rel="stylesheet" href="' in text
        assert "unpkg.com" not in text
        assert "cdn-assets@" not in text
        assert "<!DOCTYPE html>" in text


def test_nested_page_uses_relative_asset_base(site_project: Path):
    assert _build().exit_code == 0
    top = (_outside(site_project) / "a.html").read_text(encoding="utf-8")
    nested = (_outside(site_project) / "notes" / "c.html").read_text(encoding="utf-8")
    assert '_dtc/dtc.css' in top
    assert '../_dtc/dtc.css' in nested
    assert '../_dtc/bootstrap.js' in nested
    # 相对路径必须真的能解析到资源文件
    for rel in re.findall(r'(?:href|src)="((?:\.\./)*_dtc/[^"]+)"', nested):
        assert (_outside(site_project) / "notes" / rel).resolve().exists(), rel


def test_mhchem_is_local_and_loaded_between_katex_and_bootstrap(site_project: Path):
    """\\ce / \\pu 靠 contrib/mhchem.min.js 注册；本地文件 + 正确 defer 顺序。"""
    assert _build().exit_code == 0
    root = _outside(site_project)
    assert (root / ASSET_DIRNAME / "mhchem.min.js").is_file()
    assert "unpkg.com" not in (root / "a.html").read_text(encoding="utf-8")
    text = (root / "a.html").read_text(encoding="utf-8")
    assert '<script src="_dtc/katex.min.js" defer></script>' in text
    assert '<script src="_dtc/mhchem.min.js" defer></script>' in text
    assert text.index('src="_dtc/katex.min.js"') < text.index('src="_dtc/mhchem.min.js"')
    assert text.index('src="_dtc/mhchem.min.js"') < text.index('src="_dtc/bootstrap.js"')
    # 子目录页面的相对引用也要能解析到真实文件
    nested = (root / "notes" / "c.html").read_text(encoding="utf-8")
    assert '<script src="../_dtc/mhchem.min.js" defer></script>' in nested


def test_bootstrap_script_is_local_and_matches_inline_logic(site_project: Path):
    from dtc import assets

    assert _build().exit_code == 0
    boot = (_outside(site_project) / "_dtc" / "bootstrap.js").read_text(encoding="utf-8")
    assert boot == assets.katex_bootstrap_js() + assets.highlight_bootstrap_js()
    mermaid_boot = (_outside(site_project) / "_dtc" / "mermaid-bootstrap.mjs").read_text(encoding="utf-8")
    assert "./mermaid.esm.min.mjs" in mermaid_boot
    assert "unpkg.com" not in mermaid_boot


def test_highlight_none_omits_hljs_assets(site_project: Path):
    _site_config(site_project, 'highlight = "none"\n')
    assert _build().exit_code == 0
    text = (_outside(site_project) / "a.html").read_text(encoding="utf-8")
    assert "highlight.min.js" not in text
    assert "themes/" not in text
    boot = (_outside(site_project) / "_dtc" / "bootstrap.js").read_text(encoding="utf-8")
    assert "highlightElement" not in boot
    assert "katex.render" in boot


def test_user_styles_are_copied_and_urls_stay_external(site_project: Path):
    css = _md(site_project / "theme.css", "body{color:red}")
    assert css.is_file()
    _site_config(site_project, 'styles = ["theme.css", "https://example.com/x.css"]\n')
    assert _build().exit_code == 0
    text = (_outside(site_project) / "a.html").read_text(encoding="utf-8")
    assert '<link rel="stylesheet" href="_dtc/user-0.css">' in text
    assert '<link rel="stylesheet" href="https://example.com/x.css">' in text
    assert "color:red" in (_outside(site_project) / "_dtc" / "user-0.css").read_text(encoding="utf-8")


def test_site_root_inside_source_is_stable(tmp_path: Path):
    """服务器根目录放在仓库内：预置陈旧产物 + 连跑两次，不自我放大。"""
    _config(tmp_path, 'output = "site"\nrecursive = true\n')
    root = tmp_path / "site"
    root.mkdir()
    (root / "stale.md").write_text("# STALE\n", encoding="utf-8")
    (root / "stale.html").write_text("stale", encoding="utf-8")
    _md(tmp_path / "a.md", "# A\n")
    _md(tmp_path / "notes" / "b.md", "# B\n")

    for _ in range(2):
        res = _build()
        assert res.exit_code == 0, res.output
        assert "written: 2 个文件" in res.output
        assert (root / "a.html").exists() and (root / "notes" / "b.html").exists()
        assert (root / "index.html").exists()
        assert (root / "_dtc" / "dtc.css").exists()
        assert "STALE" not in (root / "index.html").read_text(encoding="utf-8")
    assert not (root / "stale.html.html").exists()
    # 页面里的资源引用应指向站点根下的 _dtc/，而不是被误判成源内某处
    assert 'href="_dtc/dtc.css"' in (root / "a.html").read_text(encoding="utf-8")


def test_empty_build_does_not_create_server_root(tmp_path: Path):
    """空输入沿用既有承诺：不凭空建出服务器目录。"""
    _config(tmp_path)
    res = _build()
    assert res.exit_code == 0, res.output
    assert "nothing to convert" in res.output
    assert not (tmp_path / "dist").exists()


def test_single_mode_stays_inline_and_gets_no_index(tmp_path: Path):
    """临时模式不变：仍内联 CSS/JS，且不在服务器根目录造索引。"""
    f = _md(tmp_path / "a.md", "# A\n")
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 0, res.output
    text = (tmp_path / "dist" / "single" / "a.html").read_text(encoding="utf-8")
    assert "<style>" in text and "<script>" in text
    assert not (tmp_path / "dist" / "index.html").exists()


# ---------- 目录树索引 ----------


def test_index_is_bare_html_with_clickable_tree(site_project: Path):
    assert _build().exit_code == 0
    text = (_outside(site_project) / "index.html").read_text(encoding="utf-8")
    assert text.startswith("<!DOCTYPE html>")
    assert "<style>" not in text and "<script" not in text
    assert "<ul>" in text
    for href in ("a.html", "b.html", "notes/c.html", "index.html"):
        assert f'<a href="{href}">' in text, href
    assert "notes/" in text
    # 资源目录不该混进内容目录树
    assert ASSET_DIRNAME not in text


def test_index_links_point_to_existing_files(site_project: Path):
    assert _build().exit_code == 0
    root = _outside(site_project)
    text = (root / "index.html").read_text(encoding="utf-8")
    for href in re.findall(r'<a href="([^"]+)">', text):
        assert (root / href).is_file(), href


def test_index_tree_escapes_names(tmp_path: Path):
    """目录名含 HTML 特殊字符时不能把标签注入索引。"""
    out = tmp_path / "out"
    out.mkdir()
    write_index(out, [out / "a<b>.html"], title="a&b")
    text = (out / "index.html").read_text(encoding="utf-8")
    assert "<title>a&amp;b</title>" in text
    assert "a&lt;b&gt;.html" in text
    assert "<a<b>" not in text


# ---------- wiki 链接 ----------


def test_wiki_links_resolve_relative_to_build_tree(site_project: Path):
    assert _build().exit_code == 0
    root = _outside(site_project)
    def links(page: str) -> list[str]:
        return re.findall(r'<a href="([^"]+)">([^<]*)</a>',
                          (root / page).read_text(encoding="utf-8"))
    assert ("b.html", "b") in links("a.html")
    assert ("notes/c.html", "notes/c") in links("a.html")
    assert ("a.html#top", "a") in links("a.html")
    assert ("nope.html", "nope") in links("a.html")
    assert ("https://example.com/x?y=1&amp;z=2", "例子") in links("b.html")
    assert ("a.html", "首页") in links("b.html")
    # 子目录里的页面按自身位置算相对路径
    nested = links("notes/c.html")
    assert ("../a.html", "a") in nested
    assert ("../b.html", "别名") in nested
    assert ("c.html", "c") in nested
    assert ("nope.html#frag", "nope") in nested


def test_wiki_links_skipped_in_code(site_project: Path):
    _md(site_project / "fence.md",
        "# F\n\n```\n[[fenced]]\n```\n\n行内 `[[inline]]`，缩进：\n\n    [[indented]]\n\n[[real]]\n")
    assert _build().exit_code == 0
    text = (_outside(site_project) / "fence.html").read_text(encoding="utf-8")
    assert "<code>[[fenced]]" in text
    assert "<code>[[inline]]</code>" in text
    assert "<code>[[indented]]</code>" in text
    assert '<a href="real.html">' in text


def test_unresolved_wiki_target_is_logged(site_project: Path, dtc_log_dir):
    assert _build().exit_code == 0
    lines = (dtc_log_dir / "dtc.log").read_text(encoding="utf-8")
    assert "wiki 链接目标不在构建树里" in lines
    assert "nope" in lines


def test_wiki_link_inside_frontmatter_is_stripped(site_project: Path):
    """Frontmatter 在 wiki 改写之前就被剥掉，元数据里的 [[]] 不产链接。"""
    _md(site_project / "fm.md", "---\ntitle: [[不要出现]]\n---\n# 正文\n\n[[a]]\n")
    assert _build().exit_code == 0
    text = (_outside(site_project) / "fm.html").read_text(encoding="utf-8")
    assert "不要出现" not in text
    assert '<a href="a.html">' in text


# ---------- 纯函数层 ----------


def test_rewrite_wiki_links_preserves_line_endings_and_code():
    src = "见 [[a]] 与 `[[b]]`\r\n```\r\n[[c]]\r\n```\r\n[[d|x]]\r\n"
    out = rewrite_wiki_links(src, lambda t: t + ".html")
    assert "\r\n" in out
    assert "[a](<a.html>)" in out
    assert "`[[b]]`" in out
    assert "[[c]]" in out
    assert "[x](<d.html>)" in out


def test_rewrite_wiki_links_keeps_protocol_urls():
    out = rewrite_wiki_links("[[https://example.com/a?x=1&y=2|链接]]", lambda t: t + ".html")
    assert "[链接](<https://example.com/a?x=1&y=2>)" in out


def test_rewrite_wiki_links_encodes_spaces_in_path():
    out = rewrite_wiki_links("[[hello world]]", lambda t: t + ".html")
    assert out == "[hello world](<hello%20world.html>)"


def test_wiki_resolver_uses_relative_paths(tmp_path: Path):
    pairs = [
        (tmp_path / "a.md", tmp_path / "dist" / "a.html"),
        (tmp_path / "notes" / "b.md", tmp_path / "dist" / "notes" / "b.html"),
    ]
    top = WikiResolver(pairs, tmp_path, tmp_path / "a.md")
    assert top("b") == "notes/b.html"
    assert top("notes/b.md") == "notes/b.html"
    assert top("a#x") == "a.html#x"
    nested = WikiResolver(pairs, tmp_path, tmp_path / "notes" / "b.md")
    assert nested("a") == "../a.html"
    assert nested("b") == "b.html"


def test_wiki_resolver_unknown_target_falls_back(tmp_path: Path):
    pairs = [(tmp_path / "a.md", tmp_path / "dist" / "a.html")]
    r = WikiResolver(pairs, tmp_path, tmp_path / "a.md")
    assert r("missing") == "missing.html"
    assert r("missing#frag") == "missing.html#frag"


def test_asset_base_for_pages_at_any_depth(tmp_path: Path):
    root = tmp_path / "dist"
    assert asset_base_for(root, root / "a.html") == "_dtc"
    assert asset_base_for(root, root / "deep" / "x.html") == "../_dtc"
    assert asset_base_for(root, root / "deep" / "deeper" / "x.html") == "../../_dtc"


def test_site_head_and_tail_have_no_inline_code():
    head = site_head("../_dtc", "github-dark", ("user-0.css", "https://e/x.css"))
    tail = site_tail("../_dtc", "github-dark")
    assert "<style>" not in head and "<script>" not in head
    assert head.count("<link") == 5
    assert '<link rel="stylesheet" href="https://e/x.css">' in head
    assert tail.count("<script") == 5  # katex / mhchem / highlight / bootstrap / mermaid ESM
    assert all("src=" in line for line in tail.splitlines())


def test_core_convert_supports_site_mode_without_inline():
    html = core.convert("# hi", core.RenderOptions(asset_base="_dtc"))
    assert "<style>" not in html and "<script>" not in html
    assert '<link rel="stylesheet" href="_dtc/dtc.css">' in html
