"""批量转换：把一个目录下的 .md、或指定的若干 .md，转成同名 .html。

渲染本身完全复用 core.convert，本模块只负责遍历、命名、写出与失败隔离。

设计取舍：
- 递归与否由配置决定（recursive）。非递归时子目录按跳过计数并记 DEBUG，
  不悄悄钻进去——用户说"目录下的 .md"时，递归与否的结果差异很大，
  宁可少做也不猜。
- 递归时保留目录结构：a/b.md 落到 out/a/b.html，并且天然不会与输出目录
  打架，因为输出目录默认在源目录之外（dist/）。
- 失败隔离。单个文件坏掉不影响同批其他文件，最后统一汇总；产物用
  "先写同目录临时文件、再 os.replace 改名"的方式落地，失败的文件在
  输出目录里不留任何痕迹，避免半截 HTML 被误当成功产物。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from . import core
from .ignore import Pattern, explain
from .logging import get_logger

log = get_logger("batch")

#: 认作 Markdown 源文件的后缀（小写比较）。
MD_SUFFIXES = frozenset({".md", ".markdown"})

#: 输出文件统一使用的后缀。
HTML_SUFFIX = ".html"


@dataclass(slots=True)
class BatchOutcome:
    """一批目录转换的结果。供 CLI 决定退出码与汇总措辞。"""

    succeeded: list[Path] = field(default_factory=list)
    #: (源文件, 失败原因)。源文件是绝对路径，便于对照排查
    failed: list[tuple[Path, str]] = field(default_factory=list)
    #: 非递归模式下遇到的子目录数
    skipped_dirs: int = 0
    #: 非 .md、非常规文件等被跳过的文件数
    skipped_files: int = 0
    #: 被 ignore 规则排除的 Markdown 文件数
    ignored: int = 0
    #: 因 ignore 规则被整棵剪掉的子目录数
    ignored_dirs: int = 0

    @property
    def total(self) -> int:
        return len(self.succeeded) + len(self.failed)

    @property
    def failed_count(self) -> int:
        return len(self.failed)


def is_markdown(path: Path) -> bool:
    """按后缀判断是否是 Markdown 源文件。"""
    return path.suffix.lower() in MD_SUFFIXES


@dataclass(frozen=True, slots=True)
class _Plan:
    """plan_targets 的结果包。用字段而不是裸元组：加计数不必改所有调用方。"""

    pairs: list[tuple[Path, Path]]
    skipped_dirs: int
    ignored_dirs: int
    skipped_files: int
    ignored: int

    def __iter__(self):
        # 兼容旧的四元解包写法 (pairs, skipped_dirs, skipped_files, ignored)。
        # 刻意不含 ignored_dirs：加了就变成五元，会把现有调用方全部打断。
        # 这个兼容层是历史包袱，新代码请直接访问字段。
        return iter((self.pairs, self.skipped_dirs, self.skipped_files, self.ignored))


def plan_targets(
    input_dir: Path,
    output_dir: Path,
    *,
    recursive: bool = False,
    ignore: tuple[Pattern, ...] = (),
    output_is_inside: bool = False,
) -> _Plan:
    """列出本批要转换的 (源文件, 目标文件) 对，以及跳过的目录/文件/忽略计数。

    返回 :class:`_Plan`；``__iter__`` 只为旧调用方保留四元解包
    (pairs, skipped_dirs, skipped_files, ignored)，会丢掉 ignored_dirs。
    新代码一律读字段，别用解包。

    只遍历、不写盘，方便测试单独校验命名与跳过计数。遍历结果按源文件路径
    排序，保证多平台下产物顺序与日志顺序稳定。

    ``recursive=True`` 时递归收集并保留相对目录结构；此时不会有子目录因
    「非递归」被跳过，skipped_dirs 恒为 0，被剪掉的目录计入 ignored_dirs。

    ``output_is_inside`` 为 True 时不做输出目录自排除：调用方（convert_directory）
    只在确认「递归 + 输出在源内」已经报错退出后才会这么传。默认 False 时，
    输出目录位于源目录之内会被当作忽略目录剪掉，避免把刚产出的 HTML 再扫进来。

    忽略目录会**整棵剪掉、不再往下遍历**，而被剪掉目录
    里的 .md 不计入 ignored 计数——它们从未被考察过，报数会让人以为逐个判断过。
    """
    pairs: list[tuple[Path, Path]] = []
    skipped_dirs = 0
    ignored_dirs = 0
    skipped_files = 0
    ignored = 0
    # 输出目录的自排除只在它在源内时才有意义；resolve 后比较能识破符号链接绕行
    out_resolved = output_dir.resolve() if not output_is_inside else None

    def walk(dir_path: Path) -> None:
        """深度优先遍历一个目录，先判目录再进其内容。

        必须自己递归而不能用 rglob：rglob 把一个目录的子项排在目录自身
        之前产出，等遍历到「该目录被忽略」时它的文件早已被收进结果里，
        剪枝等于没做。DFS 让「忽略目录」能真正阻止下探。
        """
        nonlocal skipped_dirs, ignored_dirs, skipped_files, ignored
        try:
            entries = sorted(dir_path.iterdir(), key=lambda e: (not e.is_dir(), e.name))
        except OSError as exc:
            # 中途失去权限/被删除：记一次跳过，不中断整批
            skipped_files += 1
            log.warning("无法列出目录内容，已跳过: %s（%s）", dir_path, exc)
            return
        for entry in entries:
            if entry.is_dir():
                if not recursive:
                    skipped_dirs += 1
                    log.debug("跳过子目录（非递归）: %s", entry)
                    continue
                if out_resolved is not None and entry.resolve() == out_resolved:
                    log.debug("跳过输出目录自身: %s", entry)
                    continue
                rel = entry.relative_to(input_dir)
                verdict, why = explain(ignore, rel, is_dir=True)
                if verdict is True:
                    ignored_dirs += 1
                    log.debug("忽略目录（整棵跳过）: %s（规则 %s）", entry, why)
                    continue
                if verdict is False:
                    log.debug("取反规则保留目录，继续下探: %s（规则 %s）", entry, why)
                walk(entry)
                continue
            if not entry.is_file():
                # 符号链接指向不存在目标、FIFO、socket 等：不是可读取的常规文件
                skipped_files += 1
                log.debug("跳过非常规文件: %s", entry)
                continue
            if not is_markdown(entry):
                skipped_files += 1
                log.debug("跳过非 Markdown 文件: %s", entry)
                continue
            rel = entry.relative_to(input_dir)
            verdict, why = explain(ignore, rel, is_dir=False)
            if verdict is True:
                ignored += 1
                log.debug("忽略文件: %s（规则 %s）", entry, why)
                continue
            if verdict is False:
                log.debug("取反规则保留文件: %s（规则 %s）", entry, why)
            # 换后缀只动最后一段，中间的子目录原样保留
            pairs.append((entry, output_dir / rel.with_name(rel.stem + HTML_SUFFIX)))

    if not input_dir.is_dir():
        raise ValueError(f"输入目录不可访问（不是目录或权限不足）: {input_dir}")
    walk(input_dir)
    pairs.sort(key=lambda pair: pair[0])
    return _Plan(pairs, skipped_dirs, ignored_dirs, skipped_files, ignored)

def _is_inside(child: Path, parent: Path) -> bool:
    """child 是否位于 parent 之内（相等也算在内）。"""
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return True


def check_output_location(input_dir: Path, output_dir: Path, recursive: bool) -> None:
    """递归 + 输出落在源内时直接拒绝，避免产物被反复扫回输入。

    CLI 要在往 output 里写静态资源**之前**调它，否则守卫触发时已经留下
    一个半截的资源目录。convert_directory 内部也会再调一次，保证库调用
    路径同样受保护。
    """
    if recursive and _is_inside(output_dir, input_dir):
        raise ValueError(
            f"recursive=true 时输出目录不能位于源目录之内：{output_dir} 在 {input_dir} 里。"
            "递归会把产物一并扫进来。请把 output 指向源目录之外"
            "（默认 dist 与源同级即满足），或改用 recursive=false 原地发布。"
        )


def _atomic_write_text(target: Path, text: str) -> None:
    """先写同目录 .part 临时文件再改名到位，避免留下半截产物。

    临时文件放目标同目录而不是系统 tempdir：os.replace 要求同一文件系统，
    跨设备会退化成复制+删除，中途失败反而更脏。
    """
    tmp = target.with_name(f".{target.name}.part")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def convert_directory(
    input_dir: Path,
    output_dir: Path,
    options: core.RenderOptions,
    *,
    recursive: bool = False,
    ignore: tuple[Pattern, ...] = (),
    progress=None,
    options_factory: Callable[[Path], core.RenderOptions] | None = None,
    plan: _Plan | None = None,
) -> BatchOutcome:
    """把 input_dir 下的 .md 全部转成同名 .html 写进 output_dir。

    recursive=False 只处理顶层；True 则递归并保留目录结构。
    progress 传入一个有 .advance(task) / .update(task, **kw) 的进度对象时，
    会逐文件推进；为 None 则完全不产生进度输出（供测试与库调用）。

    单个文件失败只记录并继续，不抛出；目录本身不可用（不存在/不是目录/
    无法遍历）、或递归模式下输出目录落在源目录之内才抛 ValueError，
    由 CLI 转成退出码 2。

    ``options_factory`` 给定时按源文件生成各自的 options（站点模式需要按
    页面计算资源相对路径与 wiki 链接解析器）；不给则所有文件共用 ``options``。
    ``plan`` 给定时复用调用方已经算好的遍历结果——站点模式要在开写前先算
    一次计划来搭 wiki 解析器，且此时 output/_dtc/ 尚未创建，计数才不会被
    自己新建的资源目录污染。
    """
    if not input_dir.exists():
        raise ValueError(f"输入目录不存在: {input_dir}")
    if not input_dir.is_dir():
        raise ValueError(f"输入不是目录: {input_dir}")
    # 只挡真正会出事的组合：递归 + 输出落在源目录之内（含源目录本身）。
    # 此时 rglob 会把刚写出的 .html 之外的东西反复扫到——.html 虽不匹配的
    # MD_SUFFIXES，但每一次新增子目录都会被再次遍历，产物与源码也无法区分。
    # 非递归模式下输出在源内是安全的（顶层 .md 集合在开写前就已确定），
    # 且「原地发布」正是常见用法，不该一并禁掉。
    # 用 unresolved 比较：output 若经符号链接指回源目录内部，照样要挡住
    check_output_location(input_dir, output_dir, recursive)

    outcome = BatchOutcome()
    if plan is None:
        plan = plan_targets(input_dir, output_dir, recursive=recursive, ignore=ignore,
            # 走到这里说明上面的检查已放行：递归 + 输出在源内只会是「非递归」组合，
            # 此时输出目录里的 .md 本就不该被扫（顶层 iterdir 会看到），仍需自排除
            output_is_inside=False,
        )
    pairs = plan.pairs
    outcome.skipped_dirs = plan.skipped_dirs
    outcome.ignored_dirs = plan.ignored_dirs
    outcome.skipped_files = plan.skipped_files
    outcome.ignored = plan.ignored

    if not pairs:
        # 先判空再建目录：空输入不该在磁盘上留下一个凭空出现的空目录，
        # CLI 的措辞也承诺了"输出目录未改动"。
        log.warning("目录里没有可转换的 Markdown 文件: %s", input_dir)
        return outcome

    output_dir.mkdir(parents=True, exist_ok=True)
    log.debug("输出目录就绪: %s（recursive=%s）", output_dir, recursive)
    _convert_pairs(pairs, options_factory or (lambda _src: options), progress, outcome)
    return outcome


def _convert_pairs(
    pairs: Sequence[tuple[Path, Path]],
    options_factory: Callable[[Path], core.RenderOptions],
    progress,
    outcome: BatchOutcome,
) -> None:
    """逐文件渲染并原子写出，失败只记进 outcome、不中断同批。

    目录模式与指定文件模式共用这一段：前者所有文件用同一份 options，
    后者按文件名给每篇生成独立 <title>。差异只在 options_factory。
    """
    task = progress.add_task("转换", total=len(pairs)) if progress is not None else None
    for src, dst in pairs:
        if progress is not None and task is not None:
            progress.update(task, description=f"转换 {src.name}")
        try:
            html = core.convert(src.read_text(encoding="utf-8"), options_factory(src))
        except (OSError, UnicodeDecodeError) as exc:
            # 读取类失败：文件被挪走、权限不足、不是 UTF-8。归类为"这个文件
            # 没做成"，不中断整批。
            reason = f"{type(exc).__name__}: {exc}"
            outcome.failed.append((src, reason))
            log.warning("跳过（读取失败）%s: %s", src, reason)
        except Exception as exc:  # noqa: BLE001 —— 渲染插件不应拖垮整批
            reason = f"{type(exc).__name__}: {exc}"
            outcome.failed.append((src, reason))
            log.warning("跳过（转换失败）%s: %s", src, reason)
        else:
            try:
                # 递归模式下目标可能落在尚未创建的子目录里
                dst.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write_text(dst, html)
            except OSError as exc:
                reason = f"{type(exc).__name__}: {exc}"
                outcome.failed.append((src, reason))
                log.warning("跳过（写出失败）%s -> %s: %s", src, dst, reason)
            else:
                outcome.succeeded.append(dst)
                log.info("转换完成: %s -> %s（%d 字节）", src.name, dst.name, len(html.encode("utf-8")))
        if progress is not None and task is not None:
            progress.advance(task)


def _check_stem_collisions(files: Sequence[Path]) -> None:
    """预检目标文件名冲突，有冲突就整体拒绝、一个文件都不转。

    指定文件模式是平铺输出，只用 stem.html 命名。a/x.md 与 b/x.md（或
    x.md 与 x.markdown）会落到同一个目标上，后写的静默覆盖先写的；
    对发布工具来说这是丢内容，必须在开写之前拦下并把冲突组列清楚。
    """
    groups: dict[str, list[Path]] = {}
    for path in files:
        groups.setdefault(path.stem, []).append(path)
    clashes = {stem: paths for stem, paths in groups.items() if len(paths) > 1}
    if not clashes:
        return
    details = "；".join(
        f"{stem}{HTML_SUFFIX} ← " + "、".join(str(p) for p in paths)
        for stem, paths in sorted(clashes.items())
    )
    raise ValueError(
        f"输入文件重名，目标 .html 会互相覆盖：{details}。"
        "本次不转换任何文件；请改名或分两次调用。"
    )


def convert_files(
    files: Sequence[Path],
    output_dir: Path,
    options_factory: Callable[[Path], core.RenderOptions],
    *,
    progress=None,
) -> BatchOutcome:
    """把指定的若干 Markdown 文档转成 HTML，平铺写进 output_dir。

    与 :func:`convert_directory` 的区别：不做目录遍历、不看 ignore、
    不保留相对目录结构；每个文件按自身 stem 命名，<title> 由
    ``options_factory`` 按文件生成（单篇独立成页）。

    文件名冲突是整批前置校验（见 :func:`_check_stem_collisions`）：抛
    ValueError 时磁盘上没有任何改动，由 CLI 转成退出码 2。其余失败仍按
    单文件隔离，记进 BatchOutcome.failed。
    """
    _check_stem_collisions(files)
    pairs = [(src, output_dir / (src.stem + HTML_SUFFIX)) for src in files]
    outcome = BatchOutcome()
    if not pairs:
        return outcome
    output_dir.mkdir(parents=True, exist_ok=True)
    log.debug("临时转换输出目录就绪: %s（%d 个文件）", output_dir, len(pairs))
    _convert_pairs(pairs, options_factory, progress, outcome)
    return outcome
