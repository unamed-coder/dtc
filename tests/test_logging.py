"""日志层测试：-v/-q 级别、stderr、永远落盘、库侧不污染。"""

from __future__ import annotations

import logging
from pathlib import Path
import re

import pytest
from typer.testing import CliRunner

from md2html import core, logging as mlog
from md2html.cli import app
from md2html.logging import get_logger, reset_cli_logging, setup_cli_logging

REPO = Path(__file__).resolve().parent.parent
SAMPLE_DIR = str(REPO / "examples")

# 本仓库的 click 版本较旧，CliRunner 不支持 mix_stderr=False，stderr 会并进
# stdout。因此「日志走 stderr」不改用它验证，改由 test_logs_go_to_stderr_not_stdout
# 直接调用 setup_cli_logging 传 StringIO 来验证。
runner = CliRunner()


LINE = re.compile(
    # 控制台格式 "LEVEL   md2html.xxx | 消息"（无时间戳）；文件多一列毫秒时间戳
    r"^(?:(?P<time>\S+ \S+\.\d{3}) )?(?P<level>\w+)\s+(?P<name>md2html(?:\.\w+)?) \| (?P<msg>.*)$"
)


@pytest.fixture(autouse=True)
def _isolate_log_dir(tmp_path, monkeypatch):
    """把日志目录钉到用例私有目录。

    生产默认走 ~/.cache/md2html，测试绝不能碰它：既会污染开发者机器，
    又会读到别的用例甚至别的运行留下的日志，断言随机飘。必须在
    setup_cli_logging 之前设好——log_path() 每次调用都现读环境变量。
    """
    monkeypatch.setenv(mlog.LOG_DIR_ENV, str(tmp_path / "logs"))
    yield
    reset_cli_logging()


@pytest.fixture(autouse=True)
def sample_dir(tmp_path, monkeypatch):
    """把 examples/ 复制一份到临时目录，让用例构建副本而不是仓库原件。

    为什么必须复制：本模块多个用例直接 build 仓库里的 examples/，而该
    目录**故意不放** md2html.toml（要测的是"没配置时走默认值"这条路径），
    于是输出落到默认的 examples/dist/——真实写进仓库。它被 .gitignore
    的 dist/ 规则遮住，git status 看着干净，所以很容易以为"已经隔离了"。

    隔离判据不是"git status 干净"，而是"跑完测试后仓库里没有新增文件"。

    复制而不是改写 SAMPLE_DIR 常量：常量仍指向真实目录，供只读用例
    （读 sample.md 源码）使用；构建类用例改用本 fixture 的返回值。
    """
    import shutil

    dest = tmp_path / "notes"
    shutil.copytree(REPO / "examples", dest)
    # 配置查找上限钉在本用例目录，避免向上命中仓库根那份 md2html.toml
    monkeypatch.setenv("MD2HTML_TEST_CEILING", str(tmp_path))
    return str(dest)


def _body(tmp_path):
    return (tmp_path / "logs" / mlog.LOG_FILENAME).read_text(encoding="utf-8")


def _lines(text):
    if not text:
        return []
    return [m for m in (LINE.match(l) for l in text.splitlines() if l.strip()) if m]


def test_setup_returns_path_under_log_dir(tmp_path):
    reset_cli_logging()          # 上个用例的 handler 会让这里走"重复配置"分支
    p = setup_cli_logging()
    assert p == tmp_path / "logs" / mlog.LOG_FILENAME
    assert p.exists()


def test_log_dir_env_override(tmp_path, monkeypatch):
    custom = tmp_path / "custom"
    reset_cli_logging()
    monkeypatch.setenv(mlog.LOG_DIR_ENV, str(custom))
    p = setup_cli_logging()
    assert p == custom / "md2html.log"
    assert p.exists()


def test_library_logger_has_only_null_handler_by_default():
    reset_cli_logging()
    log = get_logger("core")
    assert log.name == "md2html.core"
    assert not log.handlers, log.handlers
    assert log.propagate is True
    # 打一条不应产生任何输出，也不应触发 root 的 "No handlers" 警告
    log.debug("库侧静默")


