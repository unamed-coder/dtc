r"""日记仓库结构健康检查（``md2html diagnose``）。

术语
====

- **时间号**：``YYMMDDDOW`` 格式的日期，如 ``261220Sun``（6 位数字 +
  3 字母周几，首字母大写）。
- **一录**：仓库根下一个长度为 2、含前导零的数字目录（``13``、``14``…）。
- **短篇日记**：直接用时间号当标题（也即文件名），放在录目录下。
- **标准日记**：有独立标题，按日期多一层目录，放在 ``<录>/<时间号>/`` 下。

约定布局
========

::

    <root>/<录>/<时间号>.md              短篇日记（261220Sun.md）
    <root>/<录>/<时间号>/<独立标题>.md    标准日记（261219Sat/回望那天.md）

四项检查
========

1. 仓库根下**只有**录目录（两位数字、含前导零）；
2. 每录直接包含的文件与从属文件夹都符合时间号命名；
3. 标准日记不使用时间号命名（用独立标题）；
4. 任何未预期的内容都报出来，不做静默跳过。

刻意不校验的事
==============

- **不做 frontmatter 检查**，本轮需求未包含，后续再补。
- **不检查"日期目录是否为空"或"短篇日记是否配套"**：空目录没有内容，
  不属于"未预期的内容"；是否每个日期都有一篇短篇日记是写作习惯，不是结构约束。

根目录豁免
==========

根下以 ``.`` 开头的条目（``.git``、``.gitignore`` 等版本控制设施）和
``md2html.toml``（本工具自己的配置）不算日记内容，不参与检查。
**录目录与日期目录内部的隐藏条目不豁免**，一律按未预期内容报告。

排除清单
========

``md2html.toml`` 里的 ``diagnose_exclude`` 是**独立字段**，与 build 用的
``ignore`` 各管各的：前者决定"哪些路径不参与体检"，后者决定"哪些 .md
不发布"。语义是反的，共用一份表改一边会悄悄改变另一边的行为。

实现上只用 tomllib **读这一个键**，不走 ``load_config``：配置里主题名拼错、
有未知字段、甚至 TOML 语法坏掉，体检照样能跑，最多是"不应用排除项 +
一条提示"。体检恰恰该在这种时候还能告诉你仓库结构有没有坏。

相对路径按**配置文件所在目录**解析（与 styles 一致）；写目录则整棵跳过，
写单文件则跳过该文件。``.`` 开头条目与 ``md2html.toml`` 的内置豁免保留。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
import re
import tomllib

from .batch import MD_SUFFIXES
from .config import find_config
from .logging import get_logger

log = get_logger("diagnose")

#: 录目录名：恰好两位数字。含前导零指 01–09 这类写法，10 以上自然没有零，
#: 统一用 \d{2} 表达"长度固定为 2 的数字串"。
_VOLUME_NAME = re.compile(r"^\d{2}$")

#: 周几缩写（首字母大写，其余小写），按 datetime.weekday() 顺序排列
_DOW_ORDER = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_DOW = frozenset(_DOW_ORDER)

#: 时间号：6 位日期 + 3 字母周几
_TIME_NUMBER = re.compile(r"^(\d{6})([A-Z][a-z]{2})$")

#: "看起来像时间号"的宽松形状，用于判定标准日记是否误用了时间号命名。
#: 比合法时间号宽：只要形状像（哪怕周几拼错、大小写不对）就该提醒，
#: 因为标准日记本该用独立标题。
_TIME_NUMBER_SHAPE = re.compile(r"^\d{6}[A-Za-z]{3}$")

#: 根目录下不算日记内容的名字
_ROOT_EXEMPT = frozenset({"md2html.toml"})

#: md2html.toml 里 diagnose 专属的排除字段
_EXCLUDE_KEY = "diagnose_exclude"


def load_diagnose_excludes(
    root: Path, *, stop_at: Path | None = None
) -> tuple[frozenset[Path], str | None]:
    """只读 md2html.toml 的 diagnose_exclude，返回 (绝对路径集合, 提示)。

    刻意不走 ``load_config``：它会对未知字段、类型、主题名做严格校验并抛错，
    而体检应当在配置本身有问题时依然可用。这里只认那一个键，其余一概不
    解析、不校验。

    返回的提示是非致命的（配置文件语法坏、字段类型不对、文件找不到），
    由 CLI 打出来即可，不改成退出码、也不算结构问题。
    """
    path = find_config(root, stop_at=stop_at)
    if path is None:
        return frozenset(), None
    try:
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return frozenset(), f"md2html.toml 无法解析（{exc}），本次不应用 {_EXCLUDE_KEY}"

    value = raw.get(_EXCLUDE_KEY)
    if value is None:
        return frozenset(), None
    if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
        return frozenset(), f"{_EXCLUDE_KEY} 应为字符串数组，本次忽略该配置"

    # 相对路径按配置文件所在目录解析；resolve 后与遍历到的条目比对
    base = path.parent
    out: set[Path] = set()
    for item in value:
        text = item.strip()
        if not text:
            continue
        out.add((base / text).resolve())
    log.debug("diagnose 排除项 %d 条（配置 %s）", len(out), path)
    return frozenset(out), None


def _is_excluded(path: Path, excludes: frozenset[Path]) -> bool:
    """path 本身被排除，或位于某个被排除的目录之内。"""
    resolved = path.resolve()
    return any(resolved == ex or ex in resolved.parents for ex in excludes)


def time_number_error(text: str) -> str | None:
    """返回 text 不是合法时间号的原因；合法则返回 None。

    依次校验：格式（6 位数字 + 3 字母周几，首字母大写）、周几缩写、
    日期本身合法（月 01–12、日在当月范围内），以及**周几与公历是否吻合**。

    ``YY`` 表示 2000–2099（``20`` + YY 构造年份），不用 strptime 的
    ``%y`` 分段映射——那会把 69–99 落到 1969–1999 去。
    """
    m = _TIME_NUMBER.fullmatch(text)
    if m is None:
        return "格式应为 YYMMDDDOW（6 位数字 + 3 字母周几，首字母大写）"
    if m.group(2) not in _DOW:
        return f"周几缩写 {m.group(2)!r} 不合法（应为 {'/'.join(_DOW_ORDER)}）"
    digits = m.group(1)
    try:
        date = datetime(2000 + int(digits[:2]), int(digits[2:4]), int(digits[4:6]))
    except ValueError:
        return f"日期 {digits!r} 不合法（YY 为 00–99 → 2000–2099，月 01–12、日须在当月范围内）"
    expected = _DOW_ORDER[date.weekday()]
    if m.group(2) != expected:
        return f"{date:%Y-%m-%d} 是 {expected}，不是 {m.group(2)}"
    return None


def is_time_number(text: str) -> bool:
    """text 是否是合法时间号（YYMMDDDOW），含周几与公历吻合校验。"""
    return time_number_error(text) is None


def is_markdown_name(name: str) -> bool:
    """文件名后缀是否算 Markdown（与 batch 的判定保持一致）。"""
    return Path(name).suffix.lower() in MD_SUFFIXES


@dataclass(frozen=True, slots=True)
class Issue:
    """一条健康问题。``rel`` 相对仓库根，便于直接照着去修。"""

    rel: Path
    kind: str
    message: str


@dataclass(slots=True)
class DiagnoseReport:
    """检查结果。``issues`` 为空即结构健康。"""

    root: Path
    issues: list[Issue] = field(default_factory=list)
    #: 内部用：已 resolve 的排除路径集合，不参与问题计数
    excludes: frozenset[Path] = field(default=frozenset(), repr=False)
    #: 因排除清单而没有检查的相对路径
    excluded: list[Path] = field(default_factory=list)
    volumes: int = 0
    date_dirs: int = 0
    short_diaries: int = 0
    standard_diaries: int = 0

    @property
    def ok(self) -> bool:
        return not self.issues

    def summary(self) -> str:
        return (
            f"{self.volumes} 录、{self.date_dirs} 个日期目录、"
            f"{self.short_diaries} 篇短篇日记、{self.standard_diaries} 篇标准日记"
        )

    def add(self, rel: Path, kind: str, message: str) -> None:
        self.issues.append(Issue(rel=rel, kind=kind, message=message))
        log.debug("diagnose 发现问题 [%s] %s: %s", kind, rel, message)


def _sorted_entries(dir_path: Path, rel: Path, report: DiagnoseReport) -> list[Path]:
    """列目录；不可读也算一条问题，不静默略过；排除项在此层过滤。

    在「列目录」这一层过滤而不是在各检查分支里判断，目录整棵跳过天然成立：
    被排除的目录根本不会作为 entry 返回，自然也不会下探。
    """
    try:
        entries = sorted(dir_path.iterdir(), key=lambda e: e.name)
    except OSError as exc:
        report.add(rel, "unreadable_dir", f"目录无法列出内容：{exc}")
        return []
    if not report.excludes:
        return entries
    out: list[Path] = []
    for entry in entries:
        if _is_excluded(entry, report.excludes):
            child = rel / entry.name
            report.excluded.append(child)
            log.debug("diagnose 排除: %s", child)
        else:
            out.append(entry)
    return out


def _unexpected(report: DiagnoseReport, rel: Path, what: str) -> None:
    report.add(rel, "unexpected_entry", f"未预期的内容：{what}")


def _check_date_dir(
    date_dir: Path, rel: Path, report: DiagnoseReport
) -> None:
    """检查 <录>/<时间号>/：只允许独立标题的 Markdown 标准日记。"""
    for entry in _sorted_entries(date_dir, rel, report):
        child = rel / entry.name
        if entry.is_symlink():
            _unexpected(report, child, "符号链接")
        elif entry.is_dir():
            _unexpected(report, child, "标准日记目录下不应再有子目录")
        elif entry.is_file():
            if not is_markdown_name(entry.name):
                _unexpected(report, child, f"非 Markdown 文件 {entry.name!r}")
            elif _TIME_NUMBER_SHAPE.fullmatch(entry.stem):
                report.add(
                    child, "standard_uses_time_number",
                    "标准日记应使用独立标题，不能用时间号命名",
                )
            else:
                report.standard_diaries += 1
        else:
            _unexpected(report, child, "非常规文件")


def _check_volume(vol_dir: Path, report: DiagnoseReport) -> None:
    """检查一录：短篇日记文件 + 时间号日期目录，别的一律报告。"""
    rel = Path(vol_dir.name)
    for entry in _sorted_entries(vol_dir, rel, report):
        child = rel / entry.name
        # 录内不豁免隐藏条目：它们不是日记内容
        if entry.is_symlink():
            _unexpected(report, child, "符号链接")
        elif entry.is_dir():
            why = time_number_error(entry.name)
            if why is not None:
                report.add(
                    child, "bad_date_dir_name",
                    f"录下的从属文件夹应为时间号（YYMMDDDOW，如 261219Sat），"
                    f"实际为 {entry.name!r}：{why}",
                )
            else:
                report.date_dirs += 1
                _check_date_dir(entry, child, report)
        elif entry.is_file():
            if not is_markdown_name(entry.name):
                _unexpected(report, child, f"非 Markdown 文件 {entry.name!r}")
                continue
            why = time_number_error(entry.stem)
            if why is not None:
                report.add(
                    child, "bad_short_diary_name",
                    f"短篇日记应以时间号命名（YYMMDDDOW.md，如 261220Sun.md），"
                    f"实际为 {entry.name!r}：{why}",
                )
            else:
                report.short_diaries += 1
        else:
            _unexpected(report, child, "非常规文件")


def check_repository(
    root: Path, excludes: frozenset[Path] = frozenset()
) -> DiagnoseReport:
    """对 root 做四项结构检查，返回报告（不抛异常、不写文件）。

    ``excludes`` 由 ``load_diagnose_excludes`` 给出，是已 resolve 的绝对路径
    集合；不传则只应用内置豁免。
    """
    report = DiagnoseReport(root=root, excludes=excludes)
    for entry in _sorted_entries(root, Path("."), report):
        name = entry.name
        # 根下的版本控制设施与本工具配置不算日记内容
        if name.startswith(".") or name in _ROOT_EXEMPT:
            continue
        rel = Path(name)
        if entry.is_symlink():
            _unexpected(report, rel, "符号链接")
        elif not entry.is_dir():
            report.add(
                rel, "unexpected_root_entry",
                f"仓库根下只允许「录」目录（两位数字、含前导零，如 13），这里是 {name!r}",
            )
        elif not _VOLUME_NAME.fullmatch(name):
            report.add(
                rel, "bad_volume_name",
                f"录目录名应为两位数字（含前导零，如 13），实际为 {name!r}",
            )
        else:
            report.volumes += 1
            _check_volume(entry, report)
    log.info(
        "diagnose 完成: %s，问题 %d 条", report.summary(), len(report.issues)
    )
    return report
