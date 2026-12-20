# dtc 示例

这是一段**最小可用**的示例文档，用来演示 CLI 的转换效果。

## 基础语法

段落里可以有 `行内代码`、*斜体*、**加粗**，以及[一个链接](https://example.com)。

- 无序列表项一
- 无序列表项二

1. 有序列表项一
2. 有序列表项二

> 引用块：垂直切片先跑通，再谈宏大架构。

```python
def hello(name: str) -> str:
    return f"hello, {name}"
```

## GFM 扩展

| 功能 | 状态 |
| --- | ---: |
| 表格 | ✅ |
| 任务列表 | ✅ |

- [x] 已完成的事
- [ ] 待办的事

删除线：~~旧方案~~ 新方案。

脚注示例[^note]。

[^note]: 这是脚注内容。

## Obsidian Callout

> [!warning] 注意
> Callout 正文里的 **加粗**、`代码` 和列表都会正常解析：
> - 第一项
> - 第二项

> [!faq]- 点击展开的折叠块
> 折叠内容。

## Mermaid 流程图

```mermaid
graph TD
  A[写 Markdown] --> B{dtc build}
  B --> C[浏览器渲染]
  B -- 出错 --> D[看 stderr]
```

## KaTeX 公式

行内公式 $E = mc^2$，下标 $a_{i+1}$ 不会被 Markdown 吃掉。
金额 $5 和 $10 不是公式。

$$
\int_{-\infty}^{\infty} e^{-x^2}\,dx = \sqrt{\pi}
$$
