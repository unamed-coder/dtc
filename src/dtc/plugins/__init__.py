"""自研 mistune 扩展：Obsidian Callout、Mermaid、KaTeX 公式。

每个模块导出一个 ``plugin(md)`` 函数，签名与 mistune 的内置插件一致，
可直接放进 create_markdown(plugins=[...]) 列表。

三者的分工故意不对称：
- callouts 真的改变 HTML 结构（Obsidian 语法 mistune 不认识）
- mermaid 只把围栏代码块的标签换成 <pre class="mermaid">
- math 只保证 $...$ 的内容不被 markdown 语法改写，排版交给前端
"""

from .callout import callout
from .math import math
from .mermaid import mermaid

__all__ = ["callout", "math", "mermaid"]
