"""ignore 规则的匹配语义与端到端排除。

只支持两种写法：目录名（``draft/``）与文件名（``draft.md``），
没有通配符。重点覆盖三类最容易写错又最难察觉的地方：

1. 「任意层级」到底指哪一段（前导 / 才是锚定根）；
2. 「忽略目录」必须整棵剪枝——目录里的文件不能因为没写规则而被漏进来；
3. 取反规则与目录剪枝的先后关系。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dtc.batch import plan_targets
from dtc.config import load_config
from dtc.ignore import (
    IgnoreError,
    compile_pattern,
    compile_patterns,
    matches,
)


def _c(raw: str):
    return compile_pattern(raw)


def _hit(patterns, rel: str, *, is_dir: bool = False):
    return matches(patterns, Path(rel), is_dir=is_dir)


# ---------------- 基本形态：目录名 / 文件名 ----------------

def test_dir_pattern_matches_any_depth_but_only_dirs():
    """末尾 / = 只匹配目录；不带前导 / 时任意层级同名都算。"""
    p = (_c("drafts/"),)
    assert _hit(p, "drafts", is_dir=True) is True
    assert _hit(p, "a/drafts", is_dir=True) is True
    assert _hit(p, "a/b/drafts", is_dir=True) is True
    assert _hit(p, "drafts", is_dir=False) is None      # 同名文件不受影响
    assert _hit(p, "a/drafts.md", is_dir=False) is None


def test_file_pattern_matches_files_and_dirs_of_that_name():
    """文件名规则不限类型：同名的文件和目录都被忽略。"""
    p = (_c("draft.md"),)
    assert _hit(p, "draft.md") is True
    assert _hit(p, "notes/draft.md") is True
    assert _hit(p, "a/b/draft.md") is True
    assert _hit(p, "draft.md", is_dir=True) is True     # 同名子目录也挡掉
    assert _hit(p, "draft.mdx") is None
    assert _hit(p, "xdraft.md") is None
    assert _hit(p, "notes/other.md") is None


def test_leading_slash_anchors_to_root():
    """前导 / 只比根下那一段，子目录里的同名文件不受影响。"""
    p = (_c("/README.md"),)
    assert _hit(p, "README.md") is True
    assert _hit(p, "notes/README.md") is None
    assert _hit(p, "a/b/README.md") is None

    d = (_c("/private/"),)
    assert _hit(d, "private", is_dir=True) is True
    assert _hit(d, "notes/private", is_dir=True) is None


def test_match_is_case_sensitive():
    """不做大小写折叠：Draft.md 与 draft.md 是两个名字。"""
    p = (_c("draft.md"),)
    assert _hit(p, "Draft.md") is None
    assert _hit(p, "DRAFT.MD") is None


# ---------------- 没有通配符：一律字面量 ----------------

def test_globs_are_literal_not_patterns():
    """* ? ** 都是普通字符，只对真正叫这个名字的文件生效。"""
    star = (_c("*.md"),)
    assert _hit(star, "*.md") is True
    assert _hit(star, "notes/*.md") is True
    assert _hit(star, "a.md") is None
    assert _hit(star, "notes/a.md") is None

    q = (_c("?.md"),)
    assert _hit(q, "?.md") is True
    assert _hit(q, "a.md") is None
    assert _hit(q, "ab/c.md") is None

    ss = (_c("a**b.md"),)
    assert _hit(ss, "a**b.md") is True
    assert _hit(ss, "a__b.md") is None


def test_bracket_and_dot_are_literal():
    """[abc] 不认字符类；. 也不是正则元字符。"""
    br = (_c("[abc].md"),)
    assert _hit(br, "[abc].md") is True
    assert _hit(br, "a.md") is None

    dot = (_c("a.md"),)
    assert _hit(dot, "a.md") is True
    assert _hit(dot, "aXmd") is None


def test_path_patterns_are_rejected():
    """含 / 的旧写法直接报错，并说明怎么改。"""
    for bad in ("notes/*.md", "notes/private/", "a/b.md", "**/tmp", "node_modules/**"):
        with pytest.raises(IgnoreError) as exc:
            compile_patterns([bad], "dtc.toml 的 ignore")
        assert "不支持" in str(exc.value)
        assert bad in str(exc.value)


# ---------------- 取反与顺序 ----------------

def test_negation_revives_file():
    p = (_c("b.draft.md"), _c("!keep.md"))
    assert _hit(p, "notes/b.draft.md") is True
    assert _hit(p, "keep.md") is False
    assert _hit(p, "notes/keep.md") is False


def test_last_match_wins():
    """顺序反了就不生效。"""
    assert _hit((_c("!keep.md"), _c("keep.md")), "keep.md") is True
    assert _hit((_c("keep.md"), _c("!keep.md")), "keep.md") is False


def test_no_match_returns_none():
    assert _hit((_c("drafts/"),), "notes/a.md") is None


# ---------------- 注释、转义与报错 ----------------

def test_comments_are_skipped(tmp_path):
    # 用 raw string：磁盘上的内容就是下面看到的字面量，不必心算 TOML 转义层数
    path = tmp_path / "dtc.toml"
    path.write_text(
        # 注意：这里刻意不放 "" 或 "  "——它们现在报错，见下一条用例
        "ignore = [\"# 这是注释\", \"drafts/\", '\\#readme.md']\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert len(cfg.ignore) == 2
    assert _hit(cfg.ignore, "drafts", is_dir=True) is True
    assert _hit(cfg.ignore, "#readme.md") is True


def test_blank_item_is_an_error_not_a_comment(tmp_path):
    """纯空白会被 strip 成 ""，与 "" 同理是笔误，不能被当成注释跳过。"""
    for body in ('ignore = [""]\n', 'ignore = ["   "]\n'):
        path = tmp_path / "dtc.toml"
        path.write_text(body, encoding="utf-8")
        with pytest.raises(Exception) as exc:
            load_config(path)
        assert "空项" in str(exc.value)


def test_bare_hash_is_a_comment(tmp_path):
    """裸 # 开头 = 注释。TOML 数组内不支持行内注释，只能靠这个约定。"""
    path = tmp_path / "dtc.toml"
    path.write_text('ignore = ["#note.md", "real.md"]\n', encoding="utf-8")
    cfg = load_config(path)
    assert len(cfg.ignore) == 1
    assert _hit(cfg.ignore, "real.md") is True
    assert _hit(cfg.ignore, "#note.md") is None