def test_default_level_warning_on_console(tmp_path, sample_dir):
    r = runner.invoke(app, ["build", sample_dir])
    assert r.exit_code == 0, r.stderr
    assert "log: " in r.stderr
    assert not [m for m in _lines(r.stderr) if m["level"] == "DEBUG"]
    # 默认 WARNING 且无警告时，控制台不该有格式化日志行；
    # 只剩末尾那句 log: 路径提示（typer.echo，不是日志记录）。
    assert not _lines(r.stderr), r.stderr
    assert r.stderr.strip().splitlines()[-1].startswith("log: "), r.stderr
    body = _body(tmp_path)
    debug = [m for m in _lines(body) if m["level"] == "DEBUG"]
    assert debug, "文件里恒为 DEBUG，至少应有启动记录"


def test_verbose_info(tmp_path, sample_dir):
    r = runner.invoke(app, ["-v", "build", sample_dir])
    assert r.exit_code == 0, r.stderr
    levels = {m["level"] for m in _lines(r.stderr)}
    assert "INFO" in levels
    assert "DEBUG" not in levels
    assert any("转换完成" in m["msg"] for m in _lines(r.stderr)), r.stderr


def test_verbose_verbose_debug_from_core(tmp_path, sample_dir):
    r = runner.invoke(app, ["-vv", "build", sample_dir])
    assert r.exit_code == 0, r.stderr
    names = {m["name"] for m in _lines(r.stderr)}
    assert any(n.endswith(".core") for n in names), f"核心模块的 DEBUG 必须出现: {names}"
    assert any("构造转换器" in m["msg"] for m in _lines(r.stderr))


def test_quiet_equals_error_level(tmp_path):
    """-q 下错误仍要可见，但那句 "log:" 路径提示该闭嘴。

    用坏配置触发错误：目录不存在会被 typer 的 exists=True 拦下、
    空目录只是 WARNING 且退出 0，两者都不产出 ERROR 记录。
    """
    (tmp_path / "md2html.toml").write_text('output = [1, 2]\n', encoding="utf-8")
    (tmp_path / "a.md").write_text("# x\n", encoding="utf-8")
    r = runner.invoke(app, ["-q", "build", str(tmp_path)])
    assert r.exit_code == 2, r.stderr
    errs = [m for m in _lines(r.stderr) if m["level"] == "ERROR"]
    assert errs and all(m["name"].endswith(".cli") for m in errs), r.stderr
    assert "log: " not in r.stderr, "-q 时不要吱声"


def test_quiet_and_verbose_are_mutually_exclusive(tmp_path, sample_dir):
    for args in (["-q", "-v"], ["-vv", "-q"]):
        r = runner.invoke(app, args + ["build", sample_dir])
        assert r.exit_code != 0
        assert "不能同时使用" in r.output + r.stderr


def test_logs_go_to_stderr_not_stdout(tmp_path, sample_dir):
    """真实 CLI：成功摘要走 stdout、日志走 stderr，二者不混。

    CliRunner 会把 stderr 并进 stdout，所以这里用 subprocess 跑真实命令。
    批量模式把 HTML 写成文件，stdout 只剩摘要——stdout 必须是纯文本，
    任何一行格式化日志混进去都算失败。
    """
    import os
    import subprocess
    import sys
    env = dict(os.environ, **{mlog.LOG_DIR_ENV: str(tmp_path / "sub")})
    out = subprocess.run(
        [sys.executable, "-m", "md2html", "-vv", "build", sample_dir],
        capture_output=True, text=True,
        cwd=str(REPO), env=env,
    )
    assert out.returncode == 0, out.stderr
    assert "written:" in out.stdout, out.stdout[:200]
    # stdout 里不许出现任何一行格式化日志
    assert not [m for m in _lines(out.stdout)], out.stdout
    assert _lines(out.stderr), out.stderr
    # 日志确实落盘到被隔离的目录，没碰 ~/.cache
    assert (tmp_path / "sub" / mlog.LOG_FILENAME).exists()


def test_console_handler_targets_stderr(tmp_path):
    import io
    err = io.StringIO()
    reset_cli_logging()
    setup_cli_logging(verbose=1, stream=err)
    get_logger("core").info("探测")
    assert "探测" in err.getvalue()


def test_log_line_is_structured_text_not_json(tmp_path):
    setup_cli_logging(verbose=2)
    get_logger("core").info("转换完成: a -> b")
    body = _body(tmp_path)
    line = body.splitlines()[-1]
    assert LINE.match(line), line
    assert not line.strip().startswith("{")


