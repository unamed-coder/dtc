"""命令行入口：dtc (diary toolchain) build / diagnose / plugins。

设计取舍：GFM 与三个自研扩展（Obsidian Callout / Mermaid / KaTeX）
一律常开，不提供关闭开关；前端资源也总是注入，保证产物双击即渲染。
**渲染相关的选项全部住在 dtc.toml**（见 config.py），命令行只剩
输入路径与输出控制——配置描述「这个仓库怎么发布」，命令行描述
「这次在哪儿跑」，两者不该混在一起。

build 有两条路径：省略 input 时批量发布当前目录；显式给出一个或多个
Markdown 文档时，做一次临时转换，产物落在配置 output 下的 single/。
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from typing import Annotated

import typer

from . import site, ui
from ._version import __version__
from .batch import (
    HTML_SUFFIX,
    convert_directory,
    convert_files,
    is_markdown,
    plan_targets,
)
from .config import ConfigError, find_config, load_config
from .core import (
    DEFAULT_DOC_TITLE,
    DEFAULT_PLUGINS,
    EXTENSIONS,
    RenderOptions,
)
from .diagnose import (
    check_repository,
    load_diagnose_excludes,
    render_diagnose_report,
    report_filename,
)
from .links import WikiResolver
from .logging import get_logger, setup_cli_logging
from .progress import make_progress
from .template import build_environment, make_renderer, page_context

app = typer.Typer(
    name=ui.BRAND,
    help="[bold cyan]dtc[/] · [italic]diary toolchain[/] —— "
         "把 Markdown 笔记仓库批量发布成静态 HTML 站点。",
    rich_markup_mode="rich",
    no_args_is_help=True,
    add_completion=False,
)

log = get_logger("cli")

#: -v 累计次数上限。超过也按 DEBUG 处理，不再往下有更细的级别。
_MAX_VERBOSE = 2


def _version_callback(value: bool) -> None:
    if value:
        ui.brand(version=__version__)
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
    log.debug("dtc %s 启动，verbose=%d quiet=%s", __version__, verbose, quiet)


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
        help="静默：只留错误。与 -v 互斥。",
        is_eager=True,
        flag_value=True,
    ),
]


class _RootGroup(typer.core.TyperGroup):
    """让 -v / -q 写在子命令之后同样生效。

    click 的 MultiCommand 一旦识别出子命令，就把剩余选项全交给子命令解析，
    于是 `dtc build -v` 会报 Usage 错误。这里在父类解析之前，先把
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
    """dtc · diary toolchain —— 把 Markdown 笔记仓库发布成静态 HTML 站点。

    配置全部来自仓库根下的 dtc.toml（找不到则用默认值，输出 dist/）。
    日志同时写到 stderr 与日志文件（默认 ~/.cache/dtc/dtc.log，
    可用环境变量 DTC_LOG_DIR 改位置）；文件里恒为 DEBUG，比控制台更细。
    """
    # 日志只在根回调配一次。-v/-q 设了 is_eager，先于子命令回调解析，
    # 所以写在子命令之后（dtc build -v）同样生效；子命令不重复配置、不重复接参。
    _configure_logging(ctx, verbose, quiet)


#: diagnose 的输入目录。默认当前目录——本工具的常态就是「在笔记仓库里敲一下」。
InputArg = Annotated[
    Path,
    typer.Argument(
        help="源目录：转其中的 Markdown 文件。省略则用当前目录。",
        exists=True,
        file_okay=False,
        dir_okay=True,
        readable=True,
    ),
]

#: build 的 input：一个或多个 Markdown 文档，省略则批量构建当前目录。
#: dir_okay=False 是硬边界——input 不再充当转换源目录，给目录会被 typer
#: 直接判成用法错误（退出码 2），不会悄悄退化成批量模式。
BuildFilesArg = Annotated[
    list[Path] | None,
    typer.Argument(
        help="临时转换的 Markdown 文档（可指定多个）；省略则批量构建当前目录。",
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
    ),
]

#: 临时转换产物固定放在配置 output 下的这个子目录里。
SINGLE_SUBDIR = "single"

NoProgressOpt = Annotated[
    bool,
    typer.Option(
        "--no-progress",
        help="不显示进度条，只输出结果汇总（适合 CI 日志）。--quiet 下自动生效。",
    ),
]

DiagnoseOutputOpt = Annotated[
    Path | None,
    typer.Option(
        "-o",
        "--output",
        help="把体检报告写进该目录，文件名 diagnose_YYYY-MM-DD.md。"
        "没有任何问题时即使指定也不输出文件。",
        file_okay=False,
        dir_okay=True,
    ),
]


