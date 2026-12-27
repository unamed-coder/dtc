"""模板层：Markdown 文本 → Markdown 文本的预处理。

与 :mod:`dtc.links` 同构——模板展开必须发生在 mistune 解析**之前**，因为
组件产出的仍然是 Markdown（标题、callout、Mermaid 块，甚至 ``[[...]]``
链接），要整体再交给 mistune 解析一遍。做成 mistune 插件做不到这件事，
而且插件要按页面注入上下文，会与 ``create_converter`` 的实例缓存冲突；
预处理层则完全复用 mistune 自己的渲染与转义。

引擎是 MiniJinja 的 Python 绑定（Rust 实现的受限执行引擎）。用户模板完全
可信，但引擎本身不提供任意 Python 属性访问，所以 context 一律序列化为
dict/list/str/int/bool；真的需要 Python 侧能力时显式 ``add_function`` 注册，
那是可选增强而非主路径。

定界符是薄层而非自研解析器：正文里的 ``$x^2$``、``{{ 普通花括号 }}``、
``[[a]]``、``{% raw %}`` 全部原样穿过，只有 ``{%tpl`` / ``{{tpl:`` /
``{#tpl`` 开头的片段才被引擎求值。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from pathlib import Path

import minijinja

from .logging import get_logger

log = get_logger("template")

#: 薄层定界符。前缀而非另造语法，避免与既有 Markdown 扩展抢字符。
BLOCK_START = "{%tpl"
VARIABLE_START = "{{tpl:"
COMMENT_START = "{#tpl"

#: 一次渲染允许消耗的指令数。普通长文档实测远低于此；主要用来兜住
#: include / macro 互相递归导致的不终止渲染（引擎会抛 BadInclude）。
DEFAULT_FUEL = 200_000


class TemplateRenderError(RuntimeError):
    """模板展开失败，消息里已带引擎给出的种类、模板名与行列。"""


def build_environment(
    dirs: Sequence[Path], *, fuel: int | None = DEFAULT_FUEL
) -> minijinja.Environment:
    """按模板目录构造环境，返回可复用的 MiniJinja 环境。

    ``dirs`` 顺序即搜索优先级。不存在的目录直接跳过：默认目录 ``templates/``
    不该逼每个裸仓库都先建一个空文件夹。``load_from_path`` 自带 ``..`` 与
    反斜杠的路径越界防护，模板名不会逃出给定目录。
    """
    existing = [str(d) for d in dirs if d.is_dir()]
    for d in dirs:
        if not d.is_dir():
            log.debug("模板目录不存在，已跳过: %s", d)
    log.debug("模板搜索路径: %s", existing or "（无）")
    return minijinja.Environment(
        loader=minijinja.load_from_path(existing),
        # 拼错变量当场报错，属于排查体验，不是安全围栏
        undefined_behavior="strict",
        # 模板产出的是 Markdown，绝不能做 HTML 自动转义
        auto_escape_callback=lambda _name: False,
        # Jinja 默认吞掉末尾单个换行；正文要保持逐字稳定
        keep_trailing_newline=True,
        block_start_string=BLOCK_START,
        variable_start_string=VARIABLE_START,
        comment_start_string=COMMENT_START,
        fuel=fuel,
    )


def make_renderer(
    env: minijinja.Environment, context: dict
) -> Callable[[str], str]:
    """把环境 + 页面上下文绑定成 ``str -> str`` 的预处理函数。

    按页面绑定，正好走 ``RenderOptions.template_renderer`` 这个已有扩展点；
    ``core`` 只认 callable、不 import 本模块，模板层可整体替换。
    """

    def render(src: str) -> str:
        try:
            return env.render_str(src, **context)
        except minijinja.TemplateError as exc:
            raise TemplateRenderError(_describe(exc)) from None

    return render


def _describe(exc: minijinja.TemplateError) -> str:
    """把引擎错误压成一行，保留 kind / 模板名 / 行列。

    ``str(exc)`` 带整段源码摘录，适合控制台但会把 batch 的失败原因撑得
    很长；这里取短消息，另外把定位信息拼进前缀。
    """
    where = exc.name or "<文档>"
    line = exc.line if exc.line is not None else "?"
    return f"模板展开失败 [{exc.kind}] {where}:{line} —— {exc.message}"


def _rel(path: Path, base: Path) -> str:
    """相对路径，统一成正斜杠，供模板里拼链接用。"""
    return Path(os.path.relpath(path, base)).as_posix()


def page_context(
    *,
    title: str,
    src: Path,
    dst: Path,
    root: Path,
    pages: Sequence[tuple[str, Path]] = (),
    output_root: Path | None = None,
    asset_base: str = "",
) -> dict:
    """构造传给模板的页面上下文，只含 dict/list/str/int/bool。

    MiniJinja 是受限执行引擎：塞 ``Path`` 或 Python 对象进去，模板里调不了
    方法（``unknown method``）。所以构建树信息先在这里拍平成普通数据。

    ``pages`` 是 ``(标题, 目标 .html 路径)`` 序列；href 一律按当前页面所在
    目录算相对路径，跟 wiki 链接的口径一致。内联/临时模式没有产物树时可
    传空，此时 ``site.pages`` 为空列表、``page.root`` 为空串。
    """
    return {
        "page": {
            "title": title,
            "src": _rel(src, root),
            "out": _rel(dst, root),
            "asset_base": asset_base,
            "root": _rel(output_root, dst.parent) if output_root is not None else "",
        },
        "site": {
            "name": root.name,
            "pages": [
                {"title": name, "href": _rel(page, dst.parent)} for name, page in pages
            ],
        },
    }
