"""控制台装饰层：CLI 的用户可见输出统一经 rich 上色。

设计取舍：

* **stdout / stderr 分流保持原样。** 数据通道（转换产物）永远只在 stdout，
  而进度、日志、错误一律 stderr。这里只是把 ``typer.echo`` 换成 rich 的
  ``Console``，不改变哪个流承载什么。
* **惰性取流。** Console 构造时不传 ``file``，rich 会在每次 print 时读当前的
  ``sys.stdout`` / ``sys.stderr``。这样 CliRunner、pytest capsys 临时替换
  流之后仍能捕获输出，和 logging 层的 ``_StderrHandler`` 是同一个思路。
* **一律走 ``Text`` 对象，不开 markup。** ``plugins`` 子命令要打印
  ``[builtin]`` / ``[extension]`` 这类方括号词，若交给 rich 的 markup 解析
  会被当成未知标签吞掉，控制台上只剩一个空行。用 Text 并显式
  ``markup=False``，方括号就是字面量。
* **``soft_wrap=True`` 关掉折行。** rich 默认按终端宽度折行，而 CLI 汇总行
  里带较长中文路径，折行会把一行断言切成两行，也让 ``grep`` 不友好。
* **非 TTY 自动退化。** rich 检测到不是终端时不发 ANSI，因此重定向、
  CI 日志与测试捕获到的都是干净纯文本；``NO_COLOR`` 同样被尊重。
"""

from __future__ import annotations

from rich.console import Console
from rich.text import Text

#: 品牌名与全称。CLI 帮助、版本行、报告标题从这里取，避免逐处硬编码。
BRAND = "dtc"
TAGLINE = "diary toolchain"

#: 配色：品牌青、成功绿、警告黄、错误红、次要信息灰、分组标题品红。
BRAND_STYLE = "bold cyan"
OK_STYLE = "green"
WARN_STYLE = "yellow"
ERROR_STYLE = "bold red"
NOTE_STYLE = "dim"
HEADING_STYLE = "bold magenta"

_OUT = Console(highlight=False, soft_wrap=True)
_ERR = Console(stderr=True, highlight=False, soft_wrap=True)


def emit(text: str | Text = "", *, style: str | None = None,
         stderr: bool = False) -> None:
    """打印一行。``text`` 已是 Text 时原样使用，否则按 ``style`` 着色。"""
    console = _ERR if stderr else _OUT
    # Text(style=) 收 str | Style，不收 None；不指定样式时直接用默认空样式
    body = text if isinstance(text, Text) else (Text(text, style=style) if style else Text(text))
    console.print(body, markup=False)


def success(text: str, *, stderr: bool = False) -> None:
    emit(text, style=OK_STYLE, stderr=stderr)


def failure(text: str, *, stderr: bool = False) -> None:
    emit(text, style=ERROR_STYLE, stderr=stderr)


def warning(text: str, *, stderr: bool = False) -> None:
    emit(text, style=WARN_STYLE, stderr=stderr)


def note(text: str, *, stderr: bool = False) -> None:
    """次要信息（日志路径、排除项提示等）。"""
    emit(text, style=NOTE_STYLE, stderr=stderr)


def heading(text: str, *, stderr: bool = False) -> None:
    """分组标题，如 ``[builtin]`` / ``[extension]``。"""
    emit(text, style=HEADING_STYLE, stderr=stderr)


def label(label_text: str, rest: str = "", *, style: str | None = None,
          stderr: bool = False) -> None:
    """前缀标签着色、其余保持普通色：``written: 12 个文件 -> dist``。"""
    parts: list = [(label_text, style or BRAND_STYLE)]
    if rest:
        parts.append((rest, "default"))
    emit(Text.assemble(*parts), stderr=stderr)


def brand(*, version: str | None = None, stderr: bool = False) -> None:
    """品牌行：``dtc 1.0.0 · diary toolchain``。版本缺省时不带版本号。"""
    parts: list = [(BRAND, BRAND_STYLE)]
    if version:
        parts.extend([(" ", "default"), (version, "bold white")])
    parts.extend([(" · ", NOTE_STYLE), (TAGLINE, "italic dim")])
    emit(Text.assemble(*parts), stderr=stderr)