def _check_paths(config, source_dir: Path) -> None:
    """校验配置里指向本地文件的路径，把问题在开写之前一次说清。

    查 styles 与 templates；output 的嵌套问题由 batch 层判断（它才知道
    recursive 语义），这里不重复。模板目录允许不存在（裸仓库不必先建空
    文件夹），但存在却不是目录、或不可读，必须在这里拦下而不是留到渲染。
    """
    problems: list[str] = []
    for item in config.styles:
        if item.startswith(("http://", "https://")):
            continue
        path = Path(item)
        if not path.exists():
            problems.append(f"styles 里的 {path} 不存在")
        elif not path.is_file():
            problems.append(f"styles 里的 {path} 不是文件")
    for path in config.templates:
        if not path.exists():
            continue
        if not path.is_dir():
            problems.append(f"templates 里的 {path} 不是目录")
        elif not os.access(path, os.R_OK):
            problems.append(f"templates 里的 {path} 不可读")
    if problems:
        raise ConfigError("；".join(problems))


def _config_search_ceiling() -> Path | None:
    """配置查找的上限目录，仅由测试环境变量 DTC_TEST_CEILING 指定。

    正常使用时恒为 None（一路找到文件系统根）。存在的原因是测试必须能
    把查找范围关进 tmp_path，否则在开发者机器上会读到更上层的真实配置。
    """
    raw = os.environ.get("DTC_TEST_CEILING")
    return Path(raw) if raw else None


def _derive_title(source_dir: Path) -> str:
    """页面 <title> 取源目录名，而不是固定的 "Converted Document"。

    所有页面共用一个名字对笔记站毫无意义；用目录名（通常就是仓库名）
    能让浏览器标签页与书签分辨出这是哪个站。
    目录名取不到时用 DEFAULT_DOC_TITLE 兜底——只有文件系统根这类边缘情形
    会走到，正常仓库目录恒有名字。
    """
    name = source_dir.resolve().name
    return name or DEFAULT_DOC_TITLE


@app.command("build")
def build_cmd(
    ctx: typer.Context,
    input: BuildFilesArg = None,
    no_progress: NoProgressOpt = False,
) -> None:
    """批量发布当前目录，或临时转换指定的 Markdown 文档。

    省略 input = 批量模式：转当前目录下的 Markdown，写进配置 output。
    给出一个或多个 .md = 临时模式：只转这几篇，产物写到 output/single/，
    每篇的 <title> 取自己的文件名。

    渲染选项（output / highlight / styles / escape_html / hard_wrap /
    recursive / ignore）一律从 dtc.toml 读取；配置文件从当前工作目录
    起逐级向上查找，与输入文件所在位置无关。

    忽略规则写在 dtc.toml 的 ignore 里，只认两种写法：目录名
    （"private/"，末尾斜杠 = 仅目录）和文件名（"draft.md"，文件与同名
    目录都算）。两者都匹配任意层级，加前导 / 则只匹配根下那一段；
    加 ! 取反把前面规则排除的救回来。**没有通配符**——"*" "?" "**"
    一律按字面量处理，含 "/" 的规则直接报错。被忽略的目录整棵不遍历。
    始终启用：GFM（表格/任务列表/脚注/删除线）、Obsidian Callout、
    Mermaid 代码块、KaTeX 公式，并注入对应的前端资源。

    $ dtc build                      # 批量构建当前目录
    $ dtc build a.md b.md           # 临时转换两篇，落到 single/
    """
    if input:
        _build_single(ctx, input, no_progress)
    else:
        _build_batch(ctx, Path.cwd(), no_progress)


def _load_build_config(cwd: Path):
    """从 cwd 向上找 dtc.toml 并在开写前校验，失败直接按用法错误退出 2。"""
    try:
        config_path = find_config(cwd, stop_at=_config_search_ceiling())
        config = load_config(config_path)
    except ConfigError as exc:
        log.error("配置不可用: %s", exc)
        ui.failure(f"error: 配置有误 —— {exc}", stderr=True)
        raise typer.Exit(code=2) from None

    # 配置里的路径/开关在使用前就要成立。放到转换中途才失败，会让用户拿到
    # 一批已产出、一批缺失的半成品目录，还得先清理再重跑。
    # 默认配置下的 output 要以实际源目录为基准（见 Config.with_source）
    config = config.with_source(cwd)
    try:
        _check_paths(config, cwd)
    except ConfigError as exc:
        log.error("配置路径不可用: %s", exc)
        ui.failure(f"error: 配置有误 —— {exc}", stderr=True)
        raise typer.Exit(code=2) from None
    return config, config_path


