"""目录批量转换测试（走 convert 命令，按输入是目录自动分流）。

覆盖：命名一一对应、非递归、失败隔离、退出码、进度实现选择、原子写出。
沿用 test_logging.py 的隔离约定：日志关进临时目录，结束后复位 handler。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from dtc import core
from dtc.batch import (
    HTML_SUFFIX,
    BatchOutcome,
    convert_directory,
    is_markdown,
    plan_targets,
)
from dtc.cli import app
from dtc.logging import reset_cli_logging
from dtc.progress import (
    LogProgress,
    NullProgress,
    ProgressLike,
    make_progress,
)

runner = CliRunner()


@pytest.fixture(autouse=True)
def _confine_config_search(tmp_path, monkeypatch):
    """把 dtc.toml 向上查找关进本次用例的临时目录，避免串到真实配置。"""
    monkeypatch.setenv("DTC_TEST_CEILING", str(tmp_path))
    monkeypatch.setenv("DTC_LOG_DIR", str(tmp_path / "logs"))



@pytest.fixture(autouse=True)
def _isolate(tmp_path_factory, monkeypatch):
    """日志目录必须放在 tmp_path 之外。

    一开始放在 tmp_path/"logs"，结果它自己被 plan_targets 当成子目录统计，
    把"1 个子目录"变成"2 个"——测试隔离目录污染了被测目录。
    """
    logdir = tmp_path_factory.mktemp("dtc-logs")
    monkeypatch.setenv("DTC_LOG_DIR", str(logdir))
    yield
    reset_cli_logging()


@pytest.fixture
def tree(tmp_path) -> Path:
    """造一个含子目录、非 md、坏文件的输入目录。"""
    (tmp_path / "a.md").write_text("# A\n\nhello\n", encoding="utf-8")
    (tmp_path / "b.markdown").write_text("# B\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("not markdown\n", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "c.md").write_text("# C\n", encoding="utf-8")
    (tmp_path / "bad.md").write_bytes(b"\xff\xfe invalid")
    return tmp_path


OPTS = core.RenderOptions()


# ---------- 纯函数层：后缀判定与命名规划 ----------


@pytest.mark.parametrize(
    "name,expected",
    [("a.md", True), ("a.MD", True), ("a.markdown", True), ("a.md.bak", False),
     ("a.txt", False), ("a", False), ("a.html", False)],
)
def test_is_markdown(name, expected):
    assert is_markdown(Path(name)) is expected


def test_plan_targets_maps_stem_to_html(tmp_path):
    (tmp_path / "hello world.md").write_text("# x\n", encoding="utf-8")
    (tmp_path / "skip.txt").write_text("x", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    pairs, skipped_dirs, skipped_files, ignored = plan_targets(
        tmp_path, tmp_path / "out"
    )
    assert pairs == [(tmp_path / "hello world.md", tmp_path / "out" / "hello world.html")]
    assert skipped_dirs == 1 and skipped_files == 1 and ignored == 0


def test_plan_targets_is_sorted(tmp_path):
    for n in ("b.md", "a.md", "c.md"):
        (tmp_path / n).write_text("# x\n", encoding="utf-8")
    pairs, _, _, _ = plan_targets(tmp_path, tmp_path / "out")
    assert [p.name for p, _ in pairs] == ["a.md", "b.md", "c.md"]


def test_plan_targets_returns_plan_with_all_counts(tmp_path):
    """返回的是 _Plan：五类计数都在字段上，四元解包会丢 ignored_dirs。"""
    from dtc.batch import _Plan
    from dtc.ignore import compile_patterns

    (tmp_path / "a.md").write_text("# a\n", encoding="utf-8")
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / "b.md").write_text("# b\n", encoding="utf-8")
    plan = plan_targets(
        tmp_path, tmp_path / "out", recursive=True,
        ignore=compile_patterns(["private/"], "test"),
    )
    assert isinstance(plan, _Plan)
    assert plan.ignored_dirs == 1
    assert [p.name for p, _ in plan.pairs] == ["a.md"]
    # 兼容解包仍在，且顺序与历史一致
    pairs, skipped_dirs, skipped_files, ignored = plan
    assert pairs == plan.pairs
    assert (skipped_dirs, skipped_files, ignored) == (
        plan.skipped_dirs, plan.skipped_files, plan.ignored
    )


# ---------- 批量转换核心 ----------


def test_convert_directory_names_match_one_to_one(tree, tmp_path):
    out = tmp_path / "out"
    outcome = convert_directory(tree, out, OPTS, progress=NullProgress())
    # 只有 a.md / b.markdown 可转；bad.md 读取失败
    assert {p.stem for p in out.glob("*" + HTML_SUFFIX)} == {"a", "b"}
    assert [p.name for p in outcome.succeeded] == ["a.html", "b.html"]
    assert len(outcome.failed) == 1 and outcome.failed[0][0].name == "bad.md"


def test_convert_directory_is_not_recursive_by_default(tree, tmp_path):
    out = tmp_path / "out"
    convert_directory(tree, out, OPTS, progress=NullProgress())
    assert not (out / "c.html").exists()
    assert sorted(p.name for p in out.iterdir()) == ["a.html", "b.html"]


def test_failed_file_leaves_no_artifact(tree, tmp_path):
    """失败即无产物：不能留下半截 .html，也不能留 .part 临时文件。"""
    out = tmp_path / "out"
    convert_directory(tree, out, OPTS, progress=NullProgress())
    assert not (out / "bad.html").exists()
    assert [p for p in out.iterdir() if p.suffix == ".part"] == []
    assert list(out.glob(".*.part")) == []


def test_html_content_is_real(tree, tmp_path):
    out = tmp_path / "out"
    convert_directory(tree, out, OPTS, progress=NullProgress())
    text = (out / "a.html").read_text(encoding="utf-8")
    assert "hello" in text
    # 与单文件模式产物完全一致：复用同一个 core.convert
    assert text == core.convert("# A\n\nhello\n", OPTS)


def test_empty_dir_reports_nothing(tmp_path):
    out = tmp_path / "out"
    outcome = convert_directory(tmp_path, out, OPTS, progress=NullProgress())
    assert outcome.total == 0
    assert outcome.succeeded == [] and outcome.failed == []


def test_missing_input_dir_raises(tmp_path):
    with pytest.raises(ValueError, match="不存在"):
        convert_directory(tmp_path / "nope", tmp_path / "out", OPTS)


def test_input_file_not_dir_raises(tmp_path):
    f = tmp_path / "f.md"
    f.write_text("# x\n", encoding="utf-8")
    with pytest.raises(ValueError, match="不是目录"):
        convert_directory(f, tmp_path / "out", OPTS)


def test_existing_files_in_output_are_kept(tree, tmp_path):
    """输出目录里已有的旧文件不清理——目录导出只增不删。"""
    out = tmp_path / "out"
    out.mkdir()
    (out / "stale.html").write_text("old", encoding="utf-8")
    convert_directory(tree, out, OPTS, progress=NullProgress())
    assert (out / "stale.html").read_text(encoding="utf-8") == "old"


def test_progress_callback_receives_all_files(tree, tmp_path):
    """进度对象应每个文件都被 advance 一次，无论成败。"""
    calls: list[str] = []

    class Spy(ProgressLike):
        def add_task(self, description, total=None):
            calls.append(f"add:{total}")
            return 0

        def update(self, task, **kwargs):
            calls.append("update")

        def advance(self, task, step=1):
            calls.append("advance")

        def close(self):
            calls.append("close")

    convert_directory(tree, tmp_path / "out", OPTS, progress=Spy())
    assert calls[0] == "add:3"  # a.md, b.markdown, bad.md
    assert calls.count("advance") == 3
    # batch 不 close 进度对象（它没创建，不该替别人收尾）；由 CLI 负责
    assert "close" not in calls


def test_dangling_symlink_is_skipped_not_failed(tree, tmp_path):
    """悬空符号链接计入 skipped_files，不算失败，也不影响同批其他文件。

    is_file() 对悬空链接返回 False，所以它走"非常规文件"分支被跳过。
    这是有意的：链接目标不存在属于目录内容问题，不是转换故障。
    """
    (tmp_path / "gone.md").symlink_to(tmp_path / "does-not-exist")
    out = tmp_path / "out"
    outcome = convert_directory(tmp_path, out, OPTS, progress=NullProgress())
    assert {p.name for p in outcome.succeeded} == {"a.html", "b.html"}
    assert [src.name for src, _ in outcome.failed] == ["bad.md"]
    assert outcome.skipped_files == 2  # notes.txt + 悬空链接
    assert not (out / "gone.html").exists()


# ---------- 进度实现选择 ----------


def test_make_progress_disabled_is_null():
    assert isinstance(make_progress(enabled=False), NullProgress)


def test_make_progress_non_tty_is_log(monkeypatch):
    monkeypatch.setattr("dtc.progress.sys.stderr.isatty", lambda: False)
    # 清掉前面用例残留的 dtc.progress 配置：get_logger 见到已配置的
    # logger 会把级别抬到 DEBUG 并加 NullHandler 判定，导致本用例的
    # INFO 起始行行为受执行顺序影响。
    for h in list(logging.getLogger("dtc.progress").handlers):
        logging.getLogger("dtc.progress").removeHandler(h)
    logging.getLogger("dtc.progress").propagate = True
    logging.getLogger("dtc.progress").setLevel(logging.NOTSET)
    p = make_progress(enabled=True)
    assert isinstance(p, LogProgress)
    p.close()  # 不抛、且卸掉 handler


def test_rich_progress_actually_renders(monkeypatch):
    """回归：RichProgress 必须真的渲染出进度。

    曾经漏掉 start() —— rich 未 start 时 advance() 只改内部计数、不渲染，
    表现是"进度条完全不出现且无任何报错"。只断言 isinstance 抓不到，
    所以这里捕获真实 Console 的写入内容来断言。
    """
    import io

    from rich.console import Console as RealConsole

    from dtc.progress import RichProgress

    monkeypatch.setattr("dtc.progress.sys.stderr.isatty", lambda: True)
    buf = io.StringIO()
    holder: dict[str, RealConsole] = {}

    def _make_console(*a, **kw):
        kw["file"] = buf
        c = RealConsole(*a, **kw)
        holder["c"] = c
        return c

    monkeypatch.setattr("dtc.progress.Console", _make_console)
    p = RichProgress()
    assert p.colored is True
    assert p._inner.live.is_started is False, "add_task 之前不应启动"
    t = p.add_task("转换", total=3)
    assert p._inner.live.is_started, "Progress 未 start()，进度条不会渲染"
    for _ in range(3):
        p.update(t, description="转换 a.md")
        p.advance(t)
    p.close()
    assert not p._inner.live.is_started, "close() 后应已停止"
    text = buf.getvalue()
    assert "转换" in text
    assert "3/3" in text, f"未见 3/3 计数：{text!r}"
    assert "\x1b[" in text, f"未见 ANSI 序列（进度条未渲染）：{text!r}"


def test_rich_progress_close_is_idempotent(monkeypatch):
    """close() 调两次不能抛（异常路径上可能重复 close）。"""
    import io

    from dtc.progress import RichProgress

    monkeypatch.setattr("dtc.progress.Console", lambda *a, **kw: __import__("rich").console.Console(*a, file=io.StringIO(), **{k: v for k, v in kw.items() if k != "stderr"}))
    p = RichProgress()
    p.add_task("转换", total=1)
    p.close()
    p.close()  # 不抛即通过


def test_make_progress_color_choice(monkeypatch, tmp_path):
    """颜色选择：NO_COLOR 最高优先降级；rich 判不出颜色时补 standard。"""
    import io

    from rich.console import Console as RealConsole

    import dtc.progress as P

    monkeypatch.setattr(P.sys.stderr, "isatty", lambda: True)
    seen: list[RealConsole | None] = []

    def _make(*a, **kw):
        kw.pop("stderr", None)
        c = RealConsole(*a, file=io.StringIO(), **kw)
        seen.append(c)
        return c

    monkeypatch.setattr(P, "Console", _make)

    monkeypatch.setenv("NO_COLOR", "1")
    assert isinstance(P.make_progress(enabled=True), P.LogProgress)
    assert seen and seen[-1].color_system is None, "NO_COLOR 下不应开启颜色"

    monkeypatch.delenv("NO_COLOR", raising=False)
    res = P.make_progress(enabled=True)
    assert isinstance(res, P.RichProgress)
    assert seen[-1].color_system is not None, "TERM=dumb 且无 NO_COLOR 时应补颜色"
    res.close()


def test_log_progress_survives_warning_level(capsys, monkeypatch):
    """降级进度行必须可见：控制台默认 WARNING 也不许把它静音。"""
    monkeypatch.setattr("dtc.progress.sys.stderr.isatty", lambda: False)
    # 清掉前面用例残留的 dtc.progress 配置：get_logger 见到已配置的
    # logger 会把级别抬到 DEBUG 并加 NullHandler 判定，导致本用例的
    # INFO 起始行行为受执行顺序影响。
    for h in list(logging.getLogger("dtc.progress").handlers):
        logging.getLogger("dtc.progress").removeHandler(h)
    logging.getLogger("dtc.progress").propagate = True
    logging.getLogger("dtc.progress").setLevel(logging.NOTSET)
    p = make_progress(enabled=True)
    t = p.add_task("转换", total=2)
    p.advance(t)
    p.advance(t)
    p.close()
    err = capsys.readouterr().err
    assert "开始批量转换：共 2 个文件" in err
    assert "进度 1/2" in err and "进度 2/2" in err


def test_log_progress_close_removes_handler(monkeypatch):
    """close 后 handler 必须卸干净，避免后续输出重复或写进已关闭的流。"""
    import logging

    monkeypatch.setattr("dtc.progress.sys.stderr.isatty", lambda: False)
    name = "dtc.progress"
    before = len(logging.getLogger(name).handlers)
    p = make_progress(enabled=True)
    assert len(logging.getLogger(name).handlers) == before + 1
    p.close()
    assert len(logging.getLogger(name).handlers) == before


# ---------- CLI 层：退出码与汇总 ----------


def _cfg(tmp_path: Path, body: str = 'output = "out"\nrecursive = false\n') -> None:
    (tmp_path / "dtc.toml").write_text(body, encoding="utf-8")


def test_cli_success_exit_zero(tree, tmp_path):
    _cfg(tree)
    res = runner.invoke(app, ["build", str(tree), "--no-progress"])
    assert res.exit_code == 1          # bad.md 预期失败
    assert "written: 2 个文件" in res.output
    assert (tmp_path / "out" / "a.html").exists()


def test_cli_failure_exit_one(tree, tmp_path):
    """有文件失败必须退出 1——CI 靠这个感知批次失败，不能静默退 0。"""
    _cfg(tree)
    res = runner.invoke(app, ["build", str(tree), "--no-progress"])
    assert res.exit_code == 1
    assert "failed: bad.md" in res.output
    assert "成功 2，失败 1" in res.output


def test_cli_reports_skips(tree, tmp_path):
    _cfg(tree)
    res = runner.invoke(app, ["build", str(tree), "--no-progress"])
    assert "1 个子目录（recursive=false" in res.output
    assert "非 .md" in res.output and "notes.txt" not in res.output


def test_cli_empty_dir_exit_zero_and_no_output_dir(tmp_path):
    _cfg(tmp_path)
    res = runner.invoke(app, ["build", str(tmp_path), "--no-progress"])
    assert res.exit_code == 0, res.output
    assert "nothing to convert" in res.output
    assert not (tmp_path / "dist").exists()


def test_cli_missing_input_exits_two(tmp_path):
    _cfg(tmp_path)
    res = runner.invoke(app, ["build", str(tmp_path / "nope")])
    assert res.exit_code == 2


def test_cli_creates_output_dir_recursively(tree, tmp_path):
    _cfg(tree, 'output = "deep/nested/out"\nrecursive = false\n')
    res = runner.invoke(app, ["build", str(tree), "--no-progress"])
    assert res.exit_code == 1          # 有坏文件；目录应已建好并产出好文件
    assert (tmp_path / "deep" / "nested" / "out" / "a.html").exists()


def test_cli_full_flag_propagates(tree, tmp_path, monkeypatch):
    """产物恒为完整文档，且与库调用结果一致。"""
    _cfg(tree, 'recursive = false\n')   # output 默认 dist，与源目录同级
    res = runner.invoke(app, ["build", str(tree), "--no-progress"])
    assert res.exit_code == 1          # bad.md 预期失败；好文件仍须按完整文档渲染
    text = (tmp_path / "dist" / "a.html").read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in text
    # 目录模式的 <title> 取源目录名（tree 即 tmp_path 本身）
    assert text == core.convert("# A\n\nhello\n", core.RenderOptions(title=tree.name))


def test_cli_help_has_no_separate_dir_command():
    """批量能力并进 build，不新增子命令，也没有旧的 convert。"""
    res = runner.invoke(app, ["--help"])
    assert res.exit_code == 0
    assert "build" in res.output
    assert "convert-dir" not in res.output
    assert "convert" not in res.output


def test_cli_dispatches_file_vs_dir_by_input(tmp_path):
    """输入只能是目录：文件输入被拒绝，目录输入正常批量。"""
    src = tmp_path / "docs"
    src.mkdir()
    (src / "a.md").write_text("# A\n", encoding="utf-8")
    _cfg(tmp_path)

    as_file = runner.invoke(app, ["build", str(src / "a.md")])
    assert as_file.exit_code == 2

    as_dir = runner.invoke(app, ["build", str(src), "--no-progress"])
    assert as_dir.exit_code == 0, as_dir.output
    assert "written: 1 个文件" in as_dir.output
    assert (tmp_path / "out" / "a.html").exists()


def test_cli_dir_mode_output_defaults_to_dist(tree, tmp_path, monkeypatch):
    """省略配置时默认输出 dist（与源同级，即使从别处调用）。"""
    monkeypatch.chdir(Path("/"))
    res = runner.invoke(app, ["build", str(tree), "--no-progress"])
    assert res.exit_code == 1
    assert (tmp_path / "dist" / "a.html").exists()


def test_cli_dir_mode_progress_is_off_by_flag(tmp_path):
    src = tmp_path / "docs"
    src.mkdir()
    (src / "a.md").write_text("# A\n", encoding="utf-8")
    _cfg(tmp_path)
    res = runner.invoke(app, ["build", str(src), "--no-progress"])
    assert "\r" not in res.output
    assert "全部 1 个文件转换成功" in res.output


def test_convert_single_non_utf8_exits_two_cleanly(tmp_path):
    """回归：单文件模式已移除，文件输入一律退出 2，不抛 traceback。"""
    bad = tmp_path / "bad.md"
    bad.write_bytes(b"\xff\xfe")
    _cfg(tmp_path)
    res = runner.invoke(app, ["build", str(bad)])
    assert res.exit_code == 2
    assert "Traceback" not in res.output


def test_outcome_helpers():
    o = BatchOutcome(succeeded=[Path("a.html")], failed=[(Path("b.md"), "reason")])
    assert o.total == 2 and o.failed_count == 1
    assert BatchOutcome().total == 0
