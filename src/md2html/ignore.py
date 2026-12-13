r"""Markdown 文件的忽略规则：目录名 / 文件名两段式匹配。

支持的写法只有两种：

====================  ======================================================
写法                  含义
====================  ======================================================
``draft/``            名为 draft 的**目录**，任意层级；整棵剪掉
``draft.md``          名为 draft.md 的**文件或目录**，任意层级
``/draft.md``         前导 ``/`` 锚定配置根，只匹配根下那一段
``!draft.md``         取反：把前面规则排除掉的救回来
``'\#readme.md'``     TOML 字面量字符串里的字面量 ``#``
====================  ======================================================

**没有通配符。** ``* ? **`` 一律按字面量处理：写 ``*.md`` 只会忽略一个
真叫 ``*.md`` 的文件，不报错也不通配。想排除某类后缀就只能逐个列出来——
这是刻意的取舍，规则表短、行为可预测，不需要正则引擎，也不存在
「我以为这个模式匹配上了」的静默误判。

同理，字符类 ``[abc]``、花括号展开、``**/`` 这些也都不认，全部按字面量。

**TOML 转义注意**：TOML 普通字符串（双引号）只认
``\b \t \n \f \r \" \\ \uXXXX \UXXXXXXXX`` 这几种转义，``\#`` 不在其中，
写了就是解析错误。所以字面量 ``#`` 要用 TOML **字面量字符串**（单引号，
内部不做任何转义）：

```toml
ignore = ['\#readme.md', '!important.md']
```

「父目录被排除，里面的文件就救不回来」：忽略目录会整棵剪掉、不再下探，所以

```toml
ignore = ["notes/private/", "!notes/private/keep.md"]   # keep.md 仍然不会出现
```

想保留个别文件，就别忽略整个目录，改成：

```toml
ignore = ["notes/private/*.md"]                         # *.md 是字面量文件名
```

——当然这只对一个真叫 ``*.md`` 的文件生效。没有通配符时，
「保留目录里个别文件」的准确做法是忽略那些文件自己，或把要保留的
子目录单独列出来。

刻意不做的事：

- **不读 .gitignore，也不支持递归 .ignore 文件。** 配置只有一份
  md2html.toml，规则就写在里面；「哪些文件算笔记」是仓库级决定，
  不该分散在各层目录里。
- **不做大小写折叠。** ``Draft.md`` 不会忽略 ``draft.md``。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .logging import get_logger

log = get_logger("ignore")


class IgnoreError(Exception):
    """规则本身写错了。消息直接可上控制台。"""


@dataclass(frozen=True, slots=True)
class Pattern:
    """一条编译好的忽略规则。

    不做正则：只存「要匹配哪一段」「是否锚定根」「是否只匹配目录」，
    匹配时按路径段逐一比较字符串。
    """

    #: 原始写法，报错与日志里回显
    raw: str
    #: 要比较的路径段（已去掉取反符、前导 /、末尾 /）
    name: str
    #: True 表示「不忽略」（取反规则）
    negated: bool
    #: True 表示只匹配目录（模式体以 / 结尾）
    dir_only: bool
    #: True 表示只匹配根下的那一段（模式带前导 /）
    rooted: bool


def compile_pattern(raw: str) -> Pattern:
    """编译单条规则。空行与 ``#`` 注释由 compile_patterns 先滤掉。"""
    if not raw.strip():
        raise IgnoreError("ignore 规则里有空项（写了 \"\" 或纯空白）")
    if raw.strip().endswith("\\"):
        raise IgnoreError(f"ignore 规则 {raw!r} 以孤立的反斜杠结尾")

    negated = False
    body = raw
    if body.startswith("!"):
        negated = True
        body = body[1:]
        if body[:1] == "!":
            raise IgnoreError(
                f"ignore 规则 {raw!r}：连续两个 '!' 只有第一个生效，"
                f"字面量 '!' 请写作 '\\!'"
            )
        if body[:1] == "#":
            raise IgnoreError(
                f"ignore 规则 {raw!r}：取反符 ! 后面是 '#'，字面量请写作 '\\#'"
            )
    if body.startswith("#"):
        # compile_patterns 已把裸 # 当注释滤掉；单独调用本函数时明确报错
        raise IgnoreError(
            f"ignore 规则 {raw!r} 以 # 开头：裸 # 视为注释，字面量 # 请写作 \\#"
        )

    # 反斜杠转义：\! \# \\ 都取字面量。这是唯一还需要"解析"的地方，
    # 不做的话用户没法写出以 ! 或 # 开头的名字。
    if "\\" in body:
        out_chars: list[str] = []
        i, n = 0, len(body)
        while i < n:
            ch = body[i]
            if ch == "\\":
                if i + 1 >= n:
                    raise IgnoreError(
                        f"ignore 规则 {raw!r} 以孤立的反斜杠结尾"
                    )
                out_chars.append(body[i + 1])
                i += 2
                continue
            out_chars.append(ch)
            i += 1
        body = "".join(out_chars)

    dir_only = body.endswith("/")
    if dir_only:
        body = body[:-1]

    rooted = body.startswith("/")
    if rooted:
        body = body[1:]
    if not body:
        raise IgnoreError(f"ignore 规则 {raw!r} 去掉修饰后为空")
    if "/" in body:
        # 以前支持过路径/通配符写法，现在只认一段名字。给明确改法比静默
        # 当字面量好——否则用户以为 "notes/*.md" 生效了，实际只在等一个
        # 真叫 "notes/*.md" 的文件。
        raise IgnoreError(
            f"ignore 规则 {raw!r}：已不支持含 '/' 的路径与通配符，"
            f"只能写目录名（如 'private/'）或文件名（如 'draft.md'）；"
            f"要锚定配置根就在前面加 '/'，如 '/README.md'"
        )

    return Pattern(
        raw=raw, name=body, negated=negated, dir_only=dir_only, rooted=rooted
    )