def _base_options(config) -> RenderOptions:
    """两种模式共用的渲染开关；title 各模式自己决定。"""
    return RenderOptions(
        escape=config.escape_html,
        hard_wrap=config.hard_wrap,
        styles=config.styles,
        highlight=config.highlight,
    )


def _build_progress(ctx: typer.Context, no_progress: bool):
    # --quiet 时顺带关掉进度条：用户明确要求安静，画条与之矛盾。
    quiet = bool(ctx.obj and ctx.obj.get("quiet"))
    return make_progress(enabled=not (no_progress or quiet))


def _finish(ctx: typer.Context, outcome, output_dir: Path, config_path: Path | None) -> None:
    """汇总、日志提示、按失败数决定退出码（1 = 有文件失败，2 = 用法/配置）。"""
    _report(outcome, output_dir, config_path)
    _note_log_path(ctx)
    if outcome.failed_count:
        raise typer.Exit(code=1)


def _build_batch(ctx: typer.Context, source_dir: Path, no_progress: bool) -> None:
    """批量模式：把 source_dir 发布成一个可直接当服务器根目录的 output/。

    资源（CSS/JS/字体）先落到 output/_dtc/，页面只引用它们；转完再补一份
    裸样式的 index.html 目录树。全程只写文件，不启动任何服务器。
    """
    config, config_path = _load_build_config(source_dir)
    log.info(
        "build: 源目录 %s → 输出 %s（配置 %s，recursive=%s）",
        source_dir, config.output, config_path or "默认", config.recursive,
    )
    log.debug(
        "build 开始: source=%s config=%s output=%s recursive=%s",
        source_dir, config_path, config.output, config.recursive,
    )

    # 先在「资源目录还不存在」时算一次计划：它既是 wiki 链接的解析依据，
    # 也让后面的转换不必再遍历一次目录。
    plan = plan_targets(
        source_dir, config.output, recursive=config.recursive, ignore=config.ignore,
        exclude_dirs=config.templates,
    )
    if not plan.pairs:
        # 空输入保持既有承诺：不凭空建输出目录、不改磁盘
        log.warning("目录里没有可转换的 Markdown 文件: %s", source_dir)
        progress = _build_progress(ctx, no_progress)
        outcome = convert_directory(
            source_dir, config.output, replace(_base_options(config), title=_derive_title(source_dir)),
            recursive=config.recursive, ignore=config.ignore, progress=progress, plan=plan,
        )
        progress.close()
        _finish(ctx, outcome, config.output, config_path)
        return

    try:
        site_styles = site.install_assets(config.output, config.highlight, config.styles)
    except (OSError, ValueError) as exc:
        log.error("站点资源准备失败: %s", exc)
        ui.failure(f"error: 站点资源准备失败 —— {exc}", stderr=True)
        raise typer.Exit(code=2) from None

    plan_map = {src: dst for src, dst in plan.pairs}
    base = replace(
        _base_options(config),
        title=_derive_title(source_dir),
        styles=(),                  # 站点模式不再内联用户样式
        site_styles=site_styles,
    )
    env = build_environment(config.templates)
    page_list = [(s.stem, d) for s, d in plan.pairs]

    def make_options(src: Path) -> RenderOptions:
        dst = plan_map[src]
        asset_base = site.asset_base_for(config.output, dst)
        return replace(
            base,
            asset_base=asset_base,
            wiki_resolver=WikiResolver(plan.pairs, source_dir, src),
            template_renderer=make_renderer(
                env,
                page_context(
                    title=base.title,
                    src=src,
                    dst=dst,
                    root=source_dir,
                    pages=page_list,
                    output_root=config.output,
                    asset_base=asset_base,
                ),
            ),
        )

    progress = _build_progress(ctx, no_progress)
    try:
        outcome = convert_directory(
            source_dir,
            config.output,
            base,
            recursive=config.recursive,
            ignore=config.ignore,
            progress=progress,
            options_factory=make_options,
            plan=plan,
            exclude_dirs=config.templates,
        )
    except ValueError as exc:
        progress.close()
        log.error("目录参数无效: %s", exc)
        ui.failure(f"error: {exc}", stderr=True)
        raise typer.Exit(code=2) from None
    progress.close()

    if outcome.succeeded:
        index = site.write_index(config.output, outcome.succeeded, title=source_dir.name)
        ui.label("index:", f" {index}", style=ui.OK_STYLE)
        log.info("目录树索引已写出: %s", index)
    _finish(ctx, outcome, config.output, config_path)


