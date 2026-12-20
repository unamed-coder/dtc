r"""日记 Frontmatter 的解析与校验（``md2html diagnose`` 用）。

约定：每篇日记开头都有被 ``---`` 包裹的 YAML Frontmatter。

字段（只有 ``wip`` 可选）：

==========  ========  =================================================
key         类型      取值
==========  ========  =================================================
title       string    标准日记必需；**短篇日记不应有**
type        string    origin | derivation
method      string    manual | ocr | asr | ocr-revised | asr-revised
date        string    YYMMDDDOW
wip         bool      可选；存在时必须为 true / yes
==========  ========  =================================================

``method`` 里 ``ocr`` / ``asr`` 虽然在枚举内，但**不是预期值**：它们分别
表示「图像文字识别录入、尚未人工检查」与「语音识别录入、尚未人工检查」，
是中间态；``ocr-revised`` / ``asr-revised`` 才是校对过的。所以命中这两个
值时单独报一条，说明原因，而不是当成非法枚举值一笔带过。

刻意不做的事
============

- **不校验 ``date`` 与文件名 / 所在日期目录是否一致**。那是另一层语义，
  需求里没要求；时间号本身的格式与周几校验由 timenum 负责，这里复用。
- **不检查 Frontmatter 之后的正文内容**，也不要求正文非空。
- 不要求 ``title`` 非空字符串：需求只写了 (string)。

用 ``yaml.safe_load``（PyYAML）而不是自己切分键值：YAML 的引号、布尔、
注释、多行字符串都不是正则能正确处理的。PyYAML 按 YAML 1.1 解析，
``true`` / ``yes`` → ``True``，``false`` / ``no`` → ``False``，正好对上
需求里「wip 必须为 true/yes」的口径；带引号的 ``"yes"`` 是字符串，
会因为类型不是 bool 被拦下。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from .timenum import time_number_error

#: 合法字段名
_FIELDS = frozenset({"title", "type", "method", "date", "wip"})

#: 除 wip 外都必需；title 对短篇不适用，见 check_frontmatter
_REQUIRED_COMMON = ("type", "method", "date")

#: 枚举字段的合法值
_ENUM: dict[str, tuple[str, ...]] = {
    "type": ("origin", "derivation"),
    "method": ("manual", "ocr", "asr", "ocr-revised", "asr-revised"),
}

#: 枚举内但「尚未人工检查」的中间态，命中要单独说明原因
_UNREVIEWED: dict[str, str] = {
    "ocr": "图像文字识别录入，尚未人工检查（校对后应为 ocr-revised）",
    "asr": "语音识别录入，尚未人工检查（校对后应为 asr-revised）",
}


@dataclass(frozen=True, slots=True)
class Problem:
    """一条 Frontmatter 问题。``key`` 为 None 表示问题出在整块结构上。"""

    key: str | None
    message: str

    def render(self) -> str:
        return f"[{self.key}] {self.message}" if self.key else self.message


def parse_frontmatter(text: str) -> tuple[dict | None, list[Problem]]:
    """提取开头的 ``---`` 块并解析成 dict。

    返回 ``(data, problems)``；解析不出可用 dict 时 data 为 None。
    """
    # UTF-8 BOM 不算「开头是 ---」，去掉它避免误报
    text = text.lstrip("\ufeff")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, [Problem(None, "开头缺少被 --- 包裹的 Frontmatter")]

    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            body = "\n".join(lines[1:i])
            try:
                data = yaml.safe_load(body)
            except yaml.YAMLError as exc:
                return None, [Problem(None, f"Frontmatter 不是合法 YAML：{exc}")]
            if data is None:
                data = {}
            if not isinstance(data, dict):
                return None, [Problem(None, "Frontmatter 顶层必须是键值表（key: value）")]
            return data, []
    return None, [Problem(None, "Frontmatter 缺少结束的 --- 行")]


def check_frontmatter(data: dict, *, is_short: bool) -> list[Problem]:
    """校验已解析好的字段表，返回全部问题（不因第一条就停）。"""
    problems: list[Problem] = []

    for key in data:
        if key not in _FIELDS:
            problems.append(Problem(None, f"未预期的字段 {key!r}（合法字段：{', '.join(sorted(_FIELDS))}）"))

    # title：短篇不该有，标准必须有
    if is_short:
        if "title" in data:
            problems.append(Problem("title", "短篇日记不应有 title（用时间号当标题）"))
    elif "title" not in data:
        problems.append(Problem("title", "缺少必需字段 title（标准日记应有独立标题）"))

    for key in _REQUIRED_COMMON:
        if key not in data:
            problems.append(Problem(key, f"缺少必需字段 {key}"))

    # 类型：title/type/method/date 都要 string，wip 要 bool
    for key in ("title", "type", "method", "date"):
        if key in data and not isinstance(data[key], str):
            problems.append(Problem(key, f"应为字符串，实际是 {_type_name(data[key])}"))
    if "wip" in data and not isinstance(data["wip"], bool):
        problems.append(Problem("wip", f"应为布尔，实际是 {_type_name(data['wip'])}"))

    # 可选值
    for key, allowed in _ENUM.items():
        value = data.get(key)
        if isinstance(value, str) and value not in allowed:
            problems.append(Problem(key, f"{value!r} 不在可选值内（应为 {' | '.join(allowed)}）"))

    # date：复用时间号校验（含周几与公历吻合）
    date = data.get("date")
    if isinstance(date, str):
        why = time_number_error(date)
        if why is not None:
            problems.append(Problem("date", f"不是合法时间号：{why}"))

    # wip 只许为真
    if isinstance(data.get("wip"), bool) and data["wip"] is not True:
        problems.append(Problem("wip", "存在时必须为 true / yes，不能是 false / no"))

    # 枚举内但尚未人工检查的中间态
    method = data.get("method")
    if isinstance(method, str) and method in _UNREVIEWED:
        problems.append(Problem("method", f"{method!r} 不是预期：{_UNREVIEWED[method]}"))

    return problems


def inspect_diary(path: Path, *, is_short: bool) -> list[Problem]:
    """读一篇日记并返回全部 Frontmatter 问题（健康时返回空表）。"""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [Problem(None, f"无法读取文件：{exc}")]
    data, problems = parse_frontmatter(text)
    if data is None:
        return problems
    return problems + check_frontmatter(data, is_short=is_short)


def _type_name(value: object) -> str:
    return type(value).__name__
