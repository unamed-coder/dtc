# md2html

把 Markdown 转成 HTML 的命令行小工具，基于 [mistune](https://mistune.lepture.com/) 解析、[typer](https://typer.tiangolo.com/) 做 CLI。

当前状态：单条 `convert` 命令，支持单文件 / 目录 / stdin 三种输入，GFM 与常用扩展语法默认全开。

## 安装

```bash
uv sync
```

运行期依赖只有 `mistune`、`typer`、`rich` 三个。代码高亮与公式、图表一样交给浏览器端库，不引入 Python 侧高亮依赖。

## 用法

```bash
# 文件 -> stdout（默认只输出 HTML 片段）
uv run md2html convert examples/sample.md

# stdin -> 文件
cat examples/sample.md | uv run md2html convert - -o out.html

# 输出完整 HTML5 页面
uv run md2html convert examples/sample.md --full --title "我的文档"

# 换代码高亮主题，或关掉高亮（代码块只留等宽排版）
uv run md2html convert examples/sample.md --full --highlight monokai -o out.html
uv run md2html convert examples/sample.md --full --highlight none -o out.html

# 套用外部样式表（可重复传，按序排在内置样式之后）
# --style 与 --style-sheets 等价，都只接受路径或 URL，不认主题名
uv run md2html convert examples/sample.md --full \
  --style-sheets my-theme.css -o out.html

# 目录 -> 输出目录（非递归转顶层 .md，同名 .html，带进度条）
uv run md2html convert docs/ -o site/

# -o 省略则写回输入目录本身
uv run md2html convert docs/

# 目录模式同样支持 --full / --style / --no-progress
uv run md2html convert docs/ -o site/ --full --no-progress

# 查看当前启用的扩展语法
uv run md2html plugins
```

### 选项

| 选项 | 说明 |
| --- | --- |
| `-o, --output <file>` | 输出到文件，省略则写 stdout |
| `--full / --fragment` | 完整 HTML5 页面 / 仅片段（默认片段） |
| `--escape-html / --keep-html` | 转义输入里的原始 HTML（默认原样保留） |
| `--hard-wrap` | 单个换行渲染成 `<br>` |
| `--title <text>` | `--full` 模式下的 `<title>`（默认 `Document`） |
| `--highlight <theme\|none>` | 代码高亮主题，默认 `github-dark`；传 `none` 关闭高亮 |
| `--style <path\|url>` | 附加样式表，可重复；接受路径或 URL（本地路径内联，URL 输出 `<link>`），不认主题名 |
| `--style-sheets <file>` | 外部样式表文件，可重复；内容内联进 `<head>` |

`--style` 与 `--style-sheets` 都排在内置样式**之后**，所以可以直接覆盖内置规则与变量，
包括代码高亮主题的底色。两者语义一致，留着两个只为兼容既有用法。

输入位置参数传 `-` 即从标准输入读取。

### 始终启用的扩展

以下能力**没有开关**，每次渲染都生效：

| 扩展 | 行为 |
| --- | --- |
| GFM | 表格、任务列表、脚注、删除线 |
| Obsidian Callout | `> [!note]` 提示块，渲染成 Obsidian 同构的 `.callout`，附带配套 CSS |
| Mermaid | ` ```mermaid ` 代码块转成 `<pre class="mermaid">`，由前端 mermaid.js 画图 |
| KaTeX | `$...$` / `$$...$$` 标记为 `.math`，由前端 katex.js 逐节点排版 |
| 代码高亮 | 带语种的代码块交给浏览器端 highlight.js 着色，主题由 `--highlight` 选 |

产物**总是注入** KaTeX / Mermaid / highlight.js 的 CDN 资源与引导脚本，保证「存成 `.html` 双击即渲染」。
代价是：把片段嵌进已有这些库的宿主页面时会重复加载——这是有意取舍。

### 样式边界

默认产物里，除代码块外**一切都是浏览器裸样式**：行内 `code`、标题、段落、表格、列表都没有内置规则，
字体与配色来自浏览器默认。要排版请自己给 `--style` / `--style-sheets`。

代码块是唯一例外，它有两样内置的东西：

- **基线排版**（等宽字体、换行、内边距），来自 `plugins/highlight.css`。它刻意不写底色与字色，
  那两样由所选高亮主题的 `.hljs` 规则给；`--highlight none` 时代码块就是透明底的等宽纯文本。
- **着色**，由 highlight.js 在浏览器里完成，颜色来自 CDN 主题表。

只认「显式指定了语种」的代码块：裸 ` ``` ` 与缩进代码块不会着色。这是刻意行为——
highlight.js 在拿不到语种时会自动猜，而短样本上猜出来的结果不可靠，染错色比没颜色更糟。

**离线打开**：断网时 CDN 资源加载不到，代码块退成等宽纯文本、公式与图表保持原文，排版与内容仍可读。
需要离线也有颜色，得自行把 highlight.js 与主题表内联进产物（`--style` 指向本地文件可内联 CSS，
但 JS 目前只走 CDN）。

## 项目结构

```
src/md2html/
├── __init__.py     # 包入口，导出 convert / app
├── __main__.py     # python -m md2html 入口
├── _version.py     # 版本号（独立模块，避免与 cli 循环导入）
├── cli.py          # typer 命令定义，只负责 IO 与参数解析
├── batch.py        # 目录批量转换：遍历、命名、失败隔离、原子写出（由 convert 分流调用）
├── progress.py     # 进度条（stderr）；非终端自动降级为逐行日志
├── logging.py      # 告警与日志分级
├── assets.py       # CDN 地址、<head> 资源拼装、三方库的引导脚本
├── constants.py    # 作用域类名等跨模块常量
├── core.py         # mistune 封装，纯函数，不认识 CLI
└── plugins/        # 自研扩展：callout / mermaid / math，及各自家 CSS
tests/
├── test_core.py             # 转换逻辑单元测试
├── test_cli.py              # CLI 冒烟测试（CliRunner）
├── test_batch.py            # 目录转换：命名、非递归、失败隔离、退出码
├── test_assets.py           # 资源注入与引导脚本
├── test_extensions.py       # 扩展语法：callout / mermaid / math
├── test_highlight_bootstrap.py  # 高亮引导脚本：只认显式语种、JS 引号不冲突
└── test_logging.py          # 告警与日志分级
examples/sample.md  # 演示用样例
```

分层原则：`core` 不依赖 `cli`，所以换界面（比如以后加 HTTP 服务）不用动转换逻辑。
`batch` 同样只依赖 `core`，目录模式与单文件模式共用同一套渲染。
着色发生在浏览器里，Python 侧不认识任何一门语言的语法。
同一种子命令、同一组选项，`convert` 按输入路径的类型自动分流，没有单独的目录子命令：

| 输入 | 模式 | `-o` 的含义 | 省略 `-o` 时 |
|---|---|---|---|
| `.md` 文件 | 单文件 | 输出文件 | 产物写到标准输出 |
| 目录 | 批量 | 输出目录 | 写回输入目录 |
| `-` | 标准输入 | 输出文件 | 产物写到标准输出 |

目录模式行为约定：只处理顶层 `*.md` / `*.markdown`；子目录与其他文件跳过并汇总；
单个文件失败不影响同批，且失败文件不留 `.html`；全部成功退出 0，有失败退出 1，参数错误退出 2。

## 测试

```bash
uv run pytest
```

## 已知边界

- 不生成目录、不拷贝静态资源（目录模式里的图片等引用不会被搬到输出目录）
- 代码高亮依赖 CDN，离线产物无颜色；JS 无法内联，只能自行改源码换成自托管地址
- 除了代码块，不提供任何内置排版样式
- 原始 HTML 默认原样透出（等价于「输入可信」假设）；处理不可信输入时请加 `--escape-html`
- 未测 CommonMark 一致性套件，仅覆盖常用语法