def _build_single(ctx: typer.Context, files: list[Path], no_progress: bool) -> None:
    """临时模式：只转换显式给出的几篇 Markdown，产物落到 output/single/。

    配置文件一律从当前工作目录向上找，不从输入文件的父目录找：这次要转
    哪几篇是「这次的意图」，而「这个仓库怎么发布」仍由调用时所处的仓库决定。
    """
    not_md = [f for f in files if not is_markdown(f)]
    if not_md:
        ui.failure(
            "error: 只接受 Markdown 文档（.md / .markdown）："
            + "、".join(str(f) for f in not_md),
            stderr=True,
        )
        raise typer.Exit(code=2)

    cwd = Path.cwd()
    config, config_path = _load_build_config(cwd)
    single_dir = config.output / SINGLE_SUBDIR
    log.info(
        "build: 临时转换 %d 篇 → %s（配置 %s）",
        len(files), single_dir, config_path or "默认",
    )

    base = _base_options(config)
    env = build_environment(config.templates)
    page_list = [(f.stem, single_dir / (f.stem + HTML_SUFFIX)) for f in files]

    def make_options(src: Path) -> RenderOptions:
        # 单篇独立成页，标签页与书签靠自己的文件名区分
        return replace(
            base,
            title=src.stem,
            template_renderer=make_renderer(
                env,
                page_context(
                    title=src.stem,
                    src=src,
                    dst=single_dir / (src.stem + HTML_SUFFIX),
                    root=cwd,
                    pages=page_list,
                ),
            ),
        )

    progress = _build_progress(ctx, no_progress)
    try:
        outcome = convert_files(files, single_dir, make_options, progress=progress)
    except ValueError as exc:
        progress.close()
        log.error("临时转换输入无效: %s", exc)
        ui.failure(f"error: {exc}", stderr=True)
        raise typer.Exit(code=2) from None
    progress.close()
    _finish(ctx, outcome, single_dir, config_path)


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
    ui.note(f"log: {path}", stderr=True)


def _report(outcome, output_dir: Path, config_path: Path | None) -> None:
    """把一批结果汇总到控制台。措辞随跳过项变化，不说没发生的跳过。"""
    ok = len(outcome.succeeded)
    bad = outcome.failed_count
    if ok == 0 and bad == 0:
        ui.warning(f"nothing to convert: 目录里没有 Markdown 文件（输出目录 {output_dir} 未改动）")
        return

    ui.label("written:", f" {ok} 个文件 -> {output_dir}", style=ui.OK_STYLE)
    for src, reason in outcome.failed:
        ui.failure(f"  failed: {src.name} —— {reason}", stderr=True)

    notes: list[str] = []
    if outcome.skipped_dirs:
        notes.append(f"{outcome.skipped_dirs} 个子目录（recursive=false，未开启递归）")
    if outcome.ignored_dirs:
        notes.append(f"{outcome.ignored_dirs} 个被 ignore 规则整棵跳过的子目录")
    if outcome.skipped_files:
        notes.append(f"{outcome.skipped_files} 个非 .md 文件")
    if outcome.ignored:
        notes.append(f"{outcome.ignored} 个被 ignore 规则排除的 .md")
    if notes:
        ui.label("skipped:", " " + "、".join(notes), style=ui.WARN_STYLE)

    if config_path is None:
        ui.note("config: 未找到 dtc.toml，使用默认配置（output 缺省为 dist）")

    if bad:
        ui.failure(f"done: 成功 {ok}，失败 {bad}（失败文件未产出 .html）", stderr=True)
        log.warning("批次结束：成功 %d，失败 %d", ok, bad)
    else:
        ui.label("done:", f" 全部 {ok} 个文件转换成功", style=ui.OK_STYLE)
        log.info("批次结束：全部成功 %d 个", ok)


