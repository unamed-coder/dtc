"""日志层：给 CLI 与转换核心统一打点。

设计取舍：

* **库侧永不装 handler。** 按 Python 日志规范，库只 ``getLogger(__name__)``
  打记录，再挂一个 :class:`logging.NullHandler` 兜底——这样别人把 dtc
  当库调用时，既不会看到 "No handlers could be found"，也不会反向污染宿主
  应用的 root logger。只有 CLI 显式调用 :func:`setup_cli_logging` 才会真正
  接上输出。
* **控制台走 stderr。** stdout 留给转换产物，保证 ``dtc a.md > out.html``
  拿到的永远是纯 HTML，不会被日志污染。
* **永远落盘。** 不管什么级别，日志都同时写进一个文件；控制台只承担
  "实时看"，文件承担"事后查"。文件级别恒为 DEBUG，比控制台更细，
  这样 -q 静音时排查线索也没丢。
* **结构化、非 JSON。** 每行 ``时间 级别 名字: 消息``，人眼友好、grep 友好；
  JPEG 之类的二进制噪音不会混进来。
"""

from __future__ import annotations

import logging
import os
import sys
from contextlib import suppress
from pathlib import Path

__all__ = [
    "LOG_DIR_ENV",
    "LOG_FILENAME",
    "get_logger",
    "log_path",
    "setup_cli_logging",
]

#: 日志目录的环境变量覆盖名。测试与 CI 用它把日志关进临时目录。
LOG_DIR_ENV = "DTC_LOG_DIR"

#: 日志文件名。单个文件持续追加，按次运行靠首行时间戳区分。
LOG_FILENAME = "dtc.log"

#: 日志行格式。控制台与文件共用，文件多一列毫秒。
_CONSOLE_FORMAT = "%(levelname)-7s %(name)s | %(message)s"
_FILE_FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_CONSOLE_LEVELS: dict[int, int] = {
    0: logging.WARNING,  # 默认：只在真出问题时出声
    1: logging.INFO,     # -v
    2: logging.DEBUG,    # -vv
}

def get_logger(name: str | None = None) -> logging.Logger:
    """取一个库内 logger。

    库侧一律通过它打日志。CLI 配置的是 ``dtc`` 这个顶层 logger，
    子模块 logger 靠 propagate 汇到它那里，所以这里不挂 handler。

    若 CLI 已经配好日志（``setup_cli_logging`` 调过），新取到的 logger
    会被一并钉成 DEBUG——否则懒加载模块在配置之后才 import 时，
    它的级别会停在 NOTSET 继承链上，DEBUG 记录在 logger 自身那关就被
    丢掉。细节过滤一律交给 handler 的级别，logger 侧只负责放行。
    """
    # 统一挂到 "dtc" 命名空间下：get_logger("core") -> "dtc.core"。
    # 早期版本用裸名 "core"，它不在 CLI 配置的 logger 树里，记录不会经过
    # CLI 装的 handler，日志凭空消失。
    if not name or name in {"root", "dtc"}:
        full = "dtc"
    elif name.startswith("dtc."):
        full = name
    else:
        full = f"dtc.{name}"
    logger = logging.getLogger(full)
    configured = bool(logging.getLogger("dtc").handlers) and not any(
        isinstance(h, logging.NullHandler) for h in logging.getLogger("dtc").handlers
    )
    if configured and name and not any(
        isinstance(h, logging.NullHandler) for h in logger.handlers
    ):
        # CLI 已配好日志后才新建的 logger 放行走 DEBUG；库侧预建的 logger
        # 已在 setup 里统一处理过，这里别再动，免得覆盖测试等的设置。
        logger.setLevel(logging.DEBUG)
    return logger


def log_path() -> Path:
    """日志文件的最终位置。

    优先 ``DTC_LOG_DIR``；否则按平台选缓存目录：
    Windows 用 ``%LOCALAPPDATA%``，其余用 ``$XDG_CACHE_HOME`` 或
    ``~/.cache``。目录在这里只计算、不创建——真正落盘时才建，
    免得只跑 ``--help`` 也在用户机器上留下空目录。
    """
    override = os.environ.get(LOG_DIR_ENV)
    if override:
        return Path(override).expanduser() / LOG_FILENAME

    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / "dtc" / LOG_FILENAME
        return Path.home() / "AppData" / "Local" / "dtc" / LOG_FILENAME

    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg).expanduser() / "dtc" / LOG_FILENAME
    return Path.home() / ".cache" / "dtc" / LOG_FILENAME


