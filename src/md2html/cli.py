"""命令行入口：md2html convert。

设计取舍：GFM 与三个自研扩展（Obsidian Callout / Mermaid / KaTeX）
一律常开，不再提供关闭开关；前端资源也总是注入，保证产物双击即渲染。
因此这里只剩「真正影响输出」的选项。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer

from ._version import __version__
from .assets import HIGHLIGHT_THEMES as _HIGHLIGHT_THEMES
from .batch import convert_directory
from .core import (
    DEFAULT_PLUGINS,
    DEFAULT_THEME,
    DEFAULT_TITLE,
    EXTENSIONS,
    RenderOptions,
    convert,
)
from .logging import get_logger, reset_cli_logging, setup_cli_logging
from .progress import make_progress


app = typer.Typer(
    name="md2html",
    help="把 Markdown 转成 HTML 的小工具。",
    no_args_is_help=True,
    add_completion=False,
)

log = get_logger("cli")

#: -v 累计次数上限。超过也按 DEBUG 处理，不再往下有更细的级别。
_MAX_VERBOSE = 2


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"md2html {__version__}")
        raise typer.Exit()


def _verbosity_callback(value: int) -> int:
    """-v 可重复（-vv = DEBUG）。与 -q 同时给出由 _check_quiet_verbose 拦下。"""
    return min(value, _MAX_VERBOSE)


def _check_quiet_verbose(verbose: int, quiet: bool) -> None:
    """-q 与 -v 互斥：同时给是用法错误，不是"后者覆盖前者"。

    静默覆盖会让脚本里的行为随参数顺序变化，难排查；直接报错更明确。
    """
    if quiet and verbose:
        raise typer.BadParameter(
            "-q 与 -v 不能同时使用（静默与详细是相反诉求）",
            param_hint="-q / -v",
        )


def _configure_logging(ctx: typer.Context, verbose: int, quiet: bool) -> None:
    """子命令共用：校验 -v/-q 互斥并接上日志，把日志路径存进 ctx.obj。"""
    _check_quiet_verbose(verbose, quiet)
    path = setup_cli_logging(verbose=verbose, quiet=quiet)
    ctx.ensure_object(dict)
    ctx.obj["log_path"] = path
    ctx.obj["quiet"] = quiet
    log.debug("md2html %s 启动，verbose=%d quiet=%s", __version__, verbose, quiet)


VerboseOpt = Annotated[
    int,
    typer.Option(
        "-v",
        "--verbose",
        count=True,
        help="详细输出，可重复（-v = INFO，-vv = DEBUG）。与 -q 互斥。",
        callback=_verbosity_callback,
        is_eager=True,
        flag_value=True,
    ),
]
QuietOpt = Annotated[
    bool,
    typer.Option(
        "-q",
        "--quiet",
        help="静默：等价于 --log-level ERROR，只留错误。与 -v 互斥。",
        is_eager=True,
        flag_value=True,
    ),
]


class _RootGroup(typer.core.TyperGroup):
    """让 -v / -q 写在子命令之后同样生效。

    click 的 MultiCommand 一旦识别出子命令，就把剩余选项全交给子命令解析，
    于是 `md2html convert -v` 会报 Usage 错误。这里在父类解析之前，先把
    属于根级的 -v / -q / --verbose / --quiet 从子命令的参数段里摘出来，
    交给根级 Option（唯一真相来源，定义在 main 上）处理。
    """

    _ROOT_FLAGS = frozenset({"-v", "--verbose", "-q", "--quiet"})

    @classmethod
    def _is_root_flag(cls, tok: str) -> bool:
        """判断一个 token 是否属于根级 -v/-q。

        需要额外认两种写法：`-vv`（重复短选项，等价 -v -v）与
        `--verbose=2`；前者 click 只在根级 Option 上展开，所以必须原样上提。
        """
        if tok.startswith("-") and not tok.startswith("--"):
            # 合并短选项：-vv / -vq 等，去掉前导 - 后逐字符判断
            body = tok.lstrip("-")
            return bool(body) and set(body) <= {"v", "q"}
        return tok.split("=")[0] in cls._ROOT_FLAGS

    def parse_args(self, ctx, args):
        hoisted: list[str] = []
        seen_cmd = False
        out: list[str] = []
        for tok in args:
            if not seen_cmd:
                if tok in self.commands:
                    seen_cmd = True
                out.append(tok)
                continue
            # 已进入子命令参数段：根级 flag 上提，其余留给子命令
            if self._is_root_flag(tok):
                hoisted.append(tok)
                continue
            out.append(tok)
        # 根级选项放回子命令名之前，由父类的根解析器消费
        args = hoisted + out
        return super().parse_args(ctx, args)


@app.callback(invoke_without_command=True, cls=_RootGroup)
def main(
    ctx: typer.Context,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
    version: Annotated[
        bool,
        typer.Option("--version", "-V", help="显示版本号后退出。", callback=_version_callback, is_eager=True),
    ] = False,
) -> None:
    """md2html —— Markdown 转 HTML。

    日志同时写到 stderr 与日志文件（默认 ~/.cache/md2html/md2html.log，
    可用环境变量 MD2HTML_LOG_DIR 改位置）；文件里恒为 DEBUG，比控制台更细。
    """
    # 日志只在根回调配一次。-v/-q 设了 is_eager，先于子命令回调解析，
    # 所以写在子命令之后（md2html convert -v）同样生效；子命令不重复配置、不重复接参。
    _configure_logging(ctx, verbose, quiet)


InputArg = Annotated[
    str,
    typer.Argument(
        help="输入路径：文件转单个 .md，目录转其中顶层的全部 .md；传 - 表示从标准输入读取。",
        exists=True,
    ),
]
OutputOpt = Annotated[
    Path | None,
    typer.Option(
        "--output",
        "-o",
        help="输出路径：输入是文件时为输出文件（省略则写到标准输出），"
        "输入是目录时为输出目录（省略则写回输入目录）。",
    ),
]
FullOpt = Annotated[
    bool,
    typer.Option("--full/--fragment", help="输出完整 HTML5 页面，还是只输出片段（默认片段）。"),
]
EscapeOpt = Annotated[
    bool,
    typer.Option("--escape-html/--keep-html", help="转义输入中的原始 HTML（默认原样保留）。"),
]
HardWrapOpt = Annotated[
    bool,
    typer.Option("--hard-wrap", help="把单个换行渲染成 <br>。"),
]
TitleOpt = Annotated[
    str,
    typer.Option("--title", help="--full 模式下使用的 <title>。"),
]
SheetsOpt = Annotated[
    list[Path] | None,
    typer.Option(
        "--style-sheets",
        help="外部样式表文件路径，可重复传入；文件内容内联进 <head>，"
        "按给定顺序排在内置样式之后。只在 --full 下生效。",
        exists=True,
        dir_okay=False,
        readable=True,
        path_type=Path,
    ),
]
StyleOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--style",
        help="附加样式表路径或 URL，可重复传入；按给定顺序在内置样式之后注入。"
        "只在 --full 下生效。本地路径会被内联进产物，URL 输出 <link>；"
        "不认主题名，排版样式请直接给 .css 路径或地址。",
    ),
]


HighlightOpt = Annotated[
    str | None,
    typer.Option(
        "--highlight",
        help="代码高亮主题名，或 none 关闭高亮（代码块只保留排版，不着色）。"
        "着色在浏览器端由 highlight.js 完成，因此产物需要网络加载 CDN 资源；"
        f"可选：{', '.join(_HIGHLIGHT_THEMES)}。",
    ),
]


NoProgressOpt = Annotated[
    bool,
    typer.Option(
        "--no-progress",
        help="不显示进度条，只输出结果汇总（适合 CI 日志）。--quiet 下自动生效。",
    ),
]


def _resolve_title(value: str | None) -> str:
    """把 --title 的命令行值收敛成最终 <title>。

    目录模式与单文件模式必须共用同一个默认值。typer 把默认值交给 click
    之后，未显式传 --title 时透传进来的不总是签名里写的那个串（click 会
    拿参数名的展示值兜底，实测出现 "Document"），于是同一份 Markdown 在
    两种模式下会渲染出不同的 <title>。两条分支都在构造 RenderOptions 时
    过一遍这里，而不是在调用传参处兜——后者会被 _convert_dir 内部的
    RenderOptions 用形参重新覆盖。
    """
    if value is None or not value.strip():
        return DEFAULT_TITLE
    return value


def _resolve_highlight(value: str | None) -> str | None:
    """把 --highlight 的命令行值翻译成 RenderOptions.highlight。

    ``none`` / ``off`` / ``false``（大小写不敏感）都表示关闭高亮——
    用户不该为了关掉一个功能去翻源码找 None 怎么传。其余值原样透传：
    未登记的主题名也放行，hljs 按文件名取样式表，拼错最多 404 变成
    无配色纯文本，不值得为它报错中断整次转换。
    """
    if value is None:
        return DEFAULT_THEME
    if value.strip().lower() in {"none", "off", "false", "no"}:
        return None
    return value


_DIR_INPUT_DOC = """
    输入可以是一个 .md 文件、一个目录，或 - （从标准输入读）。

    传目录时进入目录模式：非递归处理其中的 .md / .markdown，转成同名 .html
    放进输出目录，并带进度条；此时 -o 指的是输出目录，省略则写回输入目录。