def test_escaped_hash_is_a_literal(tmp_path):
    path = tmp_path / "dtc.toml"
    # TOML 双引号字符串里 \# 是非法转义，字面量 # 必须用单引号字面量字符串
    path.write_text("ignore = ['\\#readme.md']\n", encoding="utf-8")
    cfg = load_config(path)
    assert len(cfg.ignore) == 1
    assert _hit(cfg.ignore, "#readme.md") is True


def test_bad_patterns_are_rejected():
    with pytest.raises(IgnoreError):
        compile_patterns([""], "cfg 的 ignore")
    with pytest.raises(IgnoreError):
        compile_patterns(["   "], "cfg 的 ignore")
    # 这两种在 git 里只是「取消两次取反」「转义」，但在这里几乎必然是笔误，
    # 而后果是规则静默反向或永不命中，所以报错要求写明确
    with pytest.raises(IgnoreError):
        compile_patterns(["!#x.md"], "cfg 的 ignore")
    with pytest.raises(IgnoreError):
        compile_patterns(["!!x.md"], "cfg 的 ignore")
    with pytest.raises(IgnoreError):
        compile_patterns(["a\\"], "cfg 的 ignore")

    with pytest.raises(IgnoreError):
        compile_patterns([123], "cfg 的 ignore")  # type: ignore[list-item]
    with pytest.raises(IgnoreError):
        compile_patterns("drafts/", "cfg 的 ignore")  # type: ignore[arg-type]


def test_double_negation_must_be_escaped():
    """\\! 是字面量 !，取反只生效一次。"""
    pats = compile_patterns(["!\\!important.md"], "t")
    assert pats[0].negated is True
    assert matches(pats, Path("!important.md"), is_dir=False) is False


def test_empty_ignore_is_fine(tmp_path):
    path = tmp_path / "dtc.toml"
    path.write_text('ignore = []\n', encoding="utf-8")
    assert load_config(path).ignore == ()


def test_ignore_defaults_to_empty():
    cfg = load_config(None)
    assert cfg.ignore == ()


# ---------------- 配置接线 ----------------

def test_unknown_field_still_errors_on_ignore_typo(tmp_path):
    """ignor 这类拼错必须被抓到，否则规则整条不生效却毫无提示。"""
    path = tmp_path / "dtc.toml"
    path.write_text('ignor = ["drafts/"]\n', encoding="utf-8")
    with pytest.raises(Exception) as exc:
        load_config(path)
    assert "ignor" in str(exc.value)


# ---------------- 端到端：遍历剪枝 ----------------

def _seed(root: Path) -> None:
    for rel in (
        "README.md",
        "index.md",
        "notes/a.md",
        "notes/b.draft.md",
        "drafts/x.md",
        "drafts/deep/y.md",
        "notes/private/hidden.md",
        "notes/private/keep.md",
    ):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"# {rel}\n", encoding="utf-8")


