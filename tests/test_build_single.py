"""build 显式给 input 时的临时转换模式：产物落 output/single/。

覆盖语义边界：配置基准是 cwd、title 取各文件 stem、同名冲突整批拒绝、
目录参数被拒、渲染选项仍来自 dtc.toml、失败隔离与退出码。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from dtc import core
from dtc.batch import _check_stem_collisions, convert_files
from dtc.cli import SINGLE_SUBDIR, app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _cwd(tmp_path: Path, monkeypatch):
    """配置从 cwd 向上找；钉在用例自己的 tmp_path，绝不碰仓库根。"""
    monkeypatch.chdir(tmp_path)


def _config(tmp_path: Path, body: str = 'output = "dist"\n') -> None:
    (tmp_path / "dtc.toml").write_text(body, encoding="utf-8")


def _md(path: Path, text: str = "# 正文\n") -> Path:
    path.write_text(text, encoding="utf-8")
    return path


# ---------- CLI 层：落点与标题 ----------


def test_single_file_lands_in_single_subdir(tmp_path: Path):
    f = _md(tmp_path / "a.md")
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 0, res.output
    out = tmp_path / "dist" / SINGLE_SUBDIR
    assert (out / "a.html").exists()
    assert not (tmp_path / "dist" / "a.html").exists()
    assert "-> " + str(out) in res.output


def test_multiple_files_each_get_own_title(tmp_path: Path):
    a, b = _md(tmp_path / "a.md"), _md(tmp_path / "b.md", "# B\n")
    res = runner.invoke(app, ["build", str(a), str(b)])
    assert res.exit_code == 0, res.output
    assert "written: 2 个文件" in res.output
    assert "<title>a</title>" in (tmp_path / "dist" / "single" / "a.html").read_text(encoding="utf-8")
    assert "<title>b</title>" in (tmp_path / "dist" / "single" / "b.html").read_text(encoding="utf-8")


def test_single_respects_configured_output(tmp_path: Path):
    f = _md(tmp_path / "a.md")
    _config(tmp_path, 'output = "site"\n')
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "site" / "single" / "a.html").exists()
    assert not (tmp_path / "dist").exists()


def test_no_config_uses_default_dist(tmp_path: Path):
    f = _md(tmp_path / "a.md")
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "dist" / "single" / "a.html").exists()
    assert "使用默认配置" in res.output


def test_config_base_is_cwd_not_input_file_parent(tmp_path: Path, monkeypatch):
    """配置从 cwd 向上找，与输入文件所在位置无关。"""
    _config(tmp_path, 'output = "from-root"\n')
    elsewhere = tmp_path / "notes"
    elsewhere.mkdir()
    f = _md(elsewhere / "a.md")
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "from-root" / "single" / "a.html").exists()
    assert not (elsewhere / "dist").exists()

    # cwd 换到子目录，仍逐级向上拿到同一份根配置
    monkeypatch.chdir(elsewhere)
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "from-root" / "single" / "a.html").exists()


def test_markdown_suffix_variants_are_accepted(tmp_path: Path):
    f = _md(tmp_path / "a.markdown")
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "dist" / "single" / "a.html").exists()


def test_frontmatter_is_stripped_in_single_mode(tmp_path: Path):
    f = _md(tmp_path / "a.md", "---\ntitle: 私密元数据\n---\n# 正文\n")
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 0, res.output
    text = (tmp_path / "dist" / "single" / "a.html").read_text(encoding="utf-8")
    assert "<h1>正文</h1>" in text
    assert "私密元数据" not in text


# ---------- CLI 层：参数与冲突 ----------


def test_directory_argument_is_rejected(tmp_path: Path):
    sub = tmp_path / "notes"
    sub.mkdir()
    _md(sub / "a.md")
    res = runner.invoke(app, ["build", str(sub)])
    assert res.exit_code == 2
    assert "directory" in res.output.lower()
    assert not (tmp_path / "dist").exists()


def test_non_markdown_argument_is_rejected(tmp_path: Path):
    f = tmp_path / "note.txt"
    f.write_text("plain", encoding="utf-8")
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 2
    assert "Markdown" in res.output
    assert not (tmp_path / "dist").exists()


def test_missing_file_is_rejected(tmp_path: Path):
    res = runner.invoke(app, ["build", str(tmp_path / "nope.md")])
    assert res.exit_code == 2
    # rich 会把错误信息折行，断言稳定的 Usage 头部而不是整句英文
    assert "Usage" in res.output and "Invalid value" in res.output


@pytest.mark.parametrize(
    "names",
    [
        ("a.md", "a.markdown"),                 # 不同后缀、同一 stem
        ("a.md", "a.md"),                       # 同一个文件重复给两次
        ("x.md", "y.md", "x.md"),
    ],
)
def test_stem_collision_rejects_whole_batch(tmp_path: Path, names):
    """预估到目标名冲突就一篇都不转，且不建输出目录。"""
    files = []
    for name in names:
        p = tmp_path / name
        if not p.exists():
            _md(p)
        files.append(p)
    res = runner.invoke(app, ["build", *(str(f) for f in files)])
    assert res.exit_code == 2
    assert "重名" in res.output
    assert ".html" in res.output
    assert not (tmp_path / "dist").exists()


def test_collision_check_reports_every_clashing_group(tmp_path: Path):
    a = _md(tmp_path / "a.md")
    a2 = _md(tmp_path / "a.markdown")
    b = _md(tmp_path / "b.md")
    b2 = _md(tmp_path / "b.markdown")
    res = runner.invoke(app, ["build", str(a), str(a2), str(b), str(b2)])
    assert res.exit_code == 2
    assert "a.html" in res.output and "b.html" in res.output
    assert not (tmp_path / "dist").exists()


def test_ignored_file_is_still_converted_when_explicitly_named(tmp_path: Path):
    """ignore 是批量发布的排除规则；显式点名的文件就是这次要转的。"""
    f = _md(tmp_path / "draft.md")
    _config(tmp_path, 'output = "dist"\nignore = ["draft.md"]\n')
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "dist" / "single" / "draft.html").exists()


# ---------- CLI 层：配置选项、失败隔离、退出码 ----------


def test_render_options_still_come_from_config(tmp_path: Path):
    f = _md(tmp_path / "a.md", "<b>x</b>\na\nb\n")
    _config(tmp_path, 'escape_html = true\nhard_wrap = true\nhighlight = "none"\n')
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 0, res.output
    text = (tmp_path / "dist" / "single" / "a.html").read_text(encoding="utf-8")
    assert "&lt;b&gt;" in text
    assert "<br" in text
    assert "highlight.min.js" not in text


def test_styles_are_inlined_in_single_mode(tmp_path: Path):
    _md(tmp_path / "extra.css", "body{color:red}")
    f = _md(tmp_path / "a.md")
    _config(tmp_path, 'styles = ["extra.css"]\n')
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 0, res.output
    assert "color:red" in (tmp_path / "dist" / "single" / "a.html").read_text(encoding="utf-8")


def test_bad_config_exits_two_before_writing(tmp_path: Path):
    f = _md(tmp_path / "a.md")
    _config(tmp_path, 'outpuut = "site"\n')
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 2
    assert "outpuut" in res.output
    assert not (tmp_path / "dist").exists()


def test_missing_style_exits_two_before_writing(tmp_path: Path):
    f = _md(tmp_path / "a.md")
    _config(tmp_path, 'styles = ["nope.css"]\n')
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 2
    assert "nope.css" in res.output
    assert not (tmp_path / "dist").exists()


def test_utf8_failure_is_isolated_and_exits_one(tmp_path: Path):
    good, bad = _md(tmp_path / "good.md"), tmp_path / "bad.md"
    bad.write_bytes(b"\xff\xfe")
    res = runner.invoke(app, ["build", str(good), str(bad)])
    assert res.exit_code == 1
    assert "Traceback" not in res.output
    assert (tmp_path / "dist" / "single" / "good.html").exists()
    assert not (tmp_path / "dist" / "single" / "bad.html").exists()


def test_verbose_after_subcommand_still_works(tmp_path: Path):
    f = _md(tmp_path / "a.md")
    res = runner.invoke(app, ["build", str(f), "-v", "--no-progress"])
    assert res.exit_code == 0, res.output
    assert "INFO" in res.stderr


# ---------- batch 层纯函数 ----------


def test_convert_files_uses_factory_per_file(tmp_path: Path):
    a, b = _md(tmp_path / "a.md"), _md(tmp_path / "b.md")
    seen: list[str] = []

    def factory(src: Path) -> core.RenderOptions:
        seen.append(src.stem)
        return core.RenderOptions(title=src.stem)

    out = tmp_path / "out"
    outcome = convert_files([a, b], out, factory)
    assert seen == ["a", "b"]
    assert outcome.total == 2 and outcome.failed_count == 0
    assert (out / "a.html").exists() and (out / "b.html").exists()


def test_convert_files_empty_input_creates_nothing(tmp_path: Path):
    out = tmp_path / "out"
    outcome = convert_files([], out, lambda _src: core.RenderOptions())
    assert outcome.total == 0
    assert not out.exists()


def test_check_stem_collisions_lists_paths():
    with pytest.raises(ValueError, match="重名") as exc:
        _check_stem_collisions([Path("a/x.md"), Path("b/x.md")])
    assert "x.html" in str(exc.value)
    assert "a/x.md" in str(exc.value) and "b/x.md" in str(exc.value)
