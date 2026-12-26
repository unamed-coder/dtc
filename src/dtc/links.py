"""Markdown 里的 ``[[...]]`` wiki 链接：解析成站点内的相对超链接。

只在 ``build`` 的站点模式下启用（库调用与临时模式保持原样）。核心难点是
「按构建树解析」：同一个 ``[[bar]]`` 在 output/a.html 与 output/notes/c.html
里指向的相对路径不同，必须知道当前页面和目标页面各自在产物树里的位置。

实现放在 Markdown 文本层而不是 mistune 插件里：插件要按页面注入解析器，
会和转换器实例的缓存冲突；预处理成标准 Markdown 链接则完全复用 mistune
自己的链接渲染与转义，不需要再实现一套 HTML 生成。
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from urllib.parse import quote

from .logging import get_logger

log = get_logger("links")

#: ``[[target]]`` / ``[[target|label]]``。不跨行、不允许嵌套方括号。
_WIKI_RE = re.compile(r"\[\[([^\[\]\n]+)\]\]")
#: 围栏代码块起始行（``` / ~~~，允许最多 3 个空格缩进）。
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
#: 行内代码 span。按 CommonMark，开闭反引号数量要一致。
_CODE_SPAN_RE = re.compile(r"(`+)(.*?)\1")
#: 带协议的外部地址：http:// https:// ftp:// … 不做站内相对解析。
_PROTOCOL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*://")
#: 目标里可能出现的 Markdown 后缀。
_MD_SUFFIXES = (".md", ".markdown")


def _escape_label(label: str) -> str:
    """转义 Markdown 链接文本里会提前闭合链接的字符。"""
    return re.sub(r"([\[\]\\])", r"\\\1", label)


def _quote_href(path: str) -> str:
    """把相对路径里的空格/中文等编成 URL 安全的写法。

    ``/``、``#``、``?``、``%`` 保留：前三个是路径与锚点语法，``%`` 防止
    把文件名里已有的百分号编码二次变成 %25。
    """
    return quote(path, safe="/#?%")


def _rewrite_segment(text: str, resolve: Callable[[str], str]) -> str:
    """把一段非代码文本里的 wiki 链接换成标准 Markdown 链接。"""
    def sub(m: re.Match[str]) -> str:
        raw = m.group(1).strip()
        target, sep, label = raw.partition("|")
        target = target.strip()
        # 没写别名时显示目标本身，但去掉 #锚点：[[a#top]] 应显示 "a"
        label = label.strip() if sep else target.partition("#")[0]
        if not target:
            return m.group(0)
        # 带协议的是外部 URL，原样保留（不能把 https:// 的冒号编成 %3A）；
        # 站内目标走解析器拿到相对路径后再做 URL 编码。
        href = target if _PROTOCOL_RE.match(target) else _quote_href(resolve(target))
        # 尖括号包住目标：路径含空格时 Markdown 仍只取一段完整地址
        return f"[{_escape_label(label)}](<{href}>)"

    return _WIKI_RE.sub(sub, text)


def rewrite_wiki_links(text: str, resolve: Callable[[str], str]) -> str:
    """把 [[...]] 改写成 Markdown 链接，跳过围栏代码块、缩进代码块与行内代码。

    ``resolve(target)`` 返回相对当前页面的 href（应已按构建树算好）。
    保留原有换行符，不做任何换行归一化。
    """
    out: list[str] = []
    fence: str | None = None
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        eol = line[len(body):]
        m = _FENCE_RE.match(body)
        if fence is not None:
            # 闭合行：同一围栏字符、长度不小于开栏、行内无其它内容
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) \
                    and body.strip() == m.group(1):
                fence = None
            out.append(line)
            continue
        if m:
            fence = m.group(1)
            out.append(line)
            continue
        if body.startswith("    ") or body.startswith("\t"):
            out.append(line)
            continue
        # 行内代码 span 原样保留，只在其间/前后的普通文本上做替换
        pieces: list[str] = []
        pos = 0
        for cm in _CODE_SPAN_RE.finditer(body):
            pieces.append(_rewrite_segment(body[pos:cm.start()], resolve))
            pieces.append(cm.group(0))
            pos = cm.end()
        pieces.append(_rewrite_segment(body[pos:], resolve))
        out.append("".join(pieces) + eol)
    return "".join(out)


class WikiResolver:
    """把 wiki 目标按构建树解析成「相对当前页面」的 href。

    ``pairs`` 是本批 ``plan_targets`` 得到的 (源文件, 目标 .html) 列表——
    也就是这次真正会产出的页面集合。不在集合里的目标（被 ignore 排除、
    或根本不存在）不会被静默指向一个不存在的页面：记一条 WARNING，仍给出
    一个按当前页面目录解析的 ``<target>.html`` 相对链接，让断链在浏览器里
    表现为 404 而不是在转换时凭空丢内容。
    """

    def __init__(
        self,
        pairs: Sequence[tuple[Path, Path]],
        input_dir: Path,
        current_src: Path,
    ) -> None:
        self._map: dict[Path, Path] = {
            src.resolve(): dst for src, dst in pairs
        }
        self._input_dir = input_dir.resolve()
        self._current_src = current_src.resolve()
        self._current = self._map[self._current_src]
        self._by_stem: dict[str, list[Path]] = {}
        for src in self._map:
            self._by_stem.setdefault(src.stem.lower(), []).append(src)

    def __call__(self, target: str) -> str:
        # 锚点不属于文件名，先摘下来最后再拼回去
        path_part, hash_sep, anchor = target.partition("#")
        path_part = path_part.strip()
        anchor_part = (hash_sep + anchor) if hash_sep else ""
        if not path_part:
            return _quote_href(os.path.basename(self._current)) + anchor_part

        stripped = path_part
        for suffix in _MD_SUFFIXES + (".html",):
            if stripped.lower().endswith(suffix):
                stripped = stripped[:-len(suffix)]
                break

        found = self._locate(stripped)
        if found is None:
            log.warning("wiki 链接目标不在构建树里: %s（页面 %s）", path_part, self._current)
            return _quote_href(stripped + ".html") + anchor_part

        rel = os.path.relpath(self._map[found], self._current.parent)
        return _quote_href(Path(rel).as_posix()) + anchor_part

    def _locate(self, stripped: str) -> Path | None:
        """按「源根相对 → 当前文件相对 → 全树同名」的顺序找目标源文件。"""
        candidate = Path(stripped)
        # 基准都在**源树**里：查的是源文件，命中后再用 _map 换成产物路径。
        # 产物可能整体挪到别处，拿产物目录当基准会把相对链接算错。
        bases = (self._input_dir, self._current_src.parent)
        for base in bases:
            for suffix in _MD_SUFFIXES:
                probe = (base / (stripped + suffix)).resolve()
                if probe in self._map:
                    return probe
        # 同名文件全树唯一时按 stem 命中；重名则不敢猜，交给断链分支
        key = candidate.name.lower()
        matches = self._by_stem.get(key, [])
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            # 带路径的目标可以在重名里再收窄一次
            narrowed = [m for m in matches if str(m).lower().endswith(stripped.lower() + m.suffix.lower())]
            if len(narrowed) == 1:
                return narrowed[0]
        return None