@app.command("diagnose")
def diagnose_cmd(
    ctx: typer.Context,
    input: InputArg = Path("."),
    output: DiagnoseOutputOpt = None,
) -> None:
    """对日记仓库做健康检查；除 -o 报告外不改动任何文件。

    约定布局：<录>/<时间号>.md 是短篇日记，<录>/<时间号>/<独立标题>.md
    是标准日记。时间号形如 261220Sun（YYMMDDDOW，DOW 首字母大写）。

    检查五项：根目录是否只有两位数字的「录」目录；录下的文件与文件夹
    是否符合时间号命名；标准日记是否误用了时间号命名；任何未预期的
    内容（多余文件、子目录、隐藏条目、符号链接）；以及每篇日记开头的
    YAML Frontmatter（必需字段、类型、可选值、短篇无 title、wip 只许真值、
    ocr/asr 尚未人工检查等）。根下的 dtc.toml 与以 . 开头的版本控制
    设施不算日记内容，不参与检查。

    -o 指定一个**目录**，报告按当天日期命名为 diagnose_YYYY-MM-DD.md；
    结构健康时即使给了 -o 也不写文件。

    dtc.toml 里可写 diagnose_exclude 指定不检查的路径（目录整棵跳过、
    单文件跳过），与 build 的 ignore 互不影响；只读这一个键，配置其它地方
    写错不影响体检。不关心渲染选项。

    发现问题退出码 1（便于 CI 感知），结构健康退出码 0。

    $ dtc diagnose            # 检查当前仓库
    $ dtc diagnose notes      # 指定目录
    """
    root = Path(input)
    excludes, warning = load_diagnose_excludes(
        root, stop_at=_config_search_ceiling()
    )
    if warning:
        # 非致命：配置坏不应挡住体检，但也不能悄悄不应用排除项
        ui.warning(f"diagnose: {warning}", stderr=True)
        log.warning("diagnose 排除项不可用: %s", warning)
    report = check_repository(root, excludes=excludes)
    log.info("diagnose: 源目录 %s（%s）", root, report.summary())

    if report.ok:
        ui.label("diagnose:", f" 结构健康（{report.summary()}），未发现问题", style=ui.OK_STYLE)
        if report.excluded:
            ui.note(f"excluded: {len(report.excluded)} 项按 diagnose_exclude 未检查")
        _note_log_path(ctx)
        return

    ui.failure(
        f"diagnose: 发现 {len(report.issues)} 处问题（{report.summary()}）",
        stderr=True,
    )
    for issue in report.issues:
        ui.warning(f"  {issue.rel.as_posix()} —— {issue.message}", stderr=True)
    if report.excluded:
        ui.note(f"excluded: {len(report.excluded)} 项按 diagnose_exclude 未检查", stderr=True)
    # 只有真有体检问题才落盘；健康时 -o 被忽略（不产生空报告文件）
    if output is not None:
        _write_diagnose_report(report, Path(output))
    log.warning("diagnose 结束：%d 处问题", len(report.issues))
    _note_log_path(ctx)
    raise typer.Exit(code=1)


def _write_diagnose_report(report, out_dir: Path) -> None:
    """把人类可读的 Markdown 报告写进 out_dir；失败按用法错误退出 2。"""
    from datetime import datetime

    now = datetime.now().astimezone()
    path = out_dir / report_filename(now)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(render_diagnose_report(report, now), encoding="utf-8")
    except OSError as exc:
        log.error("体检报告写入失败: %s", exc)
        ui.failure(f"error: 无法写出体检报告 {path} —— {exc}", stderr=True)
        raise typer.Exit(code=2) from None
    ui.label("report:", f" {path}", style=ui.OK_STYLE)
    log.info("体检报告已写出: %s（%d 处问题）", path, len(report.issues))
    # 报告落在检查目录内部时，下次体检会把它当成「未预期的内容」。
    # 不擅自改文件名或位置（那是用户指定的），只提醒一句。
    try:
        path.resolve().relative_to(report.root.resolve())
    except ValueError:
        pass
    else:
        ui.warning(
            "hint: 报告写在检查目录内，下次 diagnose 会把它当未预期内容；"
            "建议 -o 指向目录外，或把该文件加进 diagnose_exclude",
            stderr=True,
        )


@app.command("plugins")
def plugins_cmd(
    ctx: typer.Context,
) -> None:
    """列出启用的扩展语法：内置 GFM 插件与本工具自研扩展。"""
    ui.heading("[builtin]")
    for name in DEFAULT_PLUGINS:
        ui.emit(f"  {name}")
    ui.heading("[extension]")
    for name, func in EXTENSIONS.items():
        ui.label(f"  {name}", f"  ({func.__module__})", style="cyan")
    log.debug("plugins 列出完毕: 内置 %d 项，自研 %d 项", len(DEFAULT_PLUGINS), len(EXTENSIONS))
    _note_log_path(ctx)

