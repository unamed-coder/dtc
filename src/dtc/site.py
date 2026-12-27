"""把 build 的产物组织成一个可以直接当静态 HTTP 服务器根目录的文件夹。

设计取舍：
- **只写文件，不开服务器。** 不监听端口、不起线程；用户拿任意静态文件
  服务器（python -m http.server、nginx、GitHub Pages…）指向 ``output`` 即可。
- **资源全部落地。** 原先内联的 <style>/<script> 与 CDN 上的 KaTeX /
  Mermaid / highlight.js 都放进程包随附的 vendor 目录，构建时拷到
  ``output/_dtc/``。构建期不联网，产物也不依赖任何外网地址。
- **引用一律相对页面。** 页面可能落在产物树的任意层级，``asset_base_for``
  按「当前页面 → 资源目录」算相对前缀，服务器根目录被挂到子路径下也不会坏。

``_dtc`` 用下划线开头，避免和源目录里常见的 ``assets/`` 撞名。
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Sequence
from pathlib import Path

from . import assets
from .logging import get_logger

log = get_logger("site")

#: 产物根目录下的静态资源目录名。
ASSET_DIRNAME = "_dtc"

#: 随包分发的前端依赖。构建时整棵拷进 output/_dtc/。
VENDOR_DIR = Path(__file__).resolve().parent / "vendor"

#: 站点模式下由 assets 层生成的三个本地文件。
_STYLE_FILE = "dtc.css"
_BOOTSTRAP_FILE = "bootstrap.js"
_MERMAID_BOOTSTRAP_FILE = "mermaid-bootstrap.mjs"

#: 目录树索引文件名。
INDEX_FILENAME = "index.html"

_URL_RE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.\-]*:)?//")


def _prefix(asset_base: str) -> str:
    return f"{asset_base}/" if asset_base and not asset_base.endswith("/") else asset_base


def asset_base_for(output_root: Path, page: Path) -> str:
    """从「当前页面所在目录」到产物根下 _dtc/ 的相对路径（POSIX 分隔符）。"""
    rel = os.path.relpath(output_root / ASSET_DIRNAME, page.parent)
    return Path(rel).as_posix()


def install_assets(
    output_root: Path,
    highlight_theme: str | None,
    user_styles: Sequence[str] = (),
) -> tuple[str, ...]:
    """在产物根目录装好 _dtc/，返回用户样式的引用列表。

    ``user_styles`` 来自 dtc.toml 的 styles：URL 原样保留为外链，本地 CSS
    拷成 ``user-<序号>.css`` 后返回其文件名（相对 _dtc/）。返回给
    ``site_head`` 拼 <link>，因此站点模式下页面里不再出现内联 <style>。
    """
    dest = output_root / ASSET_DIRNAME
    dest.mkdir(parents=True, exist_ok=True)
    # vendor 是随包分发的只读数据，整棵拷过去；fonts/ 与 themes/ 一并在内。
    # 不用 shutil.copytree：它会对目录调 copystat（chmod/utime），在受限
    # 文件系统上抛 EPERM。站点只需要字节内容一致，自己递归 copyfile 即可。
    for root, _dirs, files in os.walk(VENDOR_DIR):
        rel = Path(root).relative_to(VENDOR_DIR)
        target_dir = dest / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            shutil.copyfile(Path(root) / name, target_dir / name)
    (dest / _STYLE_FILE).write_text(assets.dtc_style_css(), encoding="utf-8")
    js = assets.katex_bootstrap_js()
    if highlight_theme is not None:
        js += assets.highlight_bootstrap_js()
    (dest / _BOOTSTRAP_FILE).write_text(js, encoding="utf-8")
    (dest / _MERMAID_BOOTSTRAP_FILE).write_text(
        assets.mermaid_bootstrap_js("./mermaid.esm.min.mjs"), encoding="utf-8"
    )
    log.debug("站点资源就绪: %s（高亮主题 %s）", dest, highlight_theme)

    refs: list[str] = []
    for i, spec in enumerate(user_styles):
        name = spec.strip()
        if not name:
            continue
        if _URL_RE.match(name):
            refs.append(name)
            continue
        target = f"user-{i}.css"
        shutil.copyfile(Path(name).expanduser(), dest / target)
        refs.append(target)

    return tuple(refs)


def site_head(
    asset_base: str,
    highlight_theme: str | None,
    site_styles: Sequence[str] = (),
) -> str:
    """站点模式的 <head> 资源标签：全是 <link>，没有内联 <style>/<script>。"""
    p = _prefix(asset_base)
    parts = [
        f'<link rel="stylesheet" href="{p}{_STYLE_FILE}">\n',
        f'<link rel="stylesheet" href="{p}katex.min.css">\n',
    ]
    if highlight_theme is not None:
        parts.append(f'<link rel="stylesheet" href="{p}themes/{highlight_theme}.min.css">\n')
    for ref in site_styles:
        href = ref if _URL_RE.match(ref) else p + ref
        parts.append(f'<link rel="stylesheet" href="{href}">\n')
    return "".join(parts)


def site_tail(asset_base: str, highlight_theme: str | None) -> str:
    """站点模式的 </body> 前脚本：全是 <script src>，没有内联脚本正文。

    defer 脚本按文档顺序执行，所以 katex 本体、mhchem 扩展、highlight 本体
    一定先于 bootstrap.js；bootstrap.js 里挂 DOMContentLoaded 监听，此时
    尚未触发，顺序是安全的。
    """
    p = _prefix(asset_base)
    parts = [
        f'<script src="{p}katex.min.js" defer></script>\n',
        # mhchem 是 KaTeX 的 contrib 扩展，必须在 katex.min.js 之后、bootstrap.js
        # 之前加载：它靠 UMD 读全局 katex 注册 \ce / \pu 宏，顺序反了化学式
        # 会退化成红字原文。defer 脚本按文档顺序执行，DOMContentLoaded 尚未触发。
        f'<script src="{p}mhchem.min.js" defer></script>\n',
    ]
    if highlight_theme is not None:
        parts.append(f'<script src="{p}highlight.min.js" defer></script>\n')
    parts.append(f'<script src="{p}{_BOOTSTRAP_FILE}" defer></script>\n')
    parts.append(f'<script type="module" src="{p}{_MERMAID_BOOTSTRAP_FILE}"></script>\n')
    return "".join(parts)


def _tree(paths: Sequence[str]) -> dict:
    """把相对路径列表折成嵌套 dict：目录是 dict，文件是 None。"""
    root: dict = {}
    for rel in paths:
        node = root
        parts = rel.split("/")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = None
    return root


def _render_tree(node: dict, base: str = "") -> str:
    out = ["<ul>"]
    for name in sorted(node):
        child = node[name]
        rel = f"{base}{name}"
        if isinstance(child, dict):
            out.append(f"<li>{_html_escape(name)}/")
            out.append(_render_tree(child, rel + "/"))
            out.append("</li>")
        else:
            out.append(f'<li><a href="{_html_escape(rel, quote=True)}">{_html_escape(name)}</a></li>')
    out.append("</ul>")
    return "\n".join(out)


def _html_escape(text: str, *, quote: bool = False) -> str:
    out = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return out.replace('"', "&quot;") if quote else out


def write_index(output_root: Path, pages: Sequence[Path], title: str = "dtc 构建目录") -> Path:
    """在产物根写一份裸样式的目录树索引，每个页面都是可点的相对超链接。

    「裸样式」= 不带任何 CSS/JS，只有浏览器默认的 ul/li/a 排版。索引只收
    本次构建产出的 .html 页面（加它自己），不把 _dtc/ 里的库文件列进去——
    那是站点运行所需的依赖，不是构建目录树的内容。
    """
    rels = []
    for page in pages:
        rel = os.path.relpath(page, output_root)
        posix = Path(rel).as_posix()
        if posix.startswith(ASSET_DIRNAME + "/") or posix.startswith("."):
            continue
        rels.append(posix)
    if INDEX_FILENAME not in rels:
        rels.append(INDEX_FILENAME)

    path = output_root / INDEX_FILENAME
    path.write_text(
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_html_escape(title)}</title>\n"
        "</head>\n"
        "<body>\n"
        f"<h1>{_html_escape(title)}</h1>\n"
        f"{_render_tree(_tree(rels))}\n"
        "</body>\n"
        "</html>\n",
        encoding="utf-8",
    )
    return path
