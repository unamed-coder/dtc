"""Lucide 图标的 SVG 路径数据（仅收录 Callout 用到的那几个）。

为什么不用 emoji：Obsidian 官方主题画的是 Lucide 线性图标，颜色跟随
``--callout-color``。emoji 是彩色位图，既不上色也和正文基线错位，
视觉上差得很远，所以这里把路径直接内联进 HTML。

为什么不用图标字体 / 外链：Callout 只有十来个图标，内联 SVG 每条不过
一两百字节，换来的是「产物单文件、离线可看、不引第三方资源」。

数据来自 Lucide 的 MIT 授权源（Obsidian 本身也是这么用的），
只保留 ``d``/几何属性，统一以 24x24 viewBox、stroke=currentColor 输出。
"""

from __future__ import annotations

#: 图标名 -> 内部 SVG 片段。名字与 Obsidian 的 ``--callout-icon`` 取值一致。
PATHS: dict[str, str] = {
    # note（默认）：pencil
    "pencil": (
        '<path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352'
        'a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z"/>'
        '<path d="m15 5 4 4"/>'
    ),
    # abstract / summary / tldr：clipboard-list
    "clipboard-list": (
        '<rect x="8" y="2" width="8" height="4" rx="1" ry="1"/>'
        '<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>'
        '<path d="M12 11h4"/><path d="M12 16h4"/><path d="M8 11h.01"/><path d="M8 16h.01"/>'
    ),
    # info
    "info": '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
    # todo
    "check-circle-2": '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
    # important / tip / hint：flame
    "flame": (
        '<path d="M12 3q1 4 4 6.5t3 5.5a1 1 0 0 1-14 0 5 5 0 0 1 1-3 1 1 0 0 0 5 0c0-2-1.5-3-1.5-5q0-2 2.5-4"/>'
    ),
    # success / check / done
    "check": '<path d="M20 6 9 17l-5-5"/>',
    # question / faq / help
    "help-circle": (
        '<circle cx="12" cy="12" r="10"/>'
        '<path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/>'
        '<path d="M12 17h.01"/>'
    ),
    # warning / caution / attention
    "alert-triangle": (
        '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/>'
        '<path d="M12 9v4"/><path d="M12 17h.01"/>'
    ),
    # failure / fail / missing
    "x": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    # danger / error
    "zap": (
        '<path d="M4 14a1 1 0 0 1-.78-1.63l9.9-10.2a.5.5 0 0 1 .86.46l-1.92 6.02A1 1 0 0 0 13 10h7'
        'a1 1 0 0 1 .78 1.63l-9.9 10.2a.5.5 0 0 1-.86-.46l1.92-6.02A1 1 0 0 0 11 14z"/>'
    ),
    # bug
    "bug": (
        '<path d="M12 20v-9"/>'
        '<path d="M14 7a4 4 0 0 1 4 4v3a6 6 0 0 1-12 0v-3a4 4 0 0 1 4-4z"/>'
        '<path d="M14.12 3.88 16 2"/><path d="M21 21a4 4 0 0 0-3.81-4"/>'
        '<path d="M21 5a4 4 0 0 1-3.81 4"/><path d="M8 2l1.88 1.88"/>'
        '<path d="M6.81 17A4 4 0 0 1 3 21"/><path d="M6.81 9A4 4 0 0 0 3 5"/>'
    ),
    # example
    "list": (
        '<path d="M3 5h.01"/><path d="M3 12h.01"/><path d="M3 19h.01"/>'
        '<path d="M8 5h13"/><path d="M8 12h13"/><path d="M8 19h13"/>'
    ),
    # quote：Obsidian 用的是字形图标 quote-glyph，这里用最接近的 Lucide quote
    "quote": (
        '<path d="M16 3a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2 1 1 0 0 1 1 1v1a2 2 0 0 1-2 2 1 1 0 0 0-1 1v2'
        'a1 1 0 0 0 1 1 6 6 0 0 0 6-6V5a2 2 0 0 0-2-2z"/>'
        '<path d="M5 3a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2 1 1 0 0 1 1 1v1a2 2 0 0 1-2 2 1 1 0 0 0-1 1v2'
        'a1 1 0 0 0 1 1 6 6 0 0 0 6-6V5a2 2 0 0 0-2-2z"/>'
    ),
    # 折叠箭头。Obsidian 用 right-triangle，展开时旋转 90°。
    "chevron-right": '<path d="m9 18 6-6-6-6"/>',
}

_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" '
    'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
    'stroke-linejoin="round" class="svg-icon {cls}" aria-hidden="true">{body}</svg>'
)


def icon(name: str, cls: str = "", size: int = 16) -> str:
    """按名字取图标；未知名字回退到 note 的铅笔，保证永不输出空图标。"""
    body = PATHS.get(name) or PATHS["pencil"]
    return _SVG.format(size=size, cls=cls, body=body)


def lucide_class(name: str) -> str:
    """Obsidian 的 ``--callout-icon`` 取值（``lucide-*``），供 CSS 挂钩。"""
    return f"lucide-{name}" if name in PATHS else "lucide-pencil"
