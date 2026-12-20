"""Frontmatter 的解析与字段校验（纯逻辑 + 单文件端到端）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from md2html.frontmatter import (
    Problem,
    check_frontmatter,
    inspect_diary,
    parse_frontmatter,
)


def _base(**over):
    data = {"type": "origin", "method": "manual", "date": "261220Sun"}
    data.update(over)
    return data


def _messages(problems: list[Problem]) -> list[str]:
    return [p.message for p in problems]


# ---------------- 解析 ----------------

def test_parse_valid_block():
    text = "---\ntype: origin\nmethod: manual\n---\n# 正文\n"
    data, problems = parse_frontmatter(text)
    assert problems == []
    assert data == {"type": "origin", "method": "manual"}


def test_parse_allows_bom_and_trailing_spaces():
    text = "\ufeff---  \ntype: origin\n---  \n正文"
    data, problems = parse_frontmatter(text)
    assert problems == []
    assert data == {"type": "origin"}


def test_parse_missing_opening():
    data, problems = parse_frontmatter("# 直接是正文\n")
    assert data is None
    assert "缺少被 --- 包裹的 Frontmatter" in problems[0].message


def test_parse_unclosed():
    data, problems = parse_frontmatter("---\ntype: origin\n# 没有结束行\n")
    assert data is None
    assert "缺少结束的 --- 行" in problems[0].message


def test_parse_invalid_yaml():
    data, problems = parse_frontmatter("---\na: [unclosed\n---\n")
    assert data is None
    assert "不是合法 YAML" in problems[0].message


def test_parse_not_mapping():
    data, problems = parse_frontmatter("---\n- a\n- b\n---\n")
    assert data is None
    assert "键值表" in problems[0].message


def test_parse_empty_block_becomes_empty_dict():
    data, problems = parse_frontmatter("---\n---\n正文\n")
    assert data == {}
    assert problems == []


# ---------------- 字段：必需与类型 ----------------

def test_short_diary_healthy_without_title():
    assert check_frontmatter(_base(), is_short=True) == []


def test_standard_diary_requires_title():
    problems = check_frontmatter(_base(), is_short=False)
    assert any(p.key == "title" and "缺少必需字段" in p.message for p in problems)


def test_standard_diary_healthy_with_title():
    assert check_frontmatter(_base(title="回望那天"), is_short=False) == []


def test_short_diary_must_not_have_title():
    problems = check_frontmatter(_base(title="多余标题"), is_short=True)
    assert any(p.key == "title" and "不应有" in p.message for p in problems)


@pytest.mark.parametrize("key", ["type", "method", "date"])
def test_missing_required_common_field(key):
    data = _base()
    del data[key]
    assert any(p.key == key and "缺少必需字段" in p.message
               for p in check_frontmatter(data, is_short=True))


@pytest.mark.parametrize("key", ["title", "type", "method", "date"])
def test_string_fields_reject_non_string(key):
    data = _base(title="标题")
    data[key] = 123
    assert any(p.key == key and "应为字符串" in p.message
               for p in check_frontmatter(data, is_short=False))


def test_wip_must_be_bool():
    problems = check_frontmatter(_base(wip="yes"), is_short=True)
    assert any(p.key == "wip" and "应为布尔" in p.message for p in problems)


# ---------------- 字段：可选值 ----------------

@pytest.mark.parametrize("value", ["origin", "derivation"])
def test_type_allowed(value):
    assert not any(p.key == "type" for p in check_frontmatter(_base(type=value), is_short=True))


@pytest.mark.parametrize("value", ["manual", "ocr-revised", "asr-revised"])
def test_method_allowed(value):
    assert not any(p.key == "method" for p in
                   check_frontmatter(_base(method=value), is_short=True))


def test_enum_value_out_of_range():
    problems = check_frontmatter(_base(type="随笔"), is_short=True)
    assert any(p.key == "type" and "不在可选值内" in p.message for p in problems)
    problems = check_frontmatter(_base(method="手写"), is_short=True)
    assert any(p.key == "method" and "不在可选值内" in p.message for p in problems)


def test_unexpected_field():
    problems = check_frontmatter(_base(author="我"), is_short=True)
    assert any("未预期的字段 'author'" in p.message for p in problems)


# ---------------- date ----------------

def test_date_uses_time_number_rules():
    problems = check_frontmatter(_base(date="261120Tue"), is_short=True)
    assert any(p.key == "date" and "2026-11-20 是 Fri" in p.message for p in problems)


def test_date_must_be_string():
    # YAML 里 261220 会被解析成 int
    problems = check_frontmatter(_base(date=261220), is_short=True)
    assert any(p.key == "date" and "应为字符串" in p.message for p in problems)


# ---------------- wip ----------------

@pytest.mark.parametrize("value", [True])
def test_wip_true_ok(value):
    assert not any(p.key == "wip" for p in
                   check_frontmatter(_base(wip=value), is_short=True))


def test_wip_false_is_rejected():
    problems = check_frontmatter(_base(wip=False), is_short=True)
    assert any(p.key == "wip" and "true / yes" in p.message for p in problems)


def test_wip_absent_is_fine():
    assert check_frontmatter(_base(), is_short=True) == []


# ---------------- ocr / asr 中间态 ----------------

@pytest.mark.parametrize("method,reason", [
    ("ocr", "图像文字识别"),
    ("asr", "语音识别"),
])
def test_unreviewed_method_is_reported(method, reason):
    problems = check_frontmatter(_base(method=method), is_short=True)
    hit = [p for p in problems if p.key == "method"]
    assert len(hit) == 1
    assert "不是预期" in hit[0].message
    assert reason in hit[0].message
    # 同时不能把它误报成「不在可选值内」
    assert not any("不在可选值内" in p.message for p in problems)


# ---------------- inspect_diary 端到端 ----------------

def _write(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def test_inspect_reads_yaml_booleans(tmp_path: Path):
    """PyYAML 把 yes/no 解析成 bool，正好对上需求口径。"""
    p = tmp_path / "261220Sun.md"
    _write(p, "---\ntype: origin\nmethod: manual\ndate: 261220Sun\nwip: yes\n---\n")
    assert inspect_diary(p, is_short=True) == []
    _write(p, "---\ntype: origin\nmethod: manual\ndate: 261220Sun\nwip: no\n---\n")
    assert any("true / yes" in p.message for p in inspect_diary(p, is_short=True))


def test_inspect_reports_missing_block(tmp_path: Path):
    p = tmp_path / "261220Sun.md"
    _write(p, "# 没有 frontmatter\n")
    assert any("缺少被 --- 包裹的 Frontmatter" in m
               for m in _messages(inspect_diary(p, is_short=True)))


def test_inspect_unreadable_is_a_problem(tmp_path: Path):
    p = tmp_path / "missing.md"
    msgs = _messages(inspect_diary(p, is_short=True))
    assert any("无法读取文件" in m for m in msgs)
