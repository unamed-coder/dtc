"""进度条：目录批量转换时给用户一个"跑到哪了"的直观反馈。

为什么不用 rich.progress.track：它是个一次性遍历包装，拿不到"当前处理
哪个文件"这种细粒度更新，也不好和日志交错。这里自己持有 Progress 实例，
逐文件 update(description=...) + advance(...)。

关键取舍——**进度条只走 stderr，且非 TTY 时自动降级为逐行日志**：
- 走 stderr 是为了不污染数据通道，与"日志一律 stderr"的既有约定一致；
- 非 TTY（重定向到文件、CI、被父进程管道读取）时刷屏式刷新会产生海量
  无意义控制字符，这时改成每个文件打一行 INFO，反而更好用。
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Literal, Protocol, cast

from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)

from .logging import get_logger

log = get_logger("progress")


class ProgressLike(Protocol):
    """batch 模块依赖的最小进度接口，便于测试传入假对象。"""

    def add_task(self, description: str, total: int | None = None) -> TaskID: ...

    def update(self, task: TaskID, **kwargs) -> None: ...

    def advance(self, task: TaskID, step: int = 1) -> None: ...

    def close(self) -> None: ...


class NullProgress:
    """空实现：调用方不想要进度输出时用（测试、库调用）。"""

    def add_task(self, description: str, total: int | None = None) -> TaskID:  # noqa: D102
        return TaskID(0)

    def update(self, task: TaskID, **kwargs) -> None:  # noqa: D102
        return None

    def advance(self, task: TaskID, step: int = 1) -> None:  # noqa: D102
        return None

    def close(self) -> None:  # noqa: D102
        return None


class ProgressHandler(logging.StreamHandler):
    """进度行的专用 handler：只要没被 --quiet 关掉，就一定显示。

    为什么不能用 log.info：控制台默认级别是 WARNING（见 logging 层），
    普通 INFO 在非 TTY 下降级会被静默丢弃，用户看到"什么都没发生"。
    进度是给用户看的反馈、不是诊断信息，不该受级别门控——所以它自己
    挂一个 INFO 级 handler，只处理 dtc.progress 这一个 logger，
    不影响其他模块的级别设置。
    """

    def __init__(self, stream) -> None:
        super().__init__(stream)
        self.setLevel(logging.INFO)
        self.setFormatter(logging.Formatter("%(message)s"))


class LogProgress:
    """非 TTY 降级实现：不画条，只在推进时打一行。"""

    def __init__(self, total: int = 0) -> None:
        self._total = total
        self._done = 0
        self._handler: ProgressHandler | None = None
        self._install()

    def _install(self) -> None:
        """挂上专用 handler，并把 logger 设为 INFO 且不再向上传播。

        propagate=False 是关键：否则这行会被根 logger 的控制台 handler
        再打一遍，用户看到重复输出。
        """
        logger = logging.getLogger("dtc.progress")
        handler = ProgressHandler(sys.stderr)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        self._handler = handler

    def close(self) -> None:
        """卸掉 handler。不卸的话后续命令的进度会往已关闭的流里写。"""
        if self._handler is not None:
            logging.getLogger("dtc.progress").removeHandler(self._handler)
            self._handler = None

    def add_task(self, description: str, total: int | None = None) -> TaskID:
        if total is not None:
            self._total = total
        # 必须走 info：本类存在的意义就是"非 TTY 下也让用户看见反馈"，
        # 而 _install 把专用 handler 钉在 INFO 级。写成 debug 会被那个
        # handler 自己滤掉——装了 handler 却一行都不打。
        log.info("开始批量转换：共 %d 个文件", self._total)
        return TaskID(0)

    def update(self, task: TaskID, **kwargs) -> None:  # noqa: D102
        return None

    def advance(self, task: TaskID, step: int = 1) -> None:  # noqa: D102
        self._done += step
        log.info("进度 %d/%d", self._done, self._total)


class RichProgress:
    """rich 进度条的薄适配器：只为补上一个 close()。

    rich.progress.Progress 没有 close()，跑完需要调用方自己 stop()，否则
    spinners 线程会一直挂着、解释器退出时可能往已关闭的 stderr 写。
    用适配器把 stop() 收进 close()，调用方就只需认一个接口。
    """

    def __init__(self) -> None:
        # Console(stderr=True)：rich 默认流向 stdout，不指定会让进度条混进
        # HTML 产物。这是"日志/进度一律 stderr"的落点。
        #
        # force_terminal + color_system 是必需的，不能省：
        #   外层 make_progress 已用 isatty() 判定过"这是终端"，但 rich 会
        #   自己再探一次（看 TERM/COLORTERM/isatty）。在 TERM=dumb（AI 沙盒、
        #   IDE 内置终端、部分 CI/容器）或 TERM 未设的环境里，rich 判定为
        #   "非终端" → color_system=None → BarColumn/SpinnerColumn 全部渲染
        #   成空串，只剩裸文字计数，看起来就是"进度条没了"。
        #   既然外层已经确认过是 TTY，就把结论直接告诉 rich，不让它再猜。
        # color_system 不写死 "standard"：显式指定会覆盖 rich 对 NO_COLOR
        # 环境变量的尊重（用户明确要求无颜色时必须听话）。只在 rich 自己
        # 判不出来（TERM=dumb / 未设）时才补成 standard。
        # Console.__init__ 的 color_system 只接受这组字面量；探测结果是
        # ColorSystem（str 枚举），运行时取值就在这个集合里，用 cast 把
        # 「沿用自己的结论」这层意图写清楚，而不是把标注放宽成 str。
        _ColorSystemArg = Literal["auto", "standard", "256", "truecolor", "windows"]
        if os.environ.get("NO_COLOR"):
            # 用户明确要求无颜色，最高优先级，直接关闭（沿用 rich 的规范）
            color: _ColorSystemArg | None = None
        else:
            probe = Console(stderr=True, force_terminal=True)
            # rich 判不出颜色（TERM=dumb / 未设）时补 standard，否则沿用其结论
            color = cast(
                "_ColorSystemArg | None",
                "standard" if probe.color_system is None else probe.color_system,
            )
        console = Console(stderr=True, force_terminal=True, color_system=color)
        # color_system 仍可能是 None（环境变量 NO_COLOR 被显式设置时 rich
        # 会强制关闭颜色，这是用户意愿，应当尊重）。此时条形图只会画成空白，
        # 不如直接用 LogProgress 的逐行计数，信息量更高。
        self._colored = console.color_system is not None
        self._inner = Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=console,
            transient=False,
        )

    @property
    def colored(self) -> bool:
        """Console 是否具备颜色/条形图能力。False 时条形图渲染为空白。"""
        return self._colored

    def add_task(self, description: str, total: int | None = None) -> TaskID:  # noqa: D102
        # start() 不能漏：rich 的 Progress 在未 start 时，advance() 只改内部
        # 计数、不触发任何渲染，表现就是"进度条完全不出现"且没有任何报错。
        # 放在 add_task 里而不是 __init__，是为了让"建了但没任务"的对象
        # （例如空目录提前返回）不会留下一个空转的刷新线程。
        if not self._inner.live.is_started:
            self._inner.start()
        return self._inner.add_task(description, total=total)

    def update(self, task: TaskID, **kwargs) -> None:  # noqa: D102
        self._inner.update(task, **kwargs)

    def advance(self, task: TaskID, step: int = 1) -> None:  # noqa: D102
        self._inner.advance(task, step)

    def close(self) -> None:  # noqa: D102
        # 幂等：make_progress 的调用方可能在异常路径上重复 close。
        if self._inner.live.is_started:
            self._inner.stop()


def make_progress(enabled: bool) -> ProgressLike:
    """按环境选择进度实现。

    enabled=False（--no-progress 或 --quiet）时完全静默；
    stderr 不是终端时用 LogProgress；否则用 rich 进度条。
    """
    if not enabled:
        return NullProgress()
    if not sys.stderr.isatty():
        return LogProgress()
    rich_progress = RichProgress()
    # 用户显式要求无颜色（NO_COLOR）时，条形图渲染为空白，逐行计数更好用。
    if not rich_progress.colored:
        return LogProgress()
    return rich_progress
