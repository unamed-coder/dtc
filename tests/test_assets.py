"""CDN 资源注入的测试。

历史上这里有一组联网核对 SRI 的测试；SRI 按用户要求去掉后改成现在的
断言：产物里不出现 integrity/crossorigin，且 KaTeX 的加载顺序正确。
"""

from __future__ import annotations

from dtc.assets import (
    KATEX_CSS,
    KATEX_JS,
    KATEX_MHCHEM_JS,
    MERMAID_ESM,
    build_head,
    build_tail,
)


def test_head_has_no_sri_attributes():
    """去掉 SRI 后不应残留 integrity / crossorigin。"""
    head = build_head()
    assert "integrity=" not in head
    assert "crossorigin" not in head


def test_katex_assets_present_and_ordered():
    """样式表先于本体，本体先于 mhchem 扩展。

    mhchem 的 UMD 包装要从全局 window.katex 上注册 \\ce / \\pu 宏；
    defer 脚本按文档顺序执行，顺序反了化学式会静默退化成红字原文。
    """
    head = build_head()
    assert head.index(KATEX_CSS) < head.index(KATEX_JS) < head.index(KATEX_MHCHEM_JS)
    assert '<script src="' + KATEX_MHCHEM_JS + '" defer></script>' in head


def test_katex_auto_render_not_loaded():
    """回归：不得引入 auto-render 扩展。

    auto-render 靠扫描文本里的 $...$ 工作，而 math.py 产出的 .math 节点
    文本已剥掉定界符，它必然零命中、公式静默不渲染。曾因此整站公式
    全废且无任何报错。前端改用 katex.render() 逐节点渲染后，
    这个扩展既无用又有误导性，必须从产物里彻底消失。
    """
    head = build_head()
    assert "auto-render" not in head


def test_katex_assets_same_version():
    """CSS 与 JS 必须指向同一 KaTeX 版本，混版会出难以定位的排版错位。"""
    versions = {
        u.split("/katex@")[1].split("/")[0]
        for u in (KATEX_CSS, KATEX_JS, KATEX_MHCHEM_JS)
    }
    assert len(versions) == 1, f"KaTeX 资源版本不一致: {versions}"


def test_mhchem_contrib_is_the_katex_extension():
    """回归：\\ce 属于 contrib/mhchem，不是 auto-render，也不是别的包。"""
    assert "/contrib/mhchem.min.js" in KATEX_MHCHEM_JS
    assert "auto-render" not in KATEX_MHCHEM_JS
    assert "katex@" in KATEX_MHCHEM_JS
    assert KATEX_MHCHEM_JS in build_head()


def test_katex_bootstrap_is_valid_js_shape():
    """引导脚本必须是用 katex.render 逐节点渲染的形态。"""
    tail = build_tail()
    assert "querySelectorAll('.math')" in tail
    assert "katex.render(" in tail
    # 回归：定界符方案已废弃，产物里不该再有扫描用的定界符表
    assert '"left"' not in tail
    # f-string 残留 "{{" 会让整段脚本语法错误
    assert "{{" not in tail


def test_mermaid_esm_is_module_url():
    assert MERMAID_ESM.endswith(".mjs")
    assert MERMAID_ESM.startswith("https://")
    tail = build_tail()
    assert 'type="module"' in tail
    assert MERMAID_ESM in tail

def test_builtin_theme_name_is_treated_as_plain_path():
    """回归：--style obsidian 曾是"必然失败的假开关"。

    历史上 BUILTIN_THEMES={"obsidian"} 指向从未创建的 styles/ 目录，
    命中后只记 WARNING 就跳过，产物没主题而退出码仍是 0，help 还写着
    它可用。现在"主题名"这一类已删除：不带协议前缀的串一律按本地路径
    走 <link> 回退分支，与 --style-sheets 语义一致。
    """
    base = build_head()
    head = build_head(styles=("obsidian",))
    assert 'href="obsidian"' in head, head
    # 相对基线只多出这一个 <link>，没有被静默吞掉也没有变出别的东西
    assert head.count("<link") == base.count("<link") + 1


def test_builtin_theme_constants_are_gone():
    """常量被删而非改名：防止有人重新加回一个指向不存在目录的名字表。"""
    import dtc.assets as a
    assert not hasattr(a, "BUILTIN_THEMES")
    assert not hasattr(a, "THEMES_DIR")


def test_style_url_and_path_still_work():
    base = build_head()
    head = build_head(styles=("https://x.test/a.css", "//cdn.test/b.css"))
    assert 'href="https://x.test/a.css"' in head
    assert 'href="//cdn.test/b.css"' in head
    assert head.count("<link") == base.count("<link") + 2


def test_style_local_file_is_inlined(tmp_path):
    css = tmp_path / "t.css"
    css.write_text("body{color:rebeccapurple}", encoding="utf-8")
    head = build_head(styles=(str(css),))
    assert "rebeccapurple" in head
    assert f'href="{css}"' not in head
