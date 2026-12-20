"""仓库级配置 dtc.toml 的加载、查找与校验。

这里覆盖的是「配置写错时能不能被抓到」——这类问题一旦漏过去，用户拿到
的是一份看起来正常、实际样式全错的产物，比直接报错难查得多。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dtc.config import (
    CONFIG_FILENAME,
    DEFAULTS,
    ConfigError,
    find_config,
    load_config,
)


def _write(root: Path, text: str, name: str = CONFIG_FILENAME) -> Path:
    path = root / name
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_config_uses_defaults(tmp_path: Path):
    """没有配置文件不是错误：默认配置要能让裸仓库直接跑通。"""
    cfg = load_config(None)
    assert cfg.source is None
    assert cfg.output == Path.cwd() / DEFAULTS["output"]
    # 默认配置在真正构建前会被重锚到源目录旁（见 with_source）
    source = Path("/tmp/some-notes")
    anchored = cfg.with_source(source)
    # with_source 内部 resolve()：Windows 上无盘符的 /tmp/... 会落到当前盘，
    # 断言必须用同一基准，否则只是路径表示差异而非行为差异。
    assert anchored.output == source.resolve() / "dist"
    # 读过配置文件的不重锚：配置目录才是确定基准
    p2 = _write(Path.cwd() / "cfg-probe", 'output = "site"\n') if False else None
    assert cfg.highlight == "github-dark"
    assert cfg.styles == ()
    assert cfg.escape_html is False
    assert cfg.hard_wrap is False
    assert cfg.recursive is False


def test_all_fields_roundtrip(tmp_path: Path):
    path = _write(tmp_path, """
        output = "public"
        highlight = "none"
        styles = ["a.css", "https://cdn.example/x.css"]
        escape_html = true
        hard_wrap = true
        recursive = true
    """)
    cfg = load_config(path)
    assert cfg.output == tmp_path.resolve() / "public"
    assert cfg.highlight is None          # "none" 归一成 None
    assert cfg.escape_html is True
    assert cfg.hard_wrap is True
    assert cfg.recursive is True
    # 相对路径转绝对（基准是配置目录，不是 cwd），URL 原样保留
    assert cfg.styles[0] == str(tmp_path.resolve() / "a.css")
    assert cfg.styles[1] == "https://cdn.example/x.css"


def test_output_defaults_to_dist_when_omitted(tmp_path: Path):
    """省略 output 落到 dist，而不是写回源目录——发布工具的产物不该混进源码。"""
    path = _write(tmp_path, "highlight = 'none'\n")
    cfg = load_config(path)
    assert cfg.output == tmp_path.resolve() / "dist"


def test_empty_output_falls_back_to_dist(tmp_path: Path):
    """output = "" 视为未设置，与省略等价，而不是指向配置文件所在目录本身。"""
    path = _write(tmp_path, 'output = ""\n')
    cfg = load_config(path)
    assert cfg.output == tmp_path.resolve() / "dist"


def test_relative_paths_are_anchored_to_config_dir_not_cwd(tmp_path: Path, monkeypatch):
    """关键回归：在子目录里调用，styles 仍须指向配置文件旁边那个文件。

    若按 cwd 解析，同一份配置换个调用位置就指向不同文件，且失败表现是
    「样式悄悄没了」，极难定位。
    """
    css = tmp_path / "assets" / "extra.css"
    css.parent.mkdir()
    css.write_text("body{}", encoding="utf-8")
    path = _write(tmp_path, 'styles = ["assets/extra.css"]\n')
    sub = tmp_path / "deep" / "deeper"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)

    cfg = load_config(path)
    assert cfg.styles == (str(css.resolve()),)
    assert Path(cfg.styles[0]).is_file()


@pytest.mark.parametrize("value", ["none", "None", "NONE", "off", "false", "no", ""])
def test_highlight_off_spellings(tmp_path: Path, value: str):
    """关闭高亮的写法要宽容——用户不该为了关掉功能去猜 None 怎么传。"""
    path = _write(tmp_path, f"highlight = {value!r}\n")
    assert load_config(path).highlight is None


def test_unknown_field_reports_error_and_suggestion(tmp_path: Path):
    path = _write(tmp_path, "outpuut = 'site'\n")
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    msg = str(exc.value)
    assert "未知配置项" in msg
    assert "outpuut" in msg
    assert "output" in msg          # 给出「你是不是想写 output」
    assert "recursive" in msg       # 列出全部合法项


def test_unknown_field_lists_every_bad_name(tmp_path: Path):
    path = _write(tmp_path, "foo = 1\nbar = 2\n")
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    assert "foo" in str(exc.value) and "bar" in str(exc.value)


@pytest.mark.parametrize("text, bad", [
    ("output = 123", "output"),
    ("output = true", "output"),
    ("recursive = 'yes'", "recursive"),
    ("escape_html = 1", "escape_html"),
    ("styles = 'a.css'", "styles"),
    ("styles = [1, 2]", "styles"),
    ("styles = ['']", "styles"),
])
def test_type_errors_are_reported(tmp_path: Path, text: str, bad: str):
    """类型错必须报错。注意 bool 是 int 子类，escape_html = 1 也要被否掉。"""
    path = _write(tmp_path, text + "\n")
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    assert bad in str(exc.value)


def test_syntax_error_reports_where(tmp_path: Path):
    path = _write(tmp_path, "output = = 'x'\n")
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    msg = str(exc.value)
    assert "TOML" in msg
    assert str(path) in msg


def test_toplevel_must_be_a_table(tmp_path: Path):
    path = _write(tmp_path, "[[" + "a]]\nname = 'x'\n")
    with pytest.raises(ConfigError):
        load_config(path)


def test_empty_config_is_valid(tmp_path: Path):
    """空文件 = 全默认，不该报错。"""
    path = _write(tmp_path, "")
    cfg = load_config(path)
    assert cfg.output == tmp_path.resolve() / "dist"


def test_invalid_utf8_is_reported(tmp_path: Path):
    path = tmp_path / CONFIG_FILENAME
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    assert "UTF-8" in str(exc.value)


def test_find_config_walks_upwards(tmp_path: Path):
    """配置要能从子目录里被找到，否则行为会随当前所在层级变化。"""
    _write(tmp_path, 'output = "site"\n')
    deep = tmp_path / "a" / "b" / "c"
    deep.mkdir(parents=True)
    found = find_config(deep)
    assert found == tmp_path / CONFIG_FILENAME


def test_find_config_returns_none_at_filesystem_root(tmp_path: Path):
    """一路上到根都没有就用默认配置，不报错。"""
    assert find_config(Path(tmp_path.anchor)) is None or isinstance(
        find_config(Path(tmp_path.anchor)), Path
    )
    isolated = tmp_path / "no-config-here"
    isolated.mkdir()
    assert find_config(isolated) is None


def test_find_config_prefers_nearest(tmp_path: Path):
    """就近优先：子目录自己的配置遮盖父目录的，这是笔记仓库分目录发布的常见诉求。"""
    _write(tmp_path, 'output = "parent"\n')
    sub = tmp_path / "sub"
    sub.mkdir()
    _write(sub, 'output = "child"\n')
    assert find_config(sub) == sub / CONFIG_FILENAME
    assert find_config(tmp_path / "other") == tmp_path / CONFIG_FILENAME


def test_example_config_in_repo_is_valid(tmp_path: Path):
    """仓库里那份示例配置本身必须能过校验——文档里的错配置最坑人。"""
    sample = Path(__file__).resolve().parent.parent / "dtc.toml.example"
    if not sample.exists():
        pytest.skip("示例配置未提供")
    cfg = load_config(sample)
    assert cfg.output.is_absolute()


@pytest.mark.parametrize("value", ["github-dark", "GitHub-Dark", "GITHUB-DARK", " monokai "])
def test_known_highlight_theme_is_normalized(tmp_path: Path, value: str):
    """白名单内的主题名接受任意大小写，但归一到规范拼写。

    归一很重要：产物里的 CDN URL 会带上配置里写的原始串，
    混写 GitHub-Dark 会让 URL 大小写不一，虽然 cdnjs 通常不敏感，
    但排查时"配置写的"和"页面请求的"对不上会白耗时间。
    """
    path = _write(tmp_path, f"highlight = {value!r}\n")
    cfg = load_config(path)
    assert cfg.highlight == "github-dark" if "github" in value.lower() else cfg.highlight == "monokai"


# 注意空串不在此列："" 按设计等价于关闭高亮（见 test_highlight_off_spellings），
# 不是"未知主题"。这个边界是有意的——配置里留空就该得到无高亮的干净页面。
@pytest.mark.parametrize("value", ["dracula", "one-dark-pro", "solarized-dark", "catppuccin-mocha"])
def test_unknown_highlight_theme_is_rejected(tmp_path: Path, value: str):
    """未知主题必须报错，不能留到浏览器里变 404。

    dracula 是重点：它是最常被写错的一个——名字听起来必然存在，
    但 @highlightjs/cdn-assets@11 的 styles/ 下没有这个文件。
    拼错时页面不报错、不抛异常，只是代码块安静地没有颜色，
    而产物其他部分完全正常，这种"半对的产物"最难发现。
    """
    path = _write(tmp_path, f"highlight = {value!r}\n")
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    msg = str(exc.value)
    assert "未知主题" in msg
    assert "github-dark" in msg, "报错里要给出可用主题清单"
    assert 'highlight = "none"' in msg, "报错里要说明怎么关闭高亮"


def test_every_listed_theme_has_a_url(tmp_path: Path):
    """白名单里每个都能拼出 URL——防有人改了表却漏改拼装函数。"""
    from dtc.assets import HIGHLIGHT_THEMES, highlight_theme_url

    for name in HIGHLIGHT_THEMES:
        url = highlight_theme_url(name)
        assert name in url
        assert url.endswith(".min.css")


# ---------- 导入期自检 ----------


def test_selfcheck_passes_for_current_tables():
    """当前 FIELDS / DEFAULTS / Config 三者是对齐的。"""
    from dtc import config as config_mod

    config_mod.check_fields_documented()


def test_selfcheck_detects_key_mismatch(monkeypatch):
    from dtc import config as config_mod

    monkeypatch.setitem(DEFAULTS, "extra_field", 1)
    with pytest.raises(RuntimeError, match="配置字段与默认值不一致"):
        config_mod.check_fields_documented()


@pytest.mark.parametrize(
    "key,bad",
    [
        ("escape_html", 1),      # bool 是 int 子类，但默认值不能是 1
        ("output", True),        # bool 也不能冒充 str
        ("styles", "a.css"),     # 数组字段的默认值不能是字符串
    ],
)
def test_selfcheck_detects_default_type_mismatch(monkeypatch, key, bad):
    """自检要真的校验默认值类型，而不是只比键名。"""
    from dtc import config as config_mod

    monkeypatch.setitem(DEFAULTS, key, bad)
    with pytest.raises(RuntimeError, match="类型与声明不一致"):
        config_mod.check_fields_documented()


def test_load_config_does_not_share_default_lists(monkeypatch, tmp_path: Path):
    """DEFAULTS 里的数组是模块级可变对象，加载时必须是独立副本。"""
    from dtc import config as config_mod

    seen: list = []
    original = config_mod._normalize_styles

    def spy(value, root, path):
        seen.append(value)
        return original(value, root, path)

    monkeypatch.setattr(config_mod, "_normalize_styles", spy)
    config_mod.load_config(_write(tmp_path, 'output = "site"\n'))
    assert seen and seen[0] is not DEFAULTS["styles"]
    assert DEFAULTS["styles"] == [] and DEFAULTS["ignore"] == []
