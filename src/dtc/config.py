"""仓库级配置：从 dtc.toml 读取 build 的全部渲染选项。

设计取舍：
- 配置只描述「这个仓库怎么发布」，不描述「这次怎么调用」。所以输出目录、
  高亮主题、附加样式都在里面，而输入路径与进度条开关留在命令行——
  前者是仓库属性，后者是每次调用的意图。
- 找不到配置文件不是错误。默认配置能让一个裸 Markdown 仓库直接跑通，
  这是「进目录敲 dtc build」这条体验的前提。
- 未知字段与类型错误一律报错退出 2，不静默忽略。配置里写错一个字段名
  却按默认值安静跑完，产物看起来正常但样式全不对，是最难查的一类问题。
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, get_type_hints

from .assets import (
    HIGHLIGHT_THEMES,
    is_known_highlight_theme,
    normalize_highlight_theme,
)
from .ignore import IgnoreError, Pattern, compile_patterns
from .logging import get_logger

log = get_logger("config")

#: 配置文件名。固定单一名，不做 .dtc.toml 之类的备选——
#: 多个候选名只会让「到底哪个生效」变得需要查文档。
CONFIG_FILENAME = "dtc.toml"

#: 默认模板目录名。刻意不带下划线：它就是仓库里一个看得见的普通目录，
#: 与日记内容平级。diagnose 要把它当工具资产豁免，见 diagnose._ROOT_EXEMPT。
DEFAULT_TEMPLATE_DIRNAME = "templates"

#: 支持的配置字段及其类型。只有这里的名字合法，且类型必须严格匹配
#: （bool 是 int 的子类，所以 bool 字段要单独排除 int，见 _check_type）。
FIELDS: dict[str, type] = {
    "output": str,
    "highlight": str,
    "styles": list,
    "escape_html": bool,
    "hard_wrap": bool,
    "recursive": bool,
    "ignore": list,
    "templates": list,
}

#: 各字段默认值。output 默认 dist——源目录下的一个独立子目录，作为静态
#: 站点的服务器根目录，而不是把 HTML 平铺写回源码里。产物与笔记分开，
#: 既好清理也不会被误提交。
DEFAULTS: dict[str, Any] = {
    "output": "dist",
    "highlight": "github-dark",
    "styles": [],
    "escape_html": False,
    "hard_wrap": False,
    "recursive": False,
    "ignore": [],
    "templates": [DEFAULT_TEMPLATE_DIRNAME],
}

#: 其它子命令专属的字段。build 只把它们当作「合法名字」放行，不解析、
#: 不校验类型、也不带进 Config；由对应子命令自己宽松读取。
#: 这样 diagnose 的排除清单不会污染 build 的配置面，反过来 build 的严格
#: 校验（未知字段报错）也不会因为多写一个 diagnose 字段就误伤。
OTHER_FIELDS: frozenset[str] = frozenset({"diagnose_exclude"})


class ConfigError(Exception):
    """配置文件有问题（语法错、未知字段、类型错）。消息直接可上控制台。"""


@dataclass(frozen=True, slots=True)
class Config:
    """解析并校验后的配置。"""

    #: 输出目录，相对配置文件所在目录解析
    output: Path
    #: highlight.js 主题名；None 表示关闭高亮
    highlight: str | None
    #: 附加样式表：仓库相对路径与 URL 混写，保持原始字符串交给 assets 层区分
    styles: tuple[str, ...]
    escape_html: bool
    hard_wrap: bool
    recursive: bool
    #: 编译好的忽略规则。空元组 = 不忽略任何东西
    ignore: tuple[Pattern, ...]
    #: 模板搜索目录（绝对路径），按配置顺序；相对项以配置目录为基准
    templates: tuple[Path, ...]
    #: 配置文件所在目录；相对路径的解析基准，也是配置生效的根
    root: Path
    #: 实际读到的配置文件路径；用默认配置时为 None
    source: Path | None = None

    @property
    def highlight_theme(self) -> str | None:
        """别名：RenderOptions 用的名字是 highlight，保留以免调用处混淆。"""
        return self.highlight

    def with_source(self, source_dir: Path) -> Config:
        """把 output 重锚到实际源目录旁，返回新 Config。

        只在用默认配置（source 为 None、output 是 cwd/dist）时重锚；读过
        配置文件的 output 已经相对「配置文件所在目录」解析完毕，那是仓库的
        确定位置，不该因为从子目录调用就跟着移动。
        """
        if self.source is not None:
            return self
        # 只有 output 仍是「cwd 下的裸相对名」时才重锚；用户若显式写了
        # ./dist 也一样，因为 tomllib 一读就拼上了 cwd。
        base = source_dir.resolve()
        cwd = Path.cwd()
        # 默认配置里 templates 也是以 cwd 为基准的裸相对名，跟 output 一起重锚，
        # 免得从别的目录调用时模板搜索路径还钉在调用处。
        dirs = tuple(
            base / d.name if d.parent == cwd and d.name == DEFAULT_TEMPLATE_DIRNAME else d
            for d in self.templates
        )
        if self.output.parent == cwd and self.output.name == DEFAULTS["output"]:
            return replace(self, output=base / self.output.name, root=base, templates=dirs)
        return replace(self, templates=dirs)


def find_config(start: Path, *, stop_at: Path | None = None) -> Path | None:
    """从 start 起逐级向上找 dtc.toml，到文件系统根（或 stop_at）为止。

    向上找而不是只看 cwd：在笔记仓库的子目录里敲 build 也应该拿到仓库级
    配置，否则行为会随当前所在层级变化，而这种差异极难察觉。

    ``stop_at`` 只给测试用：把查找上限钉在一个临时目录，避免用例误读到
    开发者机器上更上层的真实配置（这类串味会让测试在不同机器上结果不同）。
    """
    current = start.resolve()
    ceiling = stop_at.resolve() if stop_at is not None else None
    while True:
        candidate = current / CONFIG_FILENAME
        if candidate.is_file():
            log.debug("找到配置文件: %s", candidate)
            return candidate
        if ceiling is not None and current == ceiling:
            log.debug("已到查找上限 %s 仍未发现 %s，使用默认配置", ceiling, CONFIG_FILENAME)
            return None
        parent = current.parent
        if parent == current:
            log.debug("向上找到根目录仍未发现 %s，使用默认配置", CONFIG_FILENAME)
            return None
        current = parent


def load_config(path: Path | None) -> Config:
    """读取并校验配置文件。path 为 None 时返回全默认配置。"""
    if path is None:
        # output 必须落成绝对路径，且基准是「被构建的源目录」而不是 cwd：
        # 否则在 /repo 构建却从 /elsewhere 调用时，dist 会凭空出现在
        # /elsewhere。源目录在这里还不知道，先用 cwd 占位，由 CLI 的
        # with_source() 重锚到实际源目录。
        root = Path.cwd()
        return Config(
            output=root / DEFAULTS["output"],
            highlight=DEFAULTS["highlight"],
            styles=tuple(DEFAULTS["styles"]),
            escape_html=DEFAULTS["escape_html"],
            hard_wrap=DEFAULTS["hard_wrap"],
            recursive=DEFAULTS["recursive"],
            ignore=(),
            templates=(Path.cwd() / DEFAULT_TEMPLATE_DIRNAME,),
            root=Path.cwd(),
            source=None,
        )

    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{path} 不是合法 UTF-8 文本（{exc.reason}）") from None
    except tomllib.TOMLDecodeError as exc:
        # TOMLDecodeError 的消息已含行列号，原样带上比自己重写更有用
        raise ConfigError(f"{path} 不是合法 TOML：{exc}") from None

    if not isinstance(raw, dict):
        # 只有顶层必须是表；内部类型由 _check_type 逐字段把关
        raise ConfigError(f"{path} 顶层必须是 TOML 表（key = value 形式）")

    _check_unknown(raw, path)
    # DEFAULTS 里的数组是模块级可变对象，浅拷贝会把同一个 list 带进本次结果；
    # 一旦后续有代码往 values[key] 里追加，就会污染全局默认配置。逐项复制，
    # 让每次加载都拿到独立副本。
    values: dict[str, Any] = {
        key: list(value) if isinstance(value, list) else value
        for key, value in DEFAULTS.items()
    }
    for key, value in raw.items():
        if key in OTHER_FIELDS:
            continue
        _check_type(key, value, path)
        values[key] = value

    root = path.resolve().parent
    highlight = _normalize_highlight(values["highlight"], path)
    styles = _normalize_styles(values["styles"], root, path)
    ignore = _normalize_ignore(values["ignore"], path)
    template_dirs = _normalize_template_dirs(values["templates"], root, path)

    # normpath 折掉 ".."：output = "../site" 若原样留着，下游做前缀比较时
    # 会把 E:\diary\..\diary-site 误判成在 E:\diary 里面，日志也难读。
    # 用 normpath 而不是 resolve()，避免跟随符号链接改变用户指定的位置。
    out_raw = root / (values["output"] or DEFAULTS["output"])
    output = Path(os.path.normpath(out_raw))
    return Config(
        output=output,
        highlight=highlight,
        styles=styles,
        escape_html=values["escape_html"],
        hard_wrap=values["hard_wrap"],
        recursive=values["recursive"],
        ignore=ignore,
        templates=template_dirs,
        root=root,
        source=path,
    )


def _check_unknown(raw: dict, path: Path) -> None:
    """未知字段报错，并给出建议——拼错名字时「你是不是想写 X」最省时间。"""
    unknown = [k for k in raw if k not in FIELDS and k not in OTHER_FIELDS]
    if not unknown:
        return
    details = []
    for name in unknown:
        hint = _did_you_mean(name)
        details.append(f"    {name}" + (f"（是不是想写 {hint}？）" if hint else ""))
    raise ConfigError(
        f"{path} 有未知配置项：\n" + "\n".join(details)
        + f"\n  合法配置项：{', '.join(sorted(FIELDS))}"
    )


def _did_you_mean(name: str) -> str | None:
    """在合法字段里找一个「几乎一样」的名字：仅大小写或连字符/下划线之差。"""
    folded = name.lower().replace("-", "_")
    for key in FIELDS:
        if key.lower().replace("-", "_") == folded:
            return key
    return None


def _matches_declared_type(kind: type, value: Any) -> bool:
    """裸类型判定，让 _check_type 与导入期自检共用同一套口径。

    bool 是 int 的子类，布尔字段必须显式只认真 bool；其余按声明的 type
    直接 isinstance。用 ``is`` 比较 kind 而不是 isinstance，保证两条路径
    对「声明的是哪种字段」的判断完全一致，不会一边放行一边报错。
    """
    if kind is bool:
        return isinstance(value, bool)
    if kind is str:
        return isinstance(value, str)
    if kind is list:
        return isinstance(value, list)
    return isinstance(value, kind)


#: _check_type 报错时给各声明类型的人话标签
_TYPE_LABELS = {bool: "布尔值", str: "字符串", list: "字符串数组"}


def _check_type(key: str, value: Any, path: Path) -> None:
    """严格类型校验。bool 是 int 子类，所以 bool 字段遇到 int 要专门否掉。"""
    expected = FIELDS[key]
    if not _matches_declared_type(expected, value):
        raise ConfigError(
            f"{path} 的 {key} 应为{_TYPE_LABELS.get(expected, expected.__name__)}，"
            f"实际是 {_type_name(value)}（{value!r}）"
        )


def _type_name(value: Any) -> str:
    return {str: "字符串", bool: "布尔值", int: "整数", float: "浮点数",
            list: "数组", dict: "表"}.get(type(value), type(value).__name__)


#: 表示「关闭高亮」的写法。与历史上 --highlight none 的语义保持一致。
_HIGHLIGHT_OFF = frozenset({"none", "off", "false", "no", ""})


def _normalize_highlight(value: str, path: Path) -> str | None:
    """highlight 取值校验：none/off 表示关闭，其余必须是白名单里的主题名。

    不认识的名字直接报错，不留到浏览器里变 404。大小写不敏感，但会归一
    到规范拼写，免得产物里的 URL 出现用户写的 GitHub-Dark 这种混写。
    """
    raw = value.strip()
    if raw.lower() in _HIGHLIGHT_OFF:
        return None
    if not is_known_highlight_theme(raw):
        raise ConfigError(
            f"{path} 的 highlight 值是未知主题 {value!r}\n"
            f"  可用主题：{', '.join(HIGHLIGHT_THEMES)}\n"
            f"  关闭高亮：highlight = \"none\""
        )
    return normalize_highlight_theme(raw)


def _normalize_styles(value: list, root: Path, path: Path) -> tuple[str, ...]:
    """styles 逐项校验：必须是字符串；相对路径转成基于配置目录的绝对路径。

    转绝对是必要的：build 可能在仓库任意子目录被调用，而相对路径若按 cwd
    解析，同一份配置会指向不同文件。URL 原样保留，交给 assets 层判断。
    """
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ConfigError(
                f"{path} 的 styles 里有一项不是字符串：{_type_name(item)}（{item!r}）"
            )
        text = item.strip()
        if not text:
            raise ConfigError(f"{path} 的 styles 里有空字符串项")
        if _looks_like_url(text):
            out.append(text)
        else:
            out.append(str((root / text).resolve()))
    return tuple(out)


def _normalize_template_dirs(value: list, root: Path, path: Path) -> tuple[Path, ...]:
    """templates 逐项校验：转成以配置目录为基准的绝对目录路径。

    与 styles 同理必须转绝对：build 可能在仓库任意子目录被调用，相对路径
    若按 cwd 解析，同一份配置会指向不同目录。目录**存在与否不在这里校验**：
    默认目录 templates/ 不该逼每个裸仓库都先建一个空文件夹；交给 CLI 的
    _check_paths 在开写前确认「若存在则必须是目录」。
    """
    out: list[Path] = []
    for item in value:
        if not isinstance(item, str):
            raise ConfigError(
                f"{path} 的 templates 里有一项不是字符串：{_type_name(item)}（{item!r}）"
            )
        text = item.strip()
        if not text:
            raise ConfigError(f"{path} 的 templates 里有空字符串项")
        if _looks_like_url(text):
            raise ConfigError(f"{path} 的 templates 只接受本地目录，不接受 URL：{text!r}")
        out.append(Path(os.path.normpath(root / text)))
    return tuple(out)


def _normalize_ignore(value: list, path: Path) -> tuple[Pattern, ...]:
    """编译 ignore 规则表。规则写错直接报错，不跳过——

    一条拼错的忽略规则若被静默丢弃，用户会以为某类笔记被排除了，实际它们
    被发布出去。对发布工具来说这是内容泄露级别的错误，必须拦在开写之前。
    """
    try:
        return compile_patterns(value, f"{path} 的 ignore")
    except IgnoreError as exc:
        raise ConfigError(str(exc)) from None


def _looks_like_url(value: str) -> bool:
    """scheme:// 开头即当 URL。不用更宽松的判断，避免把含冒号的路径误判。"""
    return "://" in value


def check_fields_documented() -> None:
    """自检：FIELDS / DEFAULTS / Config 三处手工同步必须一致。

    Config 是手写的 dataclass，字段并不从 FIELDS 推导，所以漏改一处不会在
    导入时自然暴露：默认值类型写错会让 _check_type 的口径与实际默认行为
    分叉，字段漏加会让 load_config 少带一个值。导入期把键集合、默认值类型、
    Config 字段名三件事一次对齐，比留到测试里更好定位。
    """
    if FIELDS.keys() != DEFAULTS.keys():
        missing = set(FIELDS) ^ set(DEFAULTS)
        raise RuntimeError(f"配置字段与默认值不一致：{sorted(missing)}")

    for name, kind in FIELDS.items():
        default = DEFAULTS[name]
        if not _matches_declared_type(kind, default):
            raise RuntimeError(
                f"配置默认值 {name} 的类型与声明不一致："
                f"期望 {kind.__name__}，实际 {type(default).__name__}（{default!r}）"
            )

    hints = get_type_hints(Config)
    for name in FIELDS:
        if name not in hints:
            raise RuntimeError(f"Config 缺少字段 {name}")


check_fields_documented()
