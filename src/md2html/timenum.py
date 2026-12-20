r"""时间号 ``YYMMDDDOW`` 的识别与校验。

被目录结构检查（diagnose）和 Frontmatter 检查共用，所以单独成模块：
两边必须对「什么算合法时间号」给出完全一致的答案。

``YY`` 表示 2000–2099（``20`` + YY 构造年份），不用 strptime 的 ``%y``
两段映射——那会把 69–99 落到 1969–1999 去。
"""

from __future__ import annotations

from datetime import datetime
import re

#: 周几缩写（首字母大写，其余小写），按 datetime.weekday() 顺序排列
_DOW_ORDER = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_DOW = frozenset(_DOW_ORDER)

#: 时间号：6 位日期 + 3 字母周几
_TIME_NUMBER = re.compile(r"^(\d{6})([A-Z][a-z]{2})$")


def time_number_error(text: str) -> str | None:
    """返回 text 不是合法时间号的原因；合法则返回 None。

    依次校验：格式（6 位数字 + 3 字母周几，首字母大写）、周几缩写、
    日期本身合法（月 01–12、日在当月范围内），以及**周几与公历是否吻合**。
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