def _make_file_handler(path: Path) -> logging.Handler | None:
    """建文件 handler。打不开返回 None——日志落不了盘不能反过来搞挂转换。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(path, encoding="utf-8")
    except OSError:
        return None
    handler.setFormatter(logging.Formatter(_FILE_FORMAT, datefmt=_DATE_FORMAT))
    handler.setLevel(logging.DEBUG)
    return handler


class _StderrHandler(logging.StreamHandler):
    """每次写时取 sys.stderr，兼容 pytest capsys 对 stderr 的替换。"""

    def __init__(self) -> None:
        super().__init__(None)

    @property
    def stream(self):
        return sys.stderr

    @stream.setter
    def stream(self, value):
        # logging.StreamHandler.__init__ 会回写 self.stream，这里忽略即可。
        pass

    def emit(self, record):
        # 被替换过的 stream 已关闭（pytest 每个用例结束都会关），
        # 日志不能因此把程序搞挂。
        with suppress(ValueError, OSError):
            super().emit(record)


def _make_console_handler(stream) -> logging.Handler:
    """控制台 handler。stream=None 表示「当前 stderr」，用 _StderrHandler
    以便每次写时重新取 sys.stderr（兼容 pytest capsys 的替换）。

    无论走哪条分支，formatter 一定在这里挂上。
    """
    handler: logging.Handler = (
        _StderrHandler() if stream is None else logging.StreamHandler(stream)
    )
    handler.setFormatter(logging.Formatter(_CONSOLE_FORMAT))
    return handler


def setup_cli_logging(verbose: int = 0, quiet: bool = False, *, stream=None) -> Path | None:
    """CLI 启动时调用一次，接上控制台与文件输出。

    ``verbose`` 是 ``-v`` 出现的次数（0/1/2），``quiet`` 对应 ``-q``。
    两者互斥已在 CLI 层校验，这里以 quiet 优先——真同时进来时按
    最安静的处理，避免出现"既要又不要"的半吊子级别。

    返回实际使用的日志文件路径；建不出来时返回 None（控制台照常工作）。
    """
    root = get_logger()
    # 显式放开已经创建的子 logger（dtc.cli / .core / .assets）。
    # 理论上子 logger level 为 NOTSET 时会继承父级 DEBUG，但实测在真实
    # 进程里（typer/click 也已 import）dtc.cli 的 effective 仍是
    # WARNING，导致 log.debug() 在 logger 自身那一关就被拦下、根本到不了
    # handler。与其追查是谁动了级别，不如在这里把已知子 logger 一并钉成
    # DEBUG——输出细节交给 handler 的级别控制，logger 侧一律放行。
    for name in list(logging.Logger.manager.loggerDict):
        if name == root.name or name.startswith(root.name + "."):
            child = logging.getLogger(name)
            if isinstance(child, logging.Logger):
                child.setLevel(logging.DEBUG)

    # 重复配置时先清掉旧 handler，避免测试之间互相叠加导致重复行。
    for old in list(root.handlers):
        root.removeHandler(old)
        # 关不掉（已被别处关过 / 自定义 handler 抛异常）不该拖垮本次配置
        with suppress(Exception):
            old.close()

    if quiet:
        console_level = logging.ERROR      # -q 等价于 --log-level ERROR
    else:
        console_level = _CONSOLE_LEVELS.get(min(verbose, 2), logging.WARNING)

    # stream=None 表示「当前 stderr」，在 handler 构造时解析而非现在：
    # pytest 的 capsys 会临时替换 sys.stderr，过早取值会指向已失效的对象。
    # 两条分支都必须经过 _make_console_handler，否则 _StderrHandler 拿不到
    # formatter，控制台会退化成裸消息（曾有的 bug）。
    console = _make_console_handler(stream)
    console.setLevel(console_level)
    root.addHandler(console)

    path = log_path()
    file_handler = _make_file_handler(path)
    if file_handler is None:
        root.debug("日志文件不可用，仅输出到控制台: %s", path)
        return None

    root.addHandler(file_handler)
    root.debug("日志开始记录: %s (控制台级别=%s)", path, logging.getLevelName(console_level))
    return path


def reset_cli_logging() -> None:
    """撤掉 CLI 装的所有 handler，并把级别恢复成"只挂 NullHandler"。

    供测试在用例之间复位；生产代码不需要调用。
    """
    root = logging.getLogger("dtc")
    for old in list(root.handlers):
        root.removeHandler(old)
        with suppress(Exception):
            old.close()
    # 子 logger 一律只保留 NullHandler、级别交回继承。名字可能带前缀也可能
    # 不带（历史遗留的裸名），两种都清，否则残留的 DEBUG 会串到下一个用例。
    for child_name in list(logging.Logger.manager.loggerDict):
        if child_name == "dtc" or not child_name.startswith("dtc."):
            continue
        child = logging.getLogger(child_name)
        if isinstance(child, logging.Logger):
            child.handlers = [h for h in child.handlers
                              if isinstance(h, logging.NullHandler)]
            child.setLevel(logging.NOTSET)
            child.propagate = True
    # 子 logger 不挂 handler、级别交回继承，全靠 propagate 汇到顶层；
    # 库侧兜底由模块末尾的第一步负责（见文件尾）。
    root.handlers = [h for h in root.handlers if isinstance(h, logging.NullHandler)]
    if not root.handlers:
        root.addHandler(logging.NullHandler())
    root.setLevel(logging.NOTSET)


def _ensure_null_handler() -> None:
    """库侧兜底：只在顶层挂一个 NullHandler。

    挂在 ``dtc`` 顶层而不是每个子 logger 上——子 logger 靠 propagate
    汇上来，顶层有 handler 就不会触发 "No handlers could be found" 噪音。
    子 logger 自己保持零 handler，测试才能准确断言"库侧没装输出"。
    """
    root = logging.getLogger("dtc")
    if not root.handlers:
        root.addHandler(logging.NullHandler())


_ensure_null_handler()
