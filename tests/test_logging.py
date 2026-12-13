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
def _reset_after():
    yield
    reset_cli_logging()


def _lines(text):
    if not text:
        return []
    return [m for m in (LINE.match(l) for l in text.splitlines() if l.strip()) if m]


def test_setup_returns_path_under_log_dir(tmp_path):
    reset_cli_logging()          # 上个用例的 handler 会让这里走"重复配置"分支
    p = setup_cli_logging()
    assert p == tmp_path / "logs" / "md2html.log"
    assert p.exists()


def test_log_dir_env_override(tmp_path, monkeypatch):
    custom = tmp_path / "custom"
    reset_cli_logging()
    monkeypatch.setenv("MD2HTML_LOG_DIR", str(custom))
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


def test_default_level_warning_on_console(tmp_path):
    r = runner.invoke(app, ["build", SAMPLE_DIR])
    assert r.exit_code == 0, r.stderr
    assert "log: " in r.stderr
    assert not [m for m in _lines(r.stderr) if m["level"] == "DEBUG"]
    # 默认 WARNING 且无警告时，控制台不该有格式化日志行；
    # 只剩末尾那句 log: 路径提示（typer.echo，不是日志记录）。
    assert not _lines(r.stderr), r.stderr
    assert r.stderr.strip().splitlines()[-1].startswith("log: "), r.stderr
    body = (tmp_path / "logs" / "md2html.log").read_text()
    debug = [m for m in _lines(body) if m["level"] == "DEBUG"]
    assert debug, "文件里恒为 DEBUG，至少应有启动记录"


def test_verbose_info(tmp_path):
    r = runner.invoke(app, ["-v", "build", SAMPLE_DIR])
    assert r.exit_code == 0, r.stderr
    levels = {m["level"] for m in _lines(r.stderr)}
    assert "INFO" in levels
    assert "DEBUG" not in levels
    assert any("转换完成" in m["msg"] for m in _lines(r.stderr)), r.stderr


def test_verbose_verbose_debug_from_core(tmp_path):
    r = runner.invoke(app, ["-vv", "build", SAMPLE_DIR])
    assert r.exit_code == 0, r.stderr
    names = {m["name"] for m in _lines(r.stderr)}
    assert any(n.endswith(".core") for n in names), f"核心模块的 DEBUG 必须出现: {names}"
    assert any("构造转换器" in m["msg"] for m in _lines(r.stderr))


def test_quiet_equals_error_level(tmp_path):
    r = runner.invoke(app, ["-q", "build", str(tmp_path / "nope")])
    assert r.exit_code == 2
    errs = [m for m in _lines(r.stderr) if m["level"] == "ERROR"]
    assert errs and all(m["name"].endswith(".cli") for m in errs), r.stderr
    assert "log: " not in r.stderr, "-q 时不要吱声"


def test_quiet_and_verbose_are_mutually_exclusive(tmp_path):
    for args in (["-q", "-v"], ["-vv", "-q"]):
        r = runner.invoke(app, args + ["build", SAMPLE_DIR])
        assert r.exit_code != 0
        assert "不能同时使用" in r.output + r.stderr


def test_logs_go_to_stderr_not_stdout(tmp_path):
    """真实 CLI：产物走 stdout、日志走 stderr，二者不混。

    CliRunner 会把 stderr 并进 stdout，所以这里用 subprocess 跑真实命令。
    """
    import subprocess
    import sys
    env = dict(__import__("os").environ, MD2HTML_LOG_DIR=str(tmp_path / "sub"))
    out = subprocess.run(
        [sys.executable, "-m", "md2html", "-vv", "build", SAMPLE_DIR],
        capture_output=True, text=True,
        cwd=str(REPO), env=env,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.startswith("<"), out.stdout[:200]
    assert not [m for m in _lines(out.stdout)], out.stdout
    assert _lines(out.stderr), out.stderr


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
    body = (tmp_path / "logs" / "md2html.log").read_text()
    line = body.splitlines()[-1]
    assert LINE.match(line), line
    assert not line.strip().startswith("{")


def test_missing_input_is_logged(tmp_path):
    r = runner.invoke(app, ["-q", "build", str(tmp_path / "nope")])
    assert r.exit_code == 2
    body = (tmp_path / "logs" / "md2html.log").read_text(encoding="utf-8")
    assert any("nope" in m["msg"] and m["level"] == "ERROR" and m["name"].endswith(".cli")
               for m in _lines(body)), body


def test_bad_config_is_logged(tmp_path):
    (tmp_path / "md2html.toml").write_text('styles = ["no-such.css"]\n', encoding="utf-8")
    r = runner.invoke(app, ["-q", "build", "."])
    assert r.exit_code == 2, r.stderr
    body = (tmp_path / "logs" / "md2html.log").read_text(encoding="utf-8")
    assert any("no-such.css" in m["msg"] and m["name"].endswith(".config")
               for m in _lines(body)), body


def test_repeat_setup_does_not_duplicate_lines(tmp_path):
    reset_cli_logging()
    setup_cli_logging(verbose=2)
    setup_cli_logging(verbose=2)
    get_logger("core").info("一次")
    body = (tmp_path / "logs" / "md2html.log").read_text()
    assert len([m for m in _lines(body) if m["msg"] == "一次"]) == 1, body


def test_library_call_without_cli_does_not_raise(tmp_path, caplog):
    """库侧直接调用：不配日志也不能炸，且不往 root 装 handler。"""
    before = list(logging.getLogger().handlers)
    text = (Path(SAMPLE_DIR) / "sample.md").read_text(encoding="utf-8")
    html = core.convert(text)
    assert "<!DOCTYPE html>" in html
    assert logging.getLogger().handlers == before
