"""dtc · diary toolchain —— 把 Markdown 笔记仓库发布成静态 HTML 站点。

既是命令行工具（``dtc build``），也可当库用：``convert()`` 把一段
Markdown 变成完整 HTML 页面，``RenderOptions`` 承载全部渲染开关。
仓库级配置见 ``config.load_config``。
"""

from ._version import __version__
from .cli import app
from .config import Config, ConfigError, find_config, load_config
from .core import (
    DEFAULT_DOC_TITLE,
    DEFAULT_PLUGINS,
    DEFAULT_THEME,
    RenderOptions,
    convert,
    wrap_document,
)

__all__ = [
    "app",
    "convert",
    "wrap_document",
    "RenderOptions",
    "DEFAULT_PLUGINS",
    "DEFAULT_DOC_TITLE",
    "DEFAULT_THEME",
    "Config",
    "ConfigError",
    "find_config",
    "load_config",
    "__version__",
]


def main() -> None:
    """控制台脚本入口。"""
    app()