def compile_patterns(entries: list[str], origin: str) -> tuple[Pattern, ...]:
    """编译整份规则表；空表返回空元组。

    ``origin`` 只用于报错回显（配置里是「md2html.toml 的 ignore」）。
    """
    if not entries:
        return ()
    if not isinstance(entries, list):
        raise IgnoreError(f"{origin} 应为字符串数组")
    out: list[Pattern] = []
    for item in entries:
        if not isinstance(item, str):
            raise IgnoreError(f"{origin} 里有一项不是字符串：{item!r}")
        text = item.strip()
        # 裸 # 开头 = 注释。放在这一层决定而不是丢给 compile_pattern 报错：
        # 数组里夹注释是 toml 里最自然的写法，而 TOML 的数组内不支持行内
        # 注释，所以只能靠这个约定。字面量 # 写作 \#。
        if text.startswith("#"):
            continue
        # 空串/纯空白不当注释跳过：写 ignore = [""] 几乎都是笔误，跳过会让
        # 这条规则静默消失，用户还以为某类笔记被排除了。
        if not text:
            raise IgnoreError(f"{origin} 里有空项（写了 \"\" 或纯空白）")
        out.append(compile_pattern(text))
    if not out:
        log.debug("%s 里只有空行与注释，等于没写", origin)
    return tuple(out)


def _hits(pat: Pattern, parts: tuple[str, ...], leaf: str, is_dir: bool) -> bool:
    """单条规则是否命中。

    规则只跟**一段**名字比较：

    - ``rooted``：只比第一段（根下那层）
    - 否则：比最后一段，也就是任意层级里同名的文件或目录

    目录规则（末尾 ``/``）不匹配同名文件；文件规则两种都匹配，
    这样 ``draft.md`` 写成文件名也能把同名子目录挡掉。
    """
    if pat.dir_only and not is_dir:
        return False
    if pat.rooted:
        if not parts:
            return False
        return parts[0] == pat.name
    return leaf == pat.name


def matches(patterns: tuple[Pattern, ...], rel: Path, *, is_dir: bool) -> bool | None:
    """对一条相对路径求最后命中的规则。

    返回 True = 应忽略，False = 被取反规则显式保留，None = 没有规则命中
    （由调用方按默认策略处理）。「最后命中者胜」与 gitignore 一致，
    所以 ``drafts/`` 后面写 ``!drafts/keep.md`` 能生效，顺序反了就不能。
    """
    parts = rel.parts
    leaf = parts[-1] if parts else ""
    result: bool | None = None
    for pat in patterns:
        if _hits(pat, parts, leaf, is_dir):
            result = not pat.negated
    return result


def explain(
    patterns: tuple[Pattern, ...], rel: Path, *, is_dir: bool
) -> tuple[bool | None, str | None]:
    """同 matches，但附带「是哪条规则决定的」，用于 --verbose 诊断。"""
    parts = rel.parts
    leaf = parts[-1] if parts else ""
    result: bool | None = None
    why: str | None = None
    for pat in patterns:
        if _hits(pat, parts, leaf, is_dir):
            result = not pat.negated
            why = pat.raw
    return result, why