def test_config_error_is_logged_not_only_printed(tmp_path):
    """配置出错时，控制台报错之外还必须落进日志文件。

    只 echo 不记录的话，CI 里那份日志就查不到根因——这是本测试守的东西。
    """
    # 用 TOML 语法错触发：config 层只抛异常，记录 ERROR 的是 cli 层。
    # （highlight 主题名目前不做校验，非法名会被当成 cdnjs 路径照常注入，
    #  所以不能用它来造配置错误。）
    (tmp_path / "md2html.toml").write_text('output = "site\n', encoding="utf-8")
    (tmp_path / "a.md").write_text("# x\n", encoding="utf-8")
    r = runner.invoke(app, ["-q", "build", str(tmp_path)])
    assert r.exit_code == 2, r.stderr
    body = _body(tmp_path)
    errs = [m for m in _lines(body) if m["level"] == "ERROR"]
    assert errs, body
    assert any("md2html.toml" in m["msg"] for m in errs), body


def test_bad_config_is_logged(tmp_path, monkeypatch):
    (tmp_path / "md2html.toml").write_text('styles = ["no-such.css"]\n', encoding="utf-8")
    (tmp_path / "a.md").write_text("# x\n", encoding="utf-8")
    # 必须用绝对路径：CliRunner 的 cwd 是固定值，monkeypatch.chdir 改不到它，
    # 写 "." 会让配置查找从错误的基准开始，用例假绿。
    r = runner.invoke(app, ["-q", "build", str(tmp_path)])
    assert r.exit_code == 2, r.stderr
    body = _body(tmp_path)
    errs = [m for m in _lines(body) if m["level"] == "ERROR"]
    assert any("no-such.css" in m["msg"] for m in errs), body
    # 抛异常的模块（config）与记录错误的模块（cli）不是同一个，
    # 这里只关心"错误被记下来了"，不绑定具体模块名。
    assert errs and all(m["name"].startswith("md2html.") for m in errs), body


def test_repeat_setup_does_not_duplicate_lines(tmp_path):
    reset_cli_logging()
    setup_cli_logging(verbose=2)
    setup_cli_logging(verbose=2)
    get_logger("core").info("一次")
    body = _body(tmp_path)
    assert len([m for m in _lines(body) if m["msg"] == "一次"]) == 1, body


def test_library_call_without_cli_does_not_raise(tmp_path, caplog):
    """库侧直接调用：不配日志也不能炸，且不往 root 装 handler。"""
    before = list(logging.getLogger().handlers)
    text = (Path(SAMPLE_DIR) / "sample.md").read_text(encoding="utf-8")
    html = core.convert(text)
    assert "<!DOCTYPE html>" in html
    assert logging.getLogger().handlers == before


def test_build_does_not_write_into_repository(tmp_path, sample_dir):
    """跑 build 不得在仓库里留下任何新文件——污染防回归哨兵。

    来历：本模块曾有 5 个用例直接 build 仓库里的 examples/，而该目录
    **故意不放** md2html.toml（要测的是"没配置时走默认值"），于是输出
    落到默认的 examples/dist/。它被 .gitignore 的 dist/ 规则遮住，
    git status 一直显示干净，污染藏了很久——我上一轮还向用户声称
    "已清掉、不影响"，其实每次跑测试它都会重新生成。

    为什么不用全仓快照差集：同一模块里其他用例先跑时也会建出
    examples/dist，快照的 before 就已经含它，差集为空 → 哨兵假绿
    （我实测踩到过这个坑）。所以这里只盯这一条已知会漏的路径，
    并在开头先铲掉它，保证测的是"本次调用"而不是"历史遗留"。
    """
    import shutil

    leaked_path = REPO / "examples" / "dist"
    if leaked_path.exists():
        shutil.rmtree(leaked_path)

    r = runner.invoke(app, ["-vv", "build", sample_dir])
    assert r.exit_code == 0, r.stderr

    assert not leaked_path.exists(), (
        f"测试把产物写进了仓库：{leaked_path.relative_to(REPO)}"
        "（被 .gitignore 遮住，git status 看不出来）"
    )
    # 构建副本目录是允许的：它在 tmp_path 里
    assert (Path(sample_dir) / "dist" / "sample.html").exists()
