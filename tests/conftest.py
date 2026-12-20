"""全测试共用的隔离环境。

两条约定过去散落在多个测试文件里，每份都手写一遍 monkeypatch，漏一个就会
出现「本地能过、别人机器上失败」或测试污染真实 home 的情况：

- ``DTC_TEST_CEILING`` 把 dtc.toml 的向上查找关进用例自己的 tmp_path；
- ``DTC_LOG_DIR`` 把日志钉进临时目录，用例结束复位 CLI 装的 handler。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from dtc.logging import LOG_DIR_ENV, reset_cli_logging


@pytest.fixture(scope="session", autouse=True)
def _session_log_dir(tmp_path_factory):
    """session 级预热夹具也别把日志写进 ~/.cache/dtc。

    用 os.environ 直接改：monkeypatch 是 function 级的，session 级拿不到。
    function 级夹具随后用 monkeypatch 覆盖成用例私有目录，退出时自动回到这里。
    """
    logdir = tmp_path_factory.mktemp("dtc-session-logs")
    old = os.environ.get(LOG_DIR_ENV)
    os.environ[LOG_DIR_ENV] = str(logdir)
    yield
    if old is None:
        os.environ.pop(LOG_DIR_ENV, None)
    else:
        os.environ[LOG_DIR_ENV] = old


@pytest.fixture
def dtc_log_dir(tmp_path_factory) -> Path:
    """本用例私有的日志目录，供需要断言日志内容的用例读取。"""
    return tmp_path_factory.mktemp("dtc-logs")


@pytest.fixture(autouse=True)
def _isolate_dtc_environment(tmp_path, dtc_log_dir, monkeypatch):
    """钉住配置查找上限与日志目录，结束时复位 CLI 装的 handler。

    日志目录刻意放在 tmp_path 之外：test_batch 用 tmp_path 当被测输入树，
    里面若多出一个 logs/ 子目录会被 plan_targets 计进 skipped_dirs。
    """
    monkeypatch.setenv("DTC_TEST_CEILING", str(tmp_path))
    monkeypatch.setenv(LOG_DIR_ENV, str(dtc_log_dir))
    yield
    reset_cli_logging()
