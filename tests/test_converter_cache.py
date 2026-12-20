"""转换器复用：批量转换时同参数的 mistune 实例只构造一次。

缓存是性能改动，正确性边界是「复用不能改变任何一个字符的产物」，
所以这里既测身份（is），也拿未经缓存的新建实例做输出对照。
"""

from __future__ import annotations

import mistune
import pytest

from dtc.core import (
    DEFAULT_PLUGINS,
    EXTENSIONS,
    RenderOptions,
    _build_converter,
    convert,
    create_converter,
)


@pytest.fixture(autouse=True)
def _clear_cache():
    """缓存跨用例清零，避免命中数被其它用例污染。"""
    _build_converter.cache_clear()
    yield
    _build_converter.cache_clear()


def test_same_parse_options_reuse_instance():
    a = create_converter(RenderOptions())
    b = create_converter(RenderOptions())
    assert a is b
    info = _build_converter.cache_info()
    assert info.misses == 1 and info.hits == 1


@pytest.mark.parametrize(
    "other",
    [
        RenderOptions(title="另一个标题"),
        RenderOptions(styles=("x.css",)),
        RenderOptions(sheets=("y.css",)),
        RenderOptions(highlight=None),
    ],
)
def test_document_level_options_do_not_split_cache(other):
    """title / styles / sheets / highlight 只在 wrap_document 阶段消费。

    拿它们当缓存键会为每个页面白建一个解析器，正是这次优化要避免的。
    """
    assert create_converter(RenderOptions()) is create_converter(other)
    assert _build_converter.cache_info().misses == 1


def test_escape_and_hard_wrap_get_distinct_instances():
    default = create_converter(RenderOptions())
    for opts in (
        RenderOptions(escape=True),
        RenderOptions(hard_wrap=True),
        RenderOptions(escape=True, hard_wrap=True),
    ):
        assert create_converter(opts) is not default
    assert _build_converter.cache_info().currsize == 4


_SAMPLE = (
    "# 标题\n\n"
    "| a | b |\n| - | -: |\n| 1 | 2 |\n\n"
    "> [!note] 提示\n> 正文\n\n"
    "```python\nprint(1)\n```\n"
)


def test_reused_instance_renders_identically():
    md = create_converter(RenderOptions())
    assert md(_SAMPLE) == md(_SAMPLE)
    # 整页入口连着调两次，走的是同一个缓存实例
    assert convert(_SAMPLE) == convert(_SAMPLE)


def test_cached_converter_matches_fresh_instance():
    """复用不能靠「恰好这次输入简单」过关：与未缓存的新建实例逐字对照。"""
    fresh = mistune.create_markdown(
        escape=False,
        hard_wrap=False,
        plugins=list(DEFAULT_PLUGINS) + list(EXTENSIONS.values()),
    )
    cached = create_converter(RenderOptions())
    assert cached(_SAMPLE) == fresh(_SAMPLE)


def test_cache_is_bounded():
    """四项布尔组合之外的实例不该无限堆积。"""
    for _ in range(50):
        for escape in (False, True):
            for hard_wrap in (False, True):
                create_converter(RenderOptions(escape=escape, hard_wrap=hard_wrap))
    assert _build_converter.cache_info().currsize == 4
