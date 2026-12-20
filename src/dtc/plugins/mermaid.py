"""Mermaid 流程图插件。

把 ```mermaid 围栏代码块改写成 <div class="mermaid">，交由前端
mermaid.js 在浏览器里渲染成图。服务端不做渲染——那需要 Node 或无头
浏览器，超出这个 CLI 的定位。

宿主为什么是 <div> 而不是 <pre>：mermaid.js 只把 <svg> 追加进宿主元素、
打上 data-processed，并不清理宿主标签。用 <pre> 时它的 white-space:pre
与 monospace 会一直作用在图上，用户样式表里的 pre{background/border/
padding} 更会凭空给图套一个代码框。这也与 mermaid 官方推荐的
<div class="mermaid"> 写法一致。

为什么要在 fenced_code 之前抢注册：mistune 内置的 fenced_code 规则会
把所有围栏块都吃成 <pre><code class="language-*">。本插件用
before="fenced_code" 先把 mermaid 挑出来，其余语言仍然走原路径。
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Match

from mistune import escape

if TYPE_CHECKING:
    from mistune import BaseRenderer, BlockState, Markdown

# 必须是 str，不能 re.compile：mistune 会把所有块规则的 pattern 拼成一个大正则，
# 传 Pattern 对象会被 str() 成 "re.compile('...')"，多余括号会破坏拼接结果。
MERMAID_FENCE: str = (
    r"^(?: {0,3})(?P<fence>`{3,}|~{3,})[ \t]*(?P<info>mermaid|mmd)[ \t]*(?P<rest>[^\n]*)\n"
)


def parse_mermaid(block: "Any", m: Match[str], state: "BlockState") -> int | None:
    fence = m.group("fence")
    closer = fence[0] * len(fence)
    pos = m.end()
    lines: list[str] = []
    closed = False

    while pos < state.cursor_max:
        line = state.get_line(pos)
        pos += len(line)
        if line.rstrip("\n").strip() == closer:
            closed = True
            break
        lines.append(line.rstrip("\n"))

    if not closed:
        # 未闭合的围栏：降级成普通段落文本，不吞掉文档剩余部分
        state.append_token(
            {
                "type": "paragraph",
                "children": [{"type": "text", "text": "```" + m.group("info")}],
            }
        )
        return None

    code = "\n".join(lines)
    # 注意：attrs 里不能用 "text" 这个键。mistune 会把 token 的正文作为
    # 位置参数 text 传给渲染方法，同时展开 attrs 为关键字参数，重名会
    # TypeError: got multiple values for argument 'text'。
    state.append_token(
        {
            "type": "mermaid",
            "raw": code,
            "attrs": {"code": code},
        }
    )
    return pos


def render_mermaid(renderer: "BaseRenderer", text: str, code: str = "") -> str:
    # mermaid.js 读取元素文本；内容里的 HTML 必须转义，否则会被浏览器当成标签。
    # 用 mistune.escape 而非 renderer.escape —— 后者不存在。
    body = code or text
    return (
        '<div class="mermaid" data-dtc-mermaid="1">'
        f"{escape(body, quote=False)}"
        "</div>"
    )


def mermaid(md: "Markdown") -> None:
    md.block.register("mermaid", MERMAID_FENCE, parse_mermaid, before="fenced_code")
    if md.renderer and md.renderer.NAME == "html":
        md.renderer.register("mermaid", render_mermaid)
