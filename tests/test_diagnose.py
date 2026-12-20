"""diagnose 的四项结构检查，以及 CLI 的退出码与输出。

用真实临时目录造树，不 mock 文件系统——健康检查的价值就在于它看到的
是磁盘上真实的东西。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from md2html.cli import app
from md2html.diagnose import check_repository, is_markdown_name, is_time_number

runner = CliRunner()

#: 造树时给每篇日记附一份**合法**的 Frontmatter，这样结构检查的用例
#: 不会被 Frontmatter 问题污染。date 取路径里第一个合法时间号段，找不到
#: 就用一个固定的合法值（刻意不从坏掉的文件名 stem 取，避免连带报错）。
_DEFAULT_FM_DATE = "261220Sun"


def _frontmatter(rel: str) -> str:
    parts = Path(rel).parts
    date = next((p for p in parts if is_time_number(p)), _DEFAULT_FM_DATE)
    # 标准日记 = <录>/<时间号>/<独立标题>.md
    standard = len(parts) == 3 and is_time_number(parts[1])
    title = f"title: {Path(rel).stem}\n" if standard else ""
    return (
        "---\n" + title + "type: origin\nmethod: manual\n"
        f"date: {date}\n---\n# noop\n"
    )


def _tree(root: Path, spec: str) -> None:
    """按缩进无关的路径清单造树，末尾带 / 的是目录。

    spec 每行一个相对路径，如 "13/261219Sat/回望那天.md"。
    Markdown 文件会自带合法 Frontmatter。
    """
    for line in spec.strip().splitlines():
        rel = line.strip()
        if not rel or rel.startswith("#"):
            continue
        p = root / rel
        if rel.endswith("/"):
            p.mkdir(parents=True, exist_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            body = _frontmatter(rel) if is_markdown_name(rel) else "# noop\n"
            p.write_text(body, encoding="utf-8")


# 时间号的周几都按公历核对过：2026-11-20 是 Fri、11-22 是 Sun
HEALTHY = """
13/
13/261120Fri/
13/261120Fri/A Nice Try - Using Pi Agent.md
13/261120Fri.md
13/261122Sun.md
14/
14/261219Sat/
14/261219Sat/回望那天.md
14/261219Sat/第十六周.md
14/261220Sun.md
14/261221Mon.md
"""


# ---------------- 时间号格式 ----------------

@pytest.mark.parametrize("text", [
    "261220Sun", "261219Sat", "261120Fri", "261122Sun", "010101Mon",
    "000101Sat",  # YY=00 → 2000-01-01 是 Sat
    "991231Thu",  # YY=99 → 2099-12-31 是 Thu，不是 1999
])
def test_time_number_valid(text):
    assert is_time_number(text) is True


@pytest.mark.parametrize("text", [
    "261220sun",       # DOW 首字母未大写
    "261220SUN",       # 全大写
    "261220Ssn",       # 不是周几缩写
    "261220Su",        # 长度不对
    "261220Sun.md",    # 带后缀（调用方传 stem）
    "261220Sun1",      # 尾巴多余
    "261332Sun",       # 月份非法
    "261300Sun",       # 日非法
    "261229Sun",       # 2026-12-29 是 Tue，DOW 与公历不符
    "261120Tue",       # 需求示例里随手写的那个：11-20 是 Fri
    "", "261220", "abc",
])
def test_time_number_invalid(text):
    assert is_time_number(text) is False


def test_yy_maps_to_2000_2099_not_strptime_split():
    """strptime 的 %y 会把 69–99 落到 1969–1999；这里必须是 2000–2099。"""
    from md2html.diagnose import time_number_error

    # 1999-12-31 是 Fri，2099-12-31 是 Thu。按 2000–2099 口径前者应报错
    assert time_number_error("991231Thu") is None
    assert "2099-12-31 是 Thu" in time_number_error("991231Fri")


def test_dow_mismatch_error_explains_expected_day():
    """报错要说清「应该是周几」，否则用户只能自己翻日历。"""
    from md2html.diagnose import time_number_error

    assert time_number_error("261120Tue") == "2026-11-20 是 Fri，不是 Tue"
    assert time_number_error("261220Sun") is None
    assert "格式应为" in time_number_error("abc")
    assert "周几缩写" in time_number_error("261220Ssn")
    assert "日期" in time_number_error("261332Sun")


def test_dow_mismatch_is_reported_with_reason(tmp_path: Path):
    _tree(tmp_path, "13/\n13/261120Tue.md\n13/261120Tue/\n")
    report = check_repository(tmp_path)
    assert {i.kind for i in report.issues} == {
        "bad_short_diary_name", "bad_date_dir_name"
    }
    assert all("2026-11-20 是 Fri" in i.message for i in report.issues)


# ---------------- 健康仓库 ----------------

def test_healthy_repository_has_no_issues(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    report = check_repository(tmp_path)
    assert report.ok is True
    assert report.issues == []
    assert (report.volumes, report.date_dirs) == (2, 2)
    assert (report.short_diaries, report.standard_diaries) == (4, 3)
    assert "2 录" in report.summary()


def test_root_exemptions_are_not_reported(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    (tmp_path / "md2html.toml").write_text('output = "site"\n', encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".gitignore").write_text("dist\n", encoding="utf-8")
    assert check_repository(tmp_path).ok is True


def test_empty_repository_is_healthy(tmp_path: Path):
    report = check_repository(tmp_path)
    assert report.ok is True
    assert report.volumes == 0


# ---------------- 检查 1：根目录 ----------------

@pytest.mark.parametrize("name", ["1", "100", "abc", "13a", "0x13"])
def test_bad_volume_names(tmp_path: Path, name: str):
    _tree(tmp_path, f"{name}/\n")
    report = check_repository(tmp_path)
    assert [i.kind for i in report.issues] == ["bad_volume_name"]
    assert report.issues[0].rel == Path(name)
    assert report.volumes == 0


def test_root_file_is_unexpected(tmp_path: Path):
    _tree(tmp_path, "README.md\n")
    report = check_repository(tmp_path)
    assert [i.kind for i in report.issues] == ["unexpected_root_entry"]
    assert "录" in report.issues[0].message


def test_root_symlink_is_unexpected(tmp_path: Path):
    _tree(tmp_path, "13/\n")
    (tmp_path / "99").symlink_to(tmp_path / "13", target_is_directory=True)
    report = check_repository(tmp_path)
    assert [i.kind for i in report.issues] == ["unexpected_entry"]


# ---------------- 检查 2：录下的文件与文件夹 ----------------

def test_short_diary_must_use_time_number(tmp_path: Path):
    _tree(tmp_path, "13/\n13/随便写.md\n13/261220sun.md\n")
    report = check_repository(tmp_path)
    assert {i.kind for i in report.issues} == {"bad_short_diary_name"}
    assert all(i.rel.parent == Path("13") for i in report.issues)
    assert report.short_diaries == 0


def test_date_dir_must_use_time_number(tmp_path: Path):
    _tree(tmp_path, "13/\n13/杂项/\n13/261219sat/\n")
    report = check_repository(tmp_path)
    assert [i.kind for i in report.issues] == ["bad_date_dir_name", "bad_date_dir_name"]
    assert report.date_dirs == 0


def test_non_markdown_file_in_volume_is_unexpected(tmp_path: Path):
    _tree(tmp_path, "13/\n13/img.png\n")
    report = check_repository(tmp_path)
    assert [i.kind for i in report.issues] == ["unexpected_entry"]


def test_hidden_entry_inside_volume_is_reported(tmp_path: Path):
    _tree(tmp_path, "13/\n13/.DS_Store\n")
    report = check_repository(tmp_path)
    assert [i.kind for i in report.issues] == ["unexpected_entry"]


def test_markdown_suffix_is_accepted(tmp_path: Path):
    """.markdown 与 batch 的判定一致，也算短篇日记。"""
    _tree(tmp_path, "13/\n13/261220Sun.markdown\n")
    report = check_repository(tmp_path)
    assert report.ok is True
    assert report.short_diaries == 1


# ---------------- 检查 3：标准日记 ----------------

def test_standard_diary_cannot_use_time_number(tmp_path: Path):
    _tree(tmp_path, "13/\n13/261219Sat/\n13/261219Sat/261219Sat.md\n")
    report = check_repository(tmp_path)
    assert [i.kind for i in report.issues] == ["standard_uses_time_number"]
    assert report.standard_diaries == 0


def test_near_miss_time_number_title_is_also_flagged(tmp_path: Path):
    """形状像时间号（周几拼错）也提醒：标准日记本就该用独立标题。"""
    _tree(tmp_path, "13/\n13/261219Sat/\n13/261219Sat/261219Ssn.md\n")
    report = check_repository(tmp_path)
    assert [i.kind for i in report.issues] == ["standard_uses_time_number"]


def test_independent_title_is_fine(tmp_path: Path):
    _tree(tmp_path, "13/\n13/261219Sat/\n13/261219Sat/第十六周.md\n")
    report = check_repository(tmp_path)
    assert report.ok is True
    assert report.standard_diaries == 1


# ---------------- 检查 4：其它未预期内容 ----------------

def test_nested_dir_under_date_dir_is_reported(tmp_path: Path):
    _tree(tmp_path, "13/\n13/261219Sat/\n13/261219Sat/assets/\n")
    report = check_repository(tmp_path)
    assert [i.kind for i in report.issues] == ["unexpected_entry"]
    assert "子目录" in report.issues[0].message


def test_non_markdown_in_date_dir_is_reported(tmp_path: Path):
    _tree(tmp_path, "13/\n13/261219Sat/\n13/261219Sat/图.png\n")
    report = check_repository(tmp_path)
    assert [i.kind for i in report.issues] == ["unexpected_entry"]


def test_issues_are_sorted_by_path(tmp_path: Path):
    _tree(tmp_path, "14/\n13/\nzz.md\naa.md\n")
    report = check_repository(tmp_path)
    rels = [i.rel.as_posix() for i in report.issues]
    assert rels == sorted(rels)


def test_bad_volume_is_not_descended(tmp_path: Path):
    """录名都不对时不再往里钻，避免一堆连带噪音。"""
    _tree(tmp_path, "abc/\nabc/nonsense.md\n")
    report = check_repository(tmp_path)
    assert [i.kind for i in report.issues] == ["bad_volume_name"]


# ---------------- CLI ----------------

@pytest.fixture(autouse=True)
def _confine_config_search(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("MD2HTML_TEST_CEILING", str(tmp_path))


def test_cli_healthy(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    r = runner.invoke(app, ["diagnose", str(tmp_path)])
    assert r.exit_code == 0, r.output
    assert "结构健康" in r.output
    assert "未发现问题" in r.output


def test_cli_reports_issues_and_exits_one(tmp_path: Path):
    _tree(tmp_path, "13/\n13/261219Sat/\n13/261219Sat/261219Sat.md\n")
    r = runner.invoke(app, ["diagnose", str(tmp_path)])
    assert r.exit_code == 1
    assert "发现 1 处问题" in r.output
    assert "13/261219Sat/261219Sat.md" in r.output
    assert "标准日记应使用独立标题" in r.output


def test_cli_default_input_is_cwd(tmp_path: Path, monkeypatch):
    _tree(tmp_path, HEALTHY)
    monkeypatch.chdir(tmp_path)
    r = runner.invoke(app, ["diagnose"])
    assert r.exit_code == 0, r.output
    assert "结构健康" in r.output


def test_cli_verbose_flag_after_subcommand(tmp_path: Path):
    """根级 -v 写在子命令之后也要生效（_RootGroup 上提）。"""
    _tree(tmp_path, HEALTHY)
    r = runner.invoke(app, ["diagnose", str(tmp_path), "-v"])
    assert r.exit_code == 0, r.output


def test_cli_missing_dir_is_usage_error(tmp_path: Path):
    r = runner.invoke(app, ["diagnose", str(tmp_path / "nope")])
    assert r.exit_code == 2


def test_diagnose_appears_in_help():
    r = runner.invoke(app, ["--help"])
    assert r.exit_code == 0
    assert "diagnose" in r.output


# ---------------- 排除清单 diagnose_exclude ----------------

def _excludes(root: Path):
    from md2html.diagnose import load_diagnose_excludes
    return load_diagnose_excludes(root)


def test_exclude_file_is_skipped(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    (tmp_path / "README.md").write_text("# 仓库说明\n", encoding="utf-8")
    (tmp_path / "md2html.toml").write_text(
        'diagnose_exclude = ["README.md"]\n', encoding="utf-8"
    )
    excludes, warning = _excludes(tmp_path)
    assert warning is None
    report = check_repository(tmp_path, excludes=excludes)
    assert report.ok is True
    assert report.excluded == [Path("README.md")]
    # 控制台文案由 test_cli_reports_warning_and_exclusions 覆盖


def test_exclude_dir_prunes_whole_subtree(tmp_path: Path):
    """目录整棵跳过：里面的坏结构也不该报出来。"""
    _tree(tmp_path, HEALTHY)
    _tree(tmp_path, "99/\n99/garbage.md\n")   # 99 是合法录名，但里面是坏的
    (tmp_path / "md2html.toml").write_text(
        'diagnose_exclude = ["99/"]\n', encoding="utf-8"
    )
    excludes, _ = _excludes(tmp_path)
    report = check_repository(tmp_path, excludes=excludes)
    assert report.ok is True
    assert report.excluded == [Path("99")]
    assert report.volumes == 2   # 被排除的录不计入统计


def test_exclude_nested_paths(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    _tree(tmp_path, "14/261219Sat/图.png\n")
    (tmp_path / "md2html.toml").write_text(
        'diagnose_exclude = ["14/261219Sat/图.png"]\n', encoding="utf-8"
    )
    excludes, _ = _excludes(tmp_path)
    report = check_repository(tmp_path, excludes=excludes)
    assert report.ok is True
    assert Path("14/261219Sat/图.png") in report.excluded


def test_relative_path_resolves_against_config_dir(tmp_path: Path):
    """在子目录里调用，排除项仍指向配置文件旁边的那份。"""
    root = tmp_path / "repo"
    _tree(root, HEALTHY)
    (root / "README.md").write_text("# x\n", encoding="utf-8")
    (root / "md2html.toml").write_text(
        'diagnose_exclude = ["README.md"]\n', encoding="utf-8"
    )
    excludes, _ = _excludes(root)
    assert excludes == frozenset({(root / "README.md").resolve()})
    assert check_repository(root, excludes=excludes).ok is True


def test_exclude_is_independent_of_ignore(tmp_path: Path):
    """ignore 不参与体检；diagnose_exclude 也不影响 ignore 的语义。"""
    _tree(tmp_path, HEALTHY)
    (tmp_path / "README.md").write_text("# x\n", encoding="utf-8")
    (tmp_path / "md2html.toml").write_text(
        'ignore = ["README.md"]\n', encoding="utf-8"
    )
    report = check_repository(tmp_path, excludes=_excludes(tmp_path)[0])
    assert [i.kind for i in report.issues] == ["unexpected_root_entry"]


def test_broken_other_fields_do_not_break_diagnose(tmp_path: Path):
    """只读一个键：主题名拼错、未知字段都在，体检照样能跑。"""
    _tree(tmp_path, HEALTHY)
    (tmp_path / "README.md").write_text("# x\n", encoding="utf-8")
    (tmp_path / "md2html.toml").write_text(
        'highlight = "dracula"\nunknown_field = 1\ndiagnose_exclude = ["README.md"]\n',
        encoding="utf-8",
    )
    excludes, warning = _excludes(tmp_path)
    assert warning is None
    assert check_repository(tmp_path, excludes=excludes).ok is True


def test_invalid_toml_degrades_to_warning(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    (tmp_path / "md2html.toml").write_text("this is not = = toml\n", encoding="utf-8")
    excludes, warning = _excludes(tmp_path)
    assert excludes == frozenset()
    assert warning and "无法解析" in warning
    assert check_repository(tmp_path, excludes=excludes).ok is True


def test_wrong_exclude_type_degrades_to_warning(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    (tmp_path / "md2html.toml").write_text(
        "diagnose_exclude = 123\n", encoding="utf-8"
    )
    excludes, warning = _excludes(tmp_path)
    assert excludes == frozenset()
    assert warning and "字符串数组" in warning


def test_missing_config_is_fine(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    excludes, warning = _excludes(tmp_path)
    assert excludes == frozenset() and warning is None


def test_cli_reports_warning_and_exclusions(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    (tmp_path / "README.md").write_text("# x\n", encoding="utf-8")
    (tmp_path / "md2html.toml").write_text(
        'diagnose_exclude = ["README.md"]\n', encoding="utf-8"
    )
    r = runner.invoke(app, ["diagnose", str(tmp_path)])
    assert r.exit_code == 0, r.output
    assert "1 项按 diagnose_exclude 未检查" in r.output


def test_cli_broken_config_warns_but_still_healthy(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    (tmp_path / "md2html.toml").write_text("broken = = =\n", encoding="utf-8")
    r = runner.invoke(app, ["diagnose", str(tmp_path)])
    assert r.exit_code == 0, r.output
    assert "无法解析" in r.output
    assert "结构健康" in r.output


def test_exclude_field_does_not_break_build(tmp_path: Path):
    """关键回归：diagnose_exclude 写在 md2html.toml 里，build 不能报未知字段。"""
    from md2html.config import load_config

    _tree(tmp_path, HEALTHY)
    (tmp_path / "md2html.toml").write_text(
        'recursive = true\ndiagnose_exclude = ["14/"]\n', encoding="utf-8"
    )
    cfg = load_config(tmp_path / "md2html.toml")
    assert cfg.recursive is True
    # build 不解析该字段，Config 里也没有它
    assert not hasattr(cfg, "diagnose_exclude")


def test_exclude_key_matches_config_whitelist():
    from md2html import config, diagnose

    assert diagnose._EXCLUDE_KEY in config.OTHER_FIELDS


# ---------------- Frontmatter 接线 ----------------

def _overwrite_fm(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")


def test_frontmatter_problem_is_reported_with_path(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    _overwrite_fm(tmp_path / "14" / "261220Sun.md", "# 没有 frontmatter\n")
    report = check_repository(tmp_path)
    hits = [i for i in report.issues if i.kind == "frontmatter"]
    assert len(hits) == 1
    assert hits[0].rel == Path("14/261220Sun.md")
    assert "缺少被 --- 包裹的 Frontmatter" in hits[0].message


def test_short_diary_with_title_is_reported(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    _overwrite_fm(
        tmp_path / "14" / "261220Sun.md",
        "---\ntitle: 多余\ntype: origin\nmethod: manual\ndate: 261220Sun\n---\n",
    )
    report = check_repository(tmp_path)
    hits = [i for i in report.issues if i.kind == "frontmatter"]
    assert len(hits) == 1
    assert "[title]" in hits[0].message


def test_standard_diary_missing_title_is_reported(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    _overwrite_fm(
        tmp_path / "14" / "261219Sat" / "回望那天.md",
        "---\ntype: origin\nmethod: manual\ndate: 261219Sat\n---\n",
    )
    report = check_repository(tmp_path)
    assert any(i.kind == "frontmatter" and "[title]" in i.message
               for i in report.issues)


def test_unreviewed_method_is_reported(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    _overwrite_fm(
        tmp_path / "14" / "261219Sat" / "回望那天.md",
        "---\ntitle: 回望那天\ntype: origin\nmethod: ocr\ndate: 261219Sat\n---\n",
    )
    report = check_repository(tmp_path)
    assert any(i.kind == "frontmatter" and "尚未人工检查" in i.message
               for i in report.issues)


def test_excluded_diary_frontmatter_not_checked(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    (tmp_path / "md2html.toml").write_text(
        'diagnose_exclude = ["14/261220Sun.md"]\n', encoding="utf-8"
    )
    _overwrite_fm(tmp_path / "14" / "261220Sun.md", "# 没有 frontmatter\n")
    excludes, _ = _excludes(tmp_path)
    report = check_repository(tmp_path, excludes=excludes)
    assert report.ok is True
    assert report.excluded == [Path("14/261220Sun.md")]


# ---------------- -o 报告 ----------------

def test_cli_o_writes_named_report(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    _overwrite_fm(tmp_path / "14" / "261220Sun.md", "# 没有 frontmatter\n")
    out = tmp_path / "reports"
    r = runner.invoke(app, ["diagnose", str(tmp_path), "-o", str(out)])
    assert r.exit_code == 1, r.output
    files = list(out.glob("diagnose_*.md"))
    assert len(files) == 1
    assert files[0].name == f"diagnose_{__import__('datetime').date.today():%Y-%m-%d}.md"
    body = files[0].read_text(encoding="utf-8")
    assert "# md2html diagnose 体检报告" in body
    assert "14/261220Sun.md" in body
    assert "Frontmatter" in body
    assert "共发现 **1 处问题**" in body
    assert f"report: {files[0]}" in r.output


def test_cli_o_does_not_write_when_healthy(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    out = tmp_path / "reports"
    r = runner.invoke(app, ["diagnose", str(tmp_path), "-o", str(out)])
    assert r.exit_code == 0, r.output
    assert not out.exists()
    assert "report:" not in r.output


def test_cli_o_creates_missing_dir(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    _overwrite_fm(tmp_path / "14" / "261220Sun.md", "# 没有 frontmatter\n")
    out = tmp_path / "deep" / "nested" / "reports"
    r = runner.invoke(app, ["diagnose", str(tmp_path), "-o", str(out)])
    assert r.exit_code == 1
    assert len(list(out.glob("diagnose_*.md"))) == 1


def test_cli_o_warns_when_report_is_inside_repository(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    _overwrite_fm(tmp_path / "14" / "261220Sun.md", "# 没有 frontmatter\n")
    r = runner.invoke(app, ["diagnose", str(tmp_path), "-o", str(tmp_path)])
    assert r.exit_code == 1
    assert "hint: 报告写在检查目录内" in r.output


def test_report_lists_exclusions(tmp_path: Path):
    _tree(tmp_path, HEALTHY)
    (tmp_path / "README.md").write_text("# x\n", encoding="utf-8")
    (tmp_path / "md2html.toml").write_text(
        'diagnose_exclude = ["README.md"]\n', encoding="utf-8"
    )
    # 造一个问题，好让报告真的落盘
    _overwrite_fm(tmp_path / "14" / "261220Sun.md", "# 没有 frontmatter\n")
    out = tmp_path.parent / (tmp_path.name + "-reports")
    r = runner.invoke(app, ["diagnose", str(tmp_path), "-o", str(out)])
    assert r.exit_code == 1
    body = next(out.glob("diagnose_*.md")).read_text(encoding="utf-8")
    assert "本次未检查（diagnose_exclude）" in body
    assert "README.md" in body


def test_diagnose_help_mentions_output():
    r = runner.invoke(app, ["diagnose", "--help"])
    assert r.exit_code == 0
    assert "-o" in r.output and "diagnose_YYYY-MM-DD.md" in r.output
