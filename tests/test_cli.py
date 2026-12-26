"""CLI 冒烟测试：用 CliRunner 跑真实命令，覆盖 build / plugins / 退出码。

关于 rich 首次导入：typer 生成 help 时惰性 import rich.markdown，某些环境
（含本沙盒）该导入要数秒，会拖慢第一条走 help 路径的用例。这不是 CLI 的
缺陷——真实 build 调用是毫秒级。因此用 session 级 fixture 预热一次，
避免把环境开销摊到某个用例头上造成假超时。

注意：build 从 dtc.toml 读配置，且从 tmp_path 起**向上**查找。所以每个
用例都应显式写一份配置，否则可能命中仓库根目录那份（或走默认值）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from dtc.cli import app

runner = CliRunner()
REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = REPO_ROOT / "examples"


@pytest.fixture(autouse=True)
def _build_tests_cwd(tmp_path: Path, monkeypatch):
    """build 省略 input 时以 cwd 为源目录；把用例钉在自己的 tmp_path。

    input 已改成「一个或多个 Markdown 文档」，目录参数会被 typer 拒绝，
    所以批量模式的用例统一用 chdir + 省略 input 来覆盖原有行为。
    """
    monkeypatch.chdir(tmp_path)


@pytest.fixture(scope="session", autouse=True)
def _warm_up_rich():
    """先付掉 rich 的首次导入成本，再跑用例。"""
    runner.invoke(app, ["--help"])
    runner.invoke(app, ["plugins"])


@pytest.fixture
def project(tmp_path: Path):
    """造一个最小笔记仓库：配置 + 两篇 md + 一个子目录。"""
    (tmp_path / "a.md").write_text("# A\n\nhello\n", encoding="utf-8")
    sub = tmp_path / "notes"
    sub.mkdir()
    (sub / "b.md").write_text("# B\n", encoding="utf-8")
    return tmp_path


def _config(tmp_path: Path, body: str = "") -> None:
    (tmp_path / "dtc.toml").write_text(
        body or 'output = "dist"\nrecursive = false\n', encoding="utf-8"
    )


def test_help_smoke():
    res = runner.invoke(app, ["--help"])
    assert res.exit_code == 0
    assert "build" in res.output
    assert "plugins" in res.output


def test_build_help_lists_only_io_options():
    """渲染选项已全部进配置，help 里只剩路径与输出控制。"""
    res = runner.invoke(app, ["build", "--help"])
    assert res.exit_code == 0, res.output
    for flag in ("--full", "--fragment", "--title", "--style", "--style-sheets",
                 "--escape-html", "--keep-html", "--hard-wrap", "--highlight",
                 "--output", "-o"):
        assert flag not in res.output, f"{flag} 不该还在命令行上"
    assert "--no-progress" in res.output


def test_removed_command_and_flags_are_rejected():
    """旧的 convert 子命令与被裁剪的开关必须报错，而不是被静默忽略。"""
    for args in (["convert", "x"], ["plugins", "--full"], ["build", "x", "--full"],
                 ["build", "x", "-o", "out"], ["build", "x", "--title", "t"]):
        res = runner.invoke(app, args)
        assert res.exit_code != 0, f"{args} 竟被接受"
        low = res.output.lower()
        assert "no such option" in low or "no such command" in low or "usage" in low


def test_version():
    res = runner.invoke(app, ["--version"])
    assert res.exit_code == 0
    assert res.output.strip().startswith("dtc ")


def test_plugins_lists_extensions():
    res = runner.invoke(app, ["plugins"])
    assert res.exit_code == 0
    assert "table" in res.output
    for name in ("callouts", "mermaid", "math"):
        assert name in res.output, name


def test_build_defaults_to_current_directory(project: Path, monkeypatch):
    """省略路径即当前目录——「进仓库敲一下」是本工具的主场景。"""
    _config(project)
    monkeypatch.chdir(project)
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    assert (project / "dist" / "a.html").exists()


def test_build_rejects_explicit_directory(project: Path):
    """input 不再是源目录：给目录要被 typer 判成用法错误，而不是退化成批量。"""
    _config(project)
    res = runner.invoke(app, ["build", str(project), "--no-progress"])
    assert res.exit_code == 2
    assert "directory" in res.output.lower()
    assert not (project / "dist").exists()


def test_output_goes_to_configured_dir_not_source(project: Path):
    """产物落 dist/，源码目录里不出现 .html。"""
    _config(project, 'output = "site"\n')
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    assert (project / "site" / "a.html").exists()
    assert not (project / "a.html").exists()
    assert not list(project.glob("notes/*.html"))


def test_recursive_with_output_inside_source_is_allowed(project: Path):
    """递归 + 输出在源内：源文件集合开写前已固定，产物目录不会被回扫。

    回归重点：预置一份陈旧产物（含 .md）后连跑两次，页面数必须稳定，
    且陈旧 .md 永远不被当成输入。output 作为服务器根目录放在仓库里，
    本来就是最自然的用法。
    """
    inside = project / "inside"
    inside.mkdir()
    (inside / "stale.md").write_text("# STALE\n", encoding="utf-8")
    (inside / "stale.html").write_text("stale", encoding="utf-8")
    _config(project, 'output = "inside"\nrecursive = true\n')

    for _ in range(2):
        res = runner.invoke(app, ["build", "--no-progress"])
        assert res.exit_code == 0, res.output
        assert "written: 2 个文件" in res.output
        assert (inside / "a.html").exists()
        assert (inside / "notes" / "b.html").exists()
        assert (inside / "index.html").exists()
        assert (inside / "_dtc" / "dtc.css").exists()
        assert "STALE" not in (inside / "index.html").read_text(encoding="utf-8")
    assert not (inside / "stale.html.html").exists()
    assert (inside / "stale.html").read_text(encoding="utf-8") == "stale"


def test_output_with_dotdot_is_normalized(project: Path):
    """output = "../site" 折掉 .. 后落在源外，日志里也不该出现未规范化的路径。"""
    _config(project, 'output = "../site"\nrecursive = true\n')
    res = runner.invoke(app, ["-v", "build", "--no-progress"])
    assert res.exit_code == 0, res.output
    assert "不能位于源目录之内" not in res.output
    assert (project.parent / "site" / "a.html").exists()
    assert ".." not in res.output


def test_non_recursive_output_inside_source_is_allowed(project: Path):
    """非递归时输出在源内是安全的：顶层 .md 集合在开写前已确定。"""
    _config(project, 'output = "inside"\nrecursive = false\n')
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    assert (project / "inside" / "a.html").exists()


def test_output_equal_to_source_is_allowed(project: Path):
    """output 等于源目录（原地发布）合法，且非递归下不会自我放大。"""
    _config(project, 'output = "."\n')
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    assert (project / "a.html").exists()


def test_produces_full_documents(project: Path):
    """片段模式已砍掉：产物恒为完整 HTML5 页面。"""
    _config(project)
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    text = (project / "dist" / "a.html").read_text(encoding="utf-8")
    assert text.startswith("<!DOCTYPE html>")
    assert "<title>" in text


def test_title_is_source_dir_name(project: Path):
    """标题取源目录名，而不是所有页面共用一个 "Converted Document"。"""
    _config(project)
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    import html as _html

    text = (project / "dist" / "a.html").read_text(encoding="utf-8")
    # 目录名可能含 & < >，必须按转义后的形式比对
    assert f"<title>{_html.escape(project.name)}</title>" in text


def test_missing_input_file_exits_two(tmp_path: Path):
    res = runner.invoke(app, ["build", str(tmp_path / "nope.md")])
    assert res.exit_code == 2
    assert "Traceback" not in res.output


def test_single_file_input_goes_to_single(tmp_path: Path):
    """显式给一篇 .md 走临时模式，落到 dist/single/ 而不是 dist/ 顶层。"""
    f = tmp_path / "a.md"
    f.write_text("# A\n", encoding="utf-8")
    _config(tmp_path)
    res = runner.invoke(app, ["build", str(f)])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "dist" / "single" / "a.html").exists()
    assert not (tmp_path / "dist" / "a.html").exists()
    assert "<title>a</title>" in (tmp_path / "dist" / "single" / "a.html").read_text(encoding="utf-8")


def test_empty_directory_exits_zero_without_output_dir(tmp_path: Path):
    """空目录正常走一遍但不产出，也不该凭空建出一个空 dist/。"""
    _config(tmp_path)
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    assert "nothing to convert" in res.output
    assert not (tmp_path / "dist").exists()


def test_bad_config_exits_two_and_names_the_field(project: Path):
    """配置写错必须报错退出，不能按默认值安静跑完。"""
    _config(project, 'outpuut = "site"\n')
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 2
    assert "outpuut" in res.output
    assert "output" in res.output      # 附带「你是不是想写 output」
    assert not (project / "dist").exists()   # 报错就不该留下半截产物


def test_bad_config_toml_syntax_exits_two(project: Path):
    _config(project, "output = = 'x'\n")
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 2
    assert "TOML" in res.output


def test_no_config_uses_defaults(project: Path):
    """没有配置文件时用默认配置，产物仍落 dist/。"""
    assert not (project / "dtc.toml").exists()
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    assert (project / "dist" / "a.html").exists()


def test_config_is_read_from_nearest_ancestor(project: Path, monkeypatch):
    """配置文件从当前目录向上找；汇总里报出实际用了哪一份，免得猜。"""
    _config(project, 'output = "site"\n')
    sub = project / "notes"
    monkeypatch.chdir(sub)
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    assert (project / "site" / "b.html").exists()


def test_config_is_found_by_walking_upwards(project: Path, monkeypatch):
    """在子目录里构建也该拿到仓库根的配置（output 相对配置目录解析）。"""
    _config(project, 'output = "site"\n')
    monkeypatch.chdir(project / "notes")
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    assert (project / "site" / "b.md".replace(".md", ".html")).exists()


def test_recursive_false_skips_subdirectory(project: Path):
    _config(project, "recursive = false\n")
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    assert "1 个子目录" in res.output
    assert (project / "dist" / "a.html").exists()
    assert not (project / "dist" / "notes").exists()


def test_recursive_true_keeps_directory_structure(project: Path):
    # 源外的绝对路径也是合法用法（源内同样允许，另有用例覆盖）
    out = project.parent / "site-out"
    # Windows 路径的反斜杠会被 TOML 当成转义（\U 需要 8 位十六进制），
    # 写配置前统一转正斜杠；Path() 在任何平台都能解析回来。
    _config(project, f'output = "{out.as_posix()}"\nrecursive = true\n')
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    assert (out / "a.html").exists()
    assert (out / "notes" / "b.html").exists()
    assert not (project / "dist").exists()
    assert "子目录（recursive=false" not in res.output


def test_styles_from_config_are_copied_to_site_assets(project: Path):
    """站点模式：styles 相对配置目录解析，拷进 _dtc/ 后由页面引用。"""
    css = project / "assets" / "extra.css"
    css.parent.mkdir()
    css.write_text("body{color:red}", encoding="utf-8")
    _config(project, 'styles = ["assets/extra.css"]\n')
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    text = (project / "dist" / "a.html").read_text(encoding="utf-8")
    assert '<link rel="stylesheet" href="_dtc/user-0.css">' in text
    assert "<style>" not in text
    assert "color:red" in (project / "dist" / "_dtc" / "user-0.css").read_text(encoding="utf-8")


def test_missing_style_file_is_reported(project: Path):
    """样式文件不存在要报错退出——产物没样式却看起来正常，比失败更难查。"""
    _config(project, 'styles = ["nope.css"]\n')
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 2, res.output
    assert "nope.css" in res.output
    assert not (project / "dist").exists()   # 配置有问题就不该产出半截站点


def test_escape_html_from_config(project: Path):
    (project / "raw.md").write_text("<b>x</b>\n", encoding="utf-8")
    _config(project, "escape_html = true\n")
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    text = (project / "dist" / "raw.html").read_text(encoding="utf-8")
    assert "&lt;b&gt;" in text


def test_hard_wrap_from_config(project: Path):
    (project / "wrap.md").write_text("a\nb\n", encoding="utf-8")
    _config(project, "hard_wrap = true\n")
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    text = (project / "dist" / "wrap.html").read_text(encoding="utf-8")
    assert "<br" in text


def test_highlight_none_from_config(project: Path):
    """highlight = "none" 时不加载 highlight.js，也不注入 hljs 主题表。"""
    (project / "code.md").write_text("```python\n1\n```\n", encoding="utf-8")
    _config(project, 'highlight = "none"\n')
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    text = (project / "dist" / "code.html").read_text(encoding="utf-8")
    assert "highlight.min.js" not in text
    assert "/styles/" not in text                    # 不注入任何 hljs 主题表
    assert "highlightElement" not in text            # 也不留会报「CDN 不可达」的引导脚本
    assert "highlight.js 未加载" not in text


def test_highlight_on_by_default(project: Path):
    """默认开启高亮：页面引用本地 hljs 与主题，引导脚本落在 bootstrap.js。"""
    (project / "code.md").write_text("```python\n1\n```\n", encoding="utf-8")
    _config(project)
    res = runner.invoke(app, ["build", "--no-progress"])
    assert res.exit_code == 0, res.output
    text = (project / "dist" / "code.html").read_text(encoding="utf-8")
    assert '<script src="_dtc/highlight.min.js" defer></script>' in text
    assert '<link rel="stylesheet" href="_dtc/themes/github-dark.min.css">' in text
    boot = (project / "dist" / "_dtc" / "bootstrap.js").read_text(encoding="utf-8")
    assert "highlightElement" in boot
    assert "unpkg.com" not in text