"""

@app.command("convert")
def convert_cmd(
    ctx: typer.Context,
    input: InputArg,
    output: OutputOpt = None,
    full: FullOpt = False,
    escape_html: EscapeOpt = False,
    hard_wrap: HardWrapOpt = False,
    title: TitleOpt = DEFAULT_TITLE,
    style: StyleOpt = None,
    style_sheets: SheetsOpt = None,
    highlight: HighlightOpt = "github-dark",
    no_progress: NoProgressOpt = False,
) -> None:
    """把 Markdown 转成 HTML；输入是目录时批量转换其中的 .md 文件。
""" + _DIR_INPUT_DOC + """
    始终启用：GFM（表格/任务列表/脚注/删除线）、Obsidian Callout、
    Mermaid 代码块、KaTeX 公式，并注入对应的前端资源。
    """
    if input != "-" and Path(input).is_dir():
        _convert_dir(
            ctx,
            Path(input),
            output_dir=output,
            full=full,
            escape_html=escape_html,
            hard_wrap=hard_wrap,
            title=title,
            style=style,
            style_sheets=style_sheets,
            highlight=highlight,
            no_progress=no_progress,
        )
        return

    log.debug("convert 开始: input=%s output=%s full=%s", input, output, full)
    text = _read_input(input)
    log.debug("输入读取完成: %d 字符", len(text))

    options = RenderOptions(
        escape=escape_html,
        hard_wrap=hard_wrap,
        full_document=full,
        title=_resolve_title(title),
        styles=style or [],
        sheets=tuple(str(p) for p in (style_sheets or [])),
        highlight=_resolve_highlight(highlight),
    )
    html = convert(text, options)
    log.info(
        "转换完成: %s -> %s（%d 字符 -> %d 字节，%s）",
        input,
        output or "<stdout>",
        len(text),
        len(html.encode("utf-8")),
        "完整文档" if full else "片段",
    )

    if output is None:
        # 产物走 stdout，日志一律 stderr，所以重定向不会把日志混进 HTML。
        typer.echo(html, nl=False)
        _note_log_path(ctx)
        return

    output.write_text(html, encoding="utf-8")
    typer.echo(f"written: {output} ({len(html.encode('utf-8'))} bytes")
    log.debug("已写出: %s", output)
    _note_log_path(ctx)


def _convert_dir(
    ctx: typer.Context,
    input_dir: Path,
    output_dir: Path | None,
    full: bool,
    escape_html: bool,
    hard_wrap: bool,
    title: str,
    style: list[str] | None,
    style_sheets: list[Path] | None,
    highlight: str | None,
    no_progress: bool,
) -> None:
    """目录分支：非递归转顶层 .md 为同名 .html。

    由 convert 在输入路径是目录时分流过来，不单独注册成命令。
    只处理顶层文件：子目录与其他后缀一律跳过并汇总。单个文件失败不影响
    同批其他文件，失败的文件不会在输出目录留下产物。
    """
    # -o 省略时写回输入目录本身。
    target_dir = output_dir if output_dir is not None else input_dir
    log.debug(
        "目录模式: input_dir=%s output_dir=%s full=%s", input_dir, target_dir, full
    )
    options = RenderOptions(
        escape=escape_html,
        hard_wrap=hard_wrap,
        full_document=full,
        title=_resolve_title(title),
        styles=style or [],
        sheets=tuple(str(p) for p in (style_sheets or [])),
        highlight=_resolve_highlight(highlight),
    )

    # --quiet 时顺带关掉进度条：用户明确要求安静，画条与之矛盾。
    quiet = bool(ctx.obj and ctx.obj.get("quiet"))
    progress = make_progress(enabled=not (no_progress or quiet))

    try:
        outcome = convert_directory(
            input_dir, target_dir, options, progress=progress
        )
    except ValueError as exc:
        log.error("目录参数无效: %s", exc)
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=2) from None

    progress.close()
    _report(outcome, target_dir)
    _note_log_path(ctx)

    # 与单文件模式对齐：有文件转换失败则退出 1（参数错误才是 2）。
    # 早先版本漏了这一步，坏文件只报错却仍以 0 退出，CI 无法感知失败。
    if outcome.failed_count:
        raise typer.Exit(code=1)


def _note_log_path(ctx: typer.Context) -> None:
    """跑完在控制台末尾吱一声，告诉用户日志落在哪。

    只在有东西可说时说：--quiet 时闭嘴（那就是它的语义），
    日志文件没建起来时也闭嘴（说一个不存在的路径没意义）。
    """
    if ctx.obj is None:
        return
    path = ctx.obj.get("log_path")
    if path is None:
        return
    if ctx.obj.get("quiet"):
        return
    typer.echo(f"log: {path}", err=True)


def _report(outcome, output_dir: Path) -> None:
    """把一批结果汇总到控制台。措辞随跳过项变化，不说没发生的跳过。"""
    ok = len(outcome.succeeded)
    bad = outcome.failed_count
    if ok == 0 and bad == 0:
        typer.echo(f"nothing to convert: 目录里没有 .md 文件（输出目录 {output_dir} 未改动）")
        return

    typer.echo(f"written: {ok} 个文件 -> {output_dir}")
    for src, reason in outcome.failed:
        typer.echo(f"  failed: {src.name} —— {reason}", err=True)

    notes: list[str] = []
    if outcome.skipped_dirs:
        notes.append(f"{outcome.skipped_dirs} 个子目录（非递归）")
    if outcome.skipped_files:
        notes.append(f"{outcome.skipped_files} 个非 .md 文件")
    if notes:
        typer.echo("skipped: " + "、".join(notes))

    if bad:
        typer.echo(f"done: 成功 {ok}，失败 {bad}（失败文件未产出 .html）", err=True)
        log.warning("批次结束：成功 %d，失败 %d", ok, bad)
    else:
        typer.echo(f"done: 全部 {ok} 个文件转换成功")
        log.info("批次结束：全部成功 %d 个", ok)


@app.command("plugins")
def plugins_cmd(
    ctx: typer.Context,
) -> None:
    """列出启用的扩展语法：内置 GFM 插件与本工具自研扩展。"""
    typer.echo("[builtin]")
    for name in DEFAULT_PLUGINS:
        typer.echo(f"  {name}")
    typer.echo("[extension]")
    for name, func in EXTENSIONS.items():
        typer.echo(f"  {name}  ({func.__module__})")
    log.debug("plugins 列出完毕: 内置 %d 项，自研 %d 项", len(DEFAULT_PLUGINS), len(EXTENSIONS))
    _note_log_path(ctx)


def _read_input(source: str) -> str:
    if source == "-":
        log.debug("从 stdin 读取")
        return sys.stdin.read()
    path = Path(source)
    if not path.exists():
        log.error("输入文件不存在: %s", path)
        typer.echo(f"error: 找不到输入文件 {path}", err=True)
        raise typer.Exit(code=2)
    if not path.is_file():
        log.error("输入不是普通文件: %s", path)
        typer.echo(f"error: {path} 不是普通文件", err=True)
        raise typer.Exit(code=2)
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        # 与"文件不存在"同一处理规格：日志层记一行，控制台一句干净报错，
        # 退出码 2。不抛 traceback——非 UTF-8 是数据问题，不是程序缺陷。
        log.error("输入不是合法 UTF-8: %s（%s）", path, exc)
        typer.echo(f"error: {path} 不是合法 UTF-8 文本（{exc.reason}）", err=True)
        raise typer.Exit(code=2) from None