def test_plan_prunes_ignored_directory_entirely(tmp_path):
    _seed(tmp_path)
    pats = compile_patterns(["drafts/"], "test")
    plan = plan_targets(
        tmp_path, tmp_path / "out", recursive=True, ignore=pats
    )
    names = {p.relative_to(tmp_path).as_posix() for p, _ in plan.pairs}
    assert "drafts/x.md" not in names
    assert "drafts/deep/y.md" not in names      # 深层子项也被剪掉
    assert plan.ignored_dirs == 1               # 只算被剪的目录，deep 未被考察
    assert plan.ignored_dirs == 1               # 与「非递归跳过」skipped_dirs 分计数
    assert plan.skipped_dirs == 0
    assert plan.ignored == 0                    # 剪枝目录里的文件不计入


def test_plan_ignores_files_by_name(tmp_path):
    _seed(tmp_path)
    pats = compile_patterns(["b.draft.md", "/README.md"], "test")
    pairs, _d, _f, ignored = plan_targets(
        tmp_path, tmp_path / "out", recursive=True, ignore=pats
    )
    names = {p.relative_to(tmp_path).as_posix() for p, _ in pairs}
    assert names == {"index.md", "notes/a.md", "drafts/x.md",
                     "drafts/deep/y.md", "notes/private/hidden.md",
                     "notes/private/keep.md"}
    assert ignored == 2


def test_plan_revive_needs_file_pattern_not_dir_pattern(tmp_path):
    """忽略目录本身时取反无效：目录已被整棵剪掉，里面没有机会再判定。"""
    _seed(tmp_path)
    pats = compile_patterns(
        ["private/", "!keep.md"], "test"
    )
    pairs, _, _, _ = plan_targets(
        tmp_path, tmp_path / "out", recursive=True, ignore=pats
    )
    names = {p.relative_to(tmp_path).as_posix() for p, _ in pairs}
    assert "notes/private/keep.md" not in names
    assert "notes/private/hidden.md" not in names

    # 改成只忽略那一个文件，! 才有意义
    pats2 = compile_patterns(["hidden.md", "!hidden.md"], "test")
    pairs2, _, _, _ = plan_targets(
        tmp_path, tmp_path / "out", recursive=True, ignore=pats2
    )
    assert "notes/private/hidden.md" in {
        p.relative_to(tmp_path).as_posix() for p, _ in pairs2
    }


def test_no_ignore_keeps_everything(tmp_path):
    _seed(tmp_path)
    pairs, _d, _f, ignored = plan_targets(
        tmp_path, tmp_path / "out", recursive=True
    )
    assert len(pairs) == 8
    assert ignored == 0


def test_ignore_only_applies_to_markdown(tmp_path):
    """非 .md 本来就不转，不该被算进 ignored 计数。"""
    (tmp_path / "img.png").write_bytes(b"\x89PNG")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "a.md").write_text("# a\n", encoding="utf-8")
    pats = compile_patterns(["img.png"], "test")
    pairs, _d, files, ignored = plan_targets(
        tmp_path, tmp_path / "out", recursive=True, ignore=pats
    )
    assert len(pairs) == 1
    assert ignored == 0 and files == 1


def test_full_config_roundtrip_via_cli(tmp_path):
    """配置文件 → 实际产物，确认 ignore 真的少产出了文件。"""
    from dtc.batch import convert_directory
    from dtc.config import find_config, load_config
    from dtc.core import RenderOptions

    _seed(tmp_path)
    # 用源外的独立目录，让产物树与源树完全分开，便于逐项核对 produced；
    # 输出落在源内现在也是允许的（plan_targets 会自排除），与本用例的
    # ignore 验证无关
    out_dir = tmp_path.parent / (tmp_path.name + "-site")
    (tmp_path / "dtc.toml").write_text(
        # as_posix()：Windows 反斜杠在 TOML 基本字符串里是转义符（\U ...），
        # 正斜杠写法跨平台合法且 Path() 能还原。
        f'output = "{out_dir.as_posix()}"\nrecursive = true\n'
        'ignore = ["drafts/", "b.draft.md"]\n',
        encoding="utf-8",
    )
    cfg = load_config(find_config(tmp_path))
    outcome = convert_directory(
        tmp_path, cfg.output, RenderOptions(title="t"),
        recursive=cfg.recursive, ignore=cfg.ignore,
    )
    produced = {p.name for p in outcome.succeeded}
    assert produced == {"index.html", "README.html", "a.html",
                        "hidden.html", "keep.html"}
    # drafts/ 整棵剪枝，其中 2 个 .md 从未被考察，不计入 ignored（只算逐条判定的）
    assert outcome.ignored == 1
    assert outcome.failed == []
    # 被忽略的目录确实没有在产物侧被创建
    assert not (out_dir / "drafts").exists()
