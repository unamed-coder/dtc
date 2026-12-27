# dtc · diary toolchain

把 Markdown 笔记仓库**批量发布**成静态 HTML 站点的命令行工具。基于 [mistune](https://mistune.lepture.com/) 解析、[typer](https://typer.tiangolo.com/) 做 CLI。

在笔记仓库里放一份 `dtc.toml`，然后敲一下：

```bash
dtc build
```

## 安装

```bash
uv tool install .          # 装成全局命令，任意目录可用 dtc
uv sync                    # 或者只在项目内用 uv run dtc
```

运行期依赖四个：`mistune`（Markdown 解析）、`typer`（CLI）、`rich`（进度条与彩色控制台输出）、`pyyaml`（`diagnose` 的 Frontmatter 解析）。代码高亮与公式、图表一样交给浏览器端库，不引入 Python 侧高亮依赖。

## 快速开始

```bash
dtc build                    # 批量构建当前目录
dtc build a.md b.md          # 临时转换两篇，产物落到 output/single/
dtc diagnose                 # 日记仓库健康检查（只报告，不改动日记）
dtc diagnose -o reports      # 把体检报告写进 reports/
dtc plugins                  # 查看启用的扩展语法
```

命令行**没有渲染开关**，只剩这些：

| 选项 | 说明 |
| --- | --- |
| `-v, --verbose` | 详细输出，可重复（`-v` = INFO，`-vv` = DEBUG）。与 `-q` 互斥 |
| `-q, --quiet` | 静默：只留错误。同时自动关掉进度条 |
| `-V, --version` | 显示版本号后退出 |
| `--no-progress` | `build` 专属：不显示进度条（适合 CI 日志） |
| `-o, --output` | `diagnose` 专属：报告输出目录 |
| `build` 的 `input` | 一个或多个 Markdown 文档；省略则批量构建当前目录 |
| `diagnose` 的 `input` | 源目录，省略则用当前目录 |

`-v` / `-q` 写在子命令后面同样生效（`dtc build -v`）。

**渲染选项一个都不在命令行上**，全部住在 `dtc.toml`。这是有意的设计：配置描述「这个仓库怎么发布」，命令行只描述「这次在哪儿跑」。

## 配置：dtc.toml

在仓库根放一份。配置文件从当前工作目录起**逐级向上查找**，所以在子目录里敲也会拿到仓库级配置；`build` 指定文件做临时转换时，基准也是当前工作目录，与那些文件放在哪无关。

```toml
output = "site"                 # 省略 = dist
highlight = "github-dark"       # 或 "none" 关闭高亮
styles = ["assets/extra.css", "https://example.com/theme.css"]
escape_html = false
hard_wrap = false
recursive = false
templates = ["templates"]       # 省略即用默认目录
```

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `output` | 字符串 | `dist` | 输出目录，相对**配置文件所在目录**解析 |
| `highlight` | 字符串 | `github-dark` | 高亮主题名，或 `none` / `off` 关闭 |
| `styles` | 字符串数组 | `[]` | 附加样式表，本地路径与 URL 可混写 |
| `escape_html` | 布尔 | `false` | 转义输入里的原始 HTML |
| `hard_wrap` | 布尔 | `false` | 单个换行渲染成 `<br>` |
| `recursive` | 布尔 | `false` | 是否递归处理子目录 |
| `ignore` | 字符串数组 | `[]` | 不转换的目录名 / 文件名，见下 |
| `templates` | 字符串数组 | `["templates"]` | 模板搜索目录，相对**配置文件所在目录**解析；按数组顺序查找，见 [模板](#模板templates) |

**没有配置文件不是错误**：找不到就用上表的默认值，`dist/` 落地，一个裸 Markdown 仓库直接能跑。

三条解析规则值得知道：

- **`styles` 里的相对路径相对配置文件解析，不是相对当前目录。** 所以在仓库任何子目录调用，都指向同一份 CSS。批量模式把本地文件拷进 `_dtc/` 再输出 `<link>`，临时模式仍内联进 `<head>`；URL 一律输出 `<link>`。
- **`output` 相对配置文件所在目录。** 默认 `dist` 与源目录同级。
- **Windows 上写绝对路径要用正斜杠或单引号。** TOML 基本字符串（双引号）
  里 `\` 是转义符，`output = "C:\site"` 会报 `Invalid hex value`；写成
  `output = "C:/site"` 或字面字符串 `output = 'C:\site'` 即可。
- **`templates` 相对配置文件所在目录**，写多个就按顺序查找；目录不存在不算错误（裸仓库不必先建空文件夹），但存在却不是目录或不可读会在开写前报错退出 2。带 `..` 的路径先折成规范路径。
- **未知字段、类型错误、主题名拼错一律报错退出 2**（`diagnose_exclude` 是唯一例外：它由 `diagnose` 自己读，`build` 只放行不解析），不静默忽略。配置里写错字段名却按默认值安静跑完，产物看着正常但样式全不对，是最难查的一类问题。报错会给出合法字段清单，拼错名字还会提示「是不是想写 output」。

```bash
$ dtc build
error: 配置有误 —— /repo/dtc.toml 的 highlight 值是未知主题 'dracula'
  可用主题：agate, atom-one-dark, atom-one-light, github, github-dark, github-dark-dimmed, monokai, nord, obsidian, tokyo-night-dark, tokyo-night-light, vs2015
  关闭高亮：highlight = "none"
```

### 忽略规则 `ignore`

只认两种写法，**没有通配符**：

```toml
ignore = [
  "private/",        # 目录：任意层级里叫 private 的目录，整棵不转换
  "draft.md",        # 文件：任意层级里叫 draft.md 的文件（同名目录也挡）
  "/README.md",      # 前导 / = 只匹配仓库根下那一段
  "!keep.md",        # 取反：把前面规则排除掉的救回来
  "# 注释",          # 裸 # 开头 = 注释，方便分组
]
```

- **`* ? **` 都是字面量。** 写 `"*.md"` 只会忽略一个真叫 `*.md` 的文件，不会匹配 `a.md`。要按后缀批量排除，只能逐个列名。
- **含 `/` 的规则直接报错**（如 `"notes/private/"`、`"**/tmp"`），不会当成字面量静默生效——那样你以为排除了，实际没有。想限定根下就写 `"/private/"`。
- **大小写敏感**：`Draft.md` 不会忽略 `draft.md`。
- **目录整棵剪掉**：`private/` 被忽略后，里面的文件不会被 `!` 救回（目录压根没被遍历）。想保留个别文件，就别忽略整个目录，改成忽略那几个文件名。
- **被忽略目录里的文件不计入「N 个被 ignore 规则排除的 .md」**，它们从未被考察过；这个数只统计逐个判定过的文件。
- 字面量 `#` 或 `!` 开头的文件名要转义，且 TOML 双引号字符串不认 `\#`，所以用单引号：`'\#readme.md'`。空串 `""` 和 `!!` 都会报错，不会静默变成一条无效规则。

`highlight` 的合法值就是上面那 12 个名字（大小写不敏感），加 `none` / `off` / `false` / `no` / `""` 表示关闭。名字经过校验是有原因的：拼错的主题会被原样拼成 CDN 地址，服务器返回 404，页面不报错也不抛异常，只是代码块安静地没有颜色——这种「半对的产物」很难发现。

## 行为约定

- **两条路径，都不从标准输入读**：省略 `input` 时批量构建当前目录；显式给出一个或多个 Markdown 文档时做临时转换（见下节）。给目录当 `input` 是用法错误。
- **产物恒为完整 HTML5 页面**，没有片段模式。批量模式生成可当服务器根目录的静态站点（见 [静态站点目录](#静态站点目录批量模式)），`<title>` 取源目录名；临时模式下每篇取自己的文件名（不含后缀），标签页能分辨得开。
- **模板在最前、wiki 在最后**：正文依次经过「剥 Frontmatter → 展开模板 → 改写 `[[...]]` → mistune 解析」。组件产出的仍是 Markdown（含嵌套组件与 wiki 链接），所以整体会再解析一遍；见 [模板](#模板templates)。
- **开头的 YAML Frontmatter 在渲染时被整块忽略**，只发布它之后的正文。字段是否合法由 `dtc diagnose` 校验（见 [Frontmatter 检查](#frontmatter-检查)），两者互不影响：元数据不进产物，正文里的 `---` 水平线照常渲染。缺少结束 `---` 的畸形块不算 Frontmatter，会原样渲染，由 diagnose 报错。
- 批量模式非递归时（默认）只处理顶层 `*.md` / `*.markdown`，子目录与其他文件跳过并在末尾汇总数量。
- 单个文件失败不影响同批，失败文件不留 `.html`。
- **退出码**：全部成功 `0`，有文件转换失败 `1`，参数或配置错误 `2`。CI 靠这个感知失败。
- `output` 落在源目录之内**是允许的**，递归模式下也不会把刚产出的 HTML 扫回来：本次要转的源文件清单在任何写入之前就算好，且会按规范化后的路径把输出目录自身整棵排除（含上一次的陈旧产物）。把服务器根目录放在仓库里（`output = "site"`）是正常用法。写 `output = "../site"` 这类带 `..` 的路径会先折成规范路径再使用。

## 临时转换：`build <文件...>`

只想看某几篇转成什么样，不想动整个站点时，把它们直接点名给 `build`：

```bash
dtc build a.md notes/b.md      # 产物：dist/single/a.html、dist/single/b.html
dtc build --no-progress *.md   # 也接受 .markdown
```

- **落点固定在配置 `output` 下的 `single/` 子目录**。配了 `output = "site"` 就是 `site/single/`，不会写进 `output` 顶层，也不碰已有批量产物。
- **配置基准是当前工作目录**，从它逐级向上找 `dtc.toml`；与输入文件放在哪个目录无关。高亮主题、`styles`、`escape_html`、`hard_wrap` 等渲染开关照常生效，Frontmatter 照常被剥掉。
- **不套用 `ignore`，也不做目录遍历、不保留相对目录结构**：显式点名的文件就是这次要转的全部内容，`ignore` 只管批量发布什么。
- **目标名按各文件的 stem 平铺**（`x.md` → `single/x.html`）。因此 `a/x.md` 与 `b/x.md`、`x.md` 与 `x.markdown` 会撞名：**开写前先预估，一旦有冲突就整批拒绝**、退出码 2，磁盘上不留任何改动，报错里列出冲突组。
- 给目录、给非 Markdown 文件、给不存在的路径都按用法错误退出 2；坏 UTF-8 之类的读取失败则按「这个文件没做成」计入失败、退出 1，同批其他文件照常产出。

## 静态站点目录（批量模式）

`dtc build` 省略 `input` 时，生成的 `output` 就是**一个可以直接当静态 HTTP 服务器根目录的文件夹**：

```bash
dtc build
python -m http.server -d dist 8000     # 服务器由你自己开，dtc 不监听端口
```

```text
dist/                       # 服务器根目录
├── index.html              # 裸样式的构建目录树，每个页面都是超链接
├── a.html
├── notes/
│   └── b.html
└── _dtc/                   # 站点运行所需的全部资源
    ├── dtc.css             # 自带的 Callout / 代码块基线 / Mermaid 宿主样式
    ├── katex.min.css · katex.min.js · mhchem.min.js · fonts/
    ├── mermaid.esm.min.mjs · chunks/mermaid.esm.min/*.mjs  # ESM 入口 + 103 个分片
    ├── highlight.min.js · themes/<主题>.min.css
    ├── bootstrap.js · mermaid-bootstrap.mjs
    └── user-0.css …        # styles 里点名的本地 CSS
```

- **JS/CSS 不再内联**：页面里只有 `<link>` 与 `<script src>`，指向 `_dtc/` 下的文件；资源相对当前页面解析（子目录里的页面用 `../_dtc/`），服务器被挂到子路径下也不会坏。
- **前端依赖全部落地**：KaTeX（含字体与 mhchem 化学式扩展）、Mermaid、highlight.js 与全部高亮主题随包分发，构建时拷进 `_dtc/`。构建期不联网，产物也不含任何 CDN 地址。Mermaid 的 ESM 入口靠 `./chunks/mermaid.esm.min/*.mjs` 懒加载各类图，这 103 个分片必须一并存在——只拷入口的话浏览器会拿到 404 回退的 `index.html`，按 `text/html` 拦下整个模块，表现为「Mermaid 全部 not found」。
- **`index.html` 是目录树索引**：不带任何 CSS/JS 的裸 HTML，`<ul>/<li>/<a>` 由浏览器默认排版，列出本次构建产出的全部页面（含子目录），点开即可跳转。资源目录 `_dtc/` 不混进内容树里。空输入时不建目录、也不写索引，沿用「nothing to convert」的既有承诺。
- **`styles` 的变化**：本地 CSS 拷成 `_dtc/user-*.css` 再引用，URL 仍是外链；顺序排在内置样式之后，照样能覆盖变量。
- **只生成内容，不开设服务器**：不监听端口、不起后台进程，也没有运行时代码。用任意静态文件服务器把根目录指向 `output` 即可。
- 源目录里**不要有 `index.md`**：它会转出 `index.html`，随后被目录树索引覆盖。

### `[[...]]` 站内链接

批量模式会把 Markdown 里不带 `protocol://` 的 `[[...]]` 解析成站内相对超链接：

| 写法 | 结果 |
| --- | --- |
| `[[b]]` | 按构建树找到 `b.md` 的产物，算出相对当前页面的 `b.html`（在子目录里则是 `../b.html`） |
| `[[notes/c]]` | 支持带路径、`notes/c.md`、`#锚点`、`[[目标\|别名]]` |
| `[[https://example.com\|外链]]` | 带协议的按外部 URL 原样链接，不做站内解析 |
| `[[nope]]` | 目标不在构建树里：记一条 WARNING，仍给出 `nope.html` 相对链接（浏览器里表现为 404），不静默丢内容 |

解析依据是**本次真正会产出的页面集合**：被 `ignore` 排除、或根本不存在的目标不会假装存在。围栏代码块、缩进代码块与行内 `` ` `` 里的 `[[]]` 一律不改写。临时模式与库调用 `convert()` 不处理 `[[]]`，保持内联单文件的旧行为。

## 模板：`templates/`

想复用文本、组件和提示块时，在仓库根、`dtc.toml` 旁边放一个 **`templates/`** 目录（不带下划线，跟日记内容平级），写 `.j2` 文件：

```text
E:\diary\
├── dtc.toml
├── templates/          # 模板根目录
│   ├── ui.j2           # 组件（macro）
│   ├── partials/
│   │   └── header.j2   # include 可带路径
│   └── prompts.j2
├── 13/ · 14/ …         # 日记正文
└── site/               # 产物（服务器根目录）
```

模板**只在构建期被读取**：不拷进 `_dtc/`、不进产物目录树、不增产物体积，也不开任何服务。模板目录会被遍历整棵剪掉，所以里面就算放 `.md` 片段也不会被当日记发布；`diagnose` 同样豁免根目录的 `templates`。换目录名时写 `templates = ["shared/components"]`，并记得在 `diagnose_exclude` 里排除它。

### 写法

用 MiniJinja 语法，但定界符加了一层 `tpl` 前缀，避免跟公式 `$...$`、围栏块、`[[...]]` 和正文里的 `{{ 普通花括号 }}` 抢字符：

| 用途 | 写法 |
| --- | --- |
| 求值 | `{{tpl: page.title }}` |
| 语句 | `{%tpl import "ui.j2" as ui %}` |
| 注释 | `{#tpl 这条不输出 #}` |

`templates/ui.j2`：

```jinja
{%tpl macro note(title, tone="tip", items=[], opts={}) %}
> [!{{tpl: tone }}] {{tpl: title }}
{%tpl for it in items %}> - {{tpl: it }}
{%tpl endfor %}
{%tpl if caller is defined %}> {{tpl: caller() }}{%tpl endif %}
{%tpl endmacro %}
```

日记里：

```markdown
{%tpl import "ui.j2" as ui %}
{%tpl include "partials/header.j2" %}

{%tpl call ui.note("外层", "warning", ["a", "b", "c"], {"k": 1}) %}
里面 **照常是 Markdown**，也能写 [[b]]，还能再嵌一层
{%tpl call ui.note("内层") %}第三层 + $x^2${%tpl endcall %}
{%tpl endcall %}
```

- **位置传参** `"外层"`、**关键字传参** `tone="warning"`、**默认参数** `tone="tip"` 都走 macro 签名。
- **不限数量传参**用集合参数 `items=[]` / `opts={}`：MiniJinja 是受限执行引擎，没有语法级 `varargs` / `*args`，真写 `*rest` 会当场语法错。列表和表想装多少项装多少项。
- **嵌套**是原生能力：`{%tpl call %}` + `caller()` 做块级组件（提示/卡片），macro 之间可互调，`include` / `import` 可以再带别的模板，层数不限。
- `strict` 未定义变量：拼错名字当场报错，不静默变空串。

### 上下文

模板能拿到本次构建的页面信息，全部是普通数据（dict / list / 字符串），不是 Python 对象：

```jinja
{{tpl: page.title }} · {{tpl: page.asset_base }} · {{tpl: page.root }}
{%tpl for p in site.pages %}[{{tpl: p.title }}]({{tpl: p.href }}){%tpl endfor %}
```

`site.pages` 里的 `href` 与 `page.root` 都已经按**当前页面所在目录**算好相对路径，跟 `[[...]]` 的口径一致；`page.title` 就是该页 `<title>`（批量模式取源目录名，临时模式取文件名），`page.src` / `page.out` 是相对仓库根的路径。MiniJinja 不提供任意 Python 属性访问，所以别指望在模板里调 `Path` 的方法；真要 Python 侧能力得另行注册函数。

### 出错怎么办

- 模板目录存在却不是目录、或不可读：配置错误，**退出 2**，开写前就拦下，不留半截产物。
- 某篇文档里的模板语法错、变量未定义、`include` 找不到：算**这一篇转换失败**，按惯例隔离，退出 1，同批其它文件照常产出、失败文件不留 `.html`。报错带引擎的种类、模板名与行列号，例如 `模板展开失败 [UndefinedError] <string>:2`。
- `include` 互相递归由渲染指令数上限兜住，不会无限跑下去。

三种调用路径都支持模板：批量站点模式、`build <文件...>` 临时模式、以及直接调 `dtc.core.convert()` 时给 `RenderOptions(template_renderer=...)`。

## 样式边界

默认产物里，除代码块外**一切都是浏览器裸样式**：行内 `code`、标题、段落、表格、列表都没有内置规则，字体与配色来自浏览器默认。要排版请自己在 `styles` 里给 CSS。

代码块是唯一例外，它有两样内置的东西：

- **基线排版**（等宽字体、换行、内边距），来自 `plugins/highlight.css`。它刻意不写底色与字色，那两样由所选高亮主题的 `.hljs` 规则给；`highlight = "none"` 时代码块就是透明底的等宽纯文本。
- **着色**，由 highlight.js 在浏览器里完成，主题样式表来自随包分发的 `_dtc/themes/`。

只认「显式指定了语种」的代码块：裸 ` ``` ` 与缩进代码块不会着色。这是刻意行为——highlight.js 在拿不到语种时会自动猜，短样本上猜得极不可靠，染错色比没颜色更糟，读者会以为那些被染色的词真有语法含义。

**离线打开**：批量模式的产物自带全部前端资源（见下节），断网也能着色与排版；临时模式仍是内联 + CDN 的单文件页面，断网时代码块退成等宽纯文本、公式与图表保持原文。

## 始终启用的扩展

以下能力**没有开关**，每次渲染都生效：

| 扩展 | 行为 |
| --- | --- |
| GFM | 表格、任务列表、脚注、删除线 |
| Obsidian Callout | `> [!note]` 提示块，渲染成 Obsidian 同构的 `.callout`，CSS 随包内联 |
| Mermaid | ` ```mermaid ` 代码块转成 `<div class="mermaid">`，由前端 mermaid.js 画图 |
| KaTeX | `$...$` / `$$...$$` 标记为 `.math`，由前端 katex.js 逐节点排版；附带 mhchem 扩展，支持 `\ce{H2O}`、`\pu{123 kJ//mol}` 等化学式命令 |
| 代码高亮 | 带语种的代码块交给浏览器端 highlight.js 着色 |

产物**总是带上** KaTeX / Mermaid / highlight.js 的资源与引导脚本：批量模式引用 `_dtc/` 下的本地文件，临时模式与库调用仍内联 + CDN，保证「存成 `.html` 双击即渲染」。

`\ce` 不在 KaTeX 本体里，属于 `contrib/mhchem`：页面按「katex.min.js → mhchem.min.js → bootstrap.js」的顺序加载，扩展靠 UMD 读全局 `katex` 注册宏，之后引导脚本才拿 `katex.render()` 渲染 `.math` 节点。顺序反了或缺一个文件，`\ce` 会变成一段红色原文（引导脚本用 `throwOnError:false`，不报错也不抛异常）。两种模式都补齐了这一环。

> 顺带一个排查要点：KaTeX 渲染成功后，MathML 的 `<annotation>` 里仍保留原 TeX 源码，所以页面文本里能搜到 `\ce{H2O}` 不代表没生效；真正的判据是它有没有被染成 `#cc0000` 红字。

## 健康检查：`dtc diagnose`

对日记仓库做**只读**体检：不转换、不改动日记；除 `-o` 指定的报告外也不写文件。配置文件只读 `diagnose_exclude` 一个键（见下）。发现问题退出码 1（CI 可直接感知），健康则 0。

```bash
dtc diagnose              # 检查当前目录
dtc diagnose notes        # 指定目录
dtc diagnose -o reports   # 额外写一份人类可读的报告到 reports/
```

约定布局（时间号 = `YYMMDDDOW`，如 `261220Sun`，DOW 首字母大写；一录 = 根下两位数字的目录）：

```
13/
  261120Fri/
    A Nice Try - Using Pi Agent.md   # 标准日记：独立标题
  261120Fri.md                      # 短篇日记：时间号当标题
  261122Sun.md
14/
  261219Sat/
    回望那天.md
  261220Sun.md
```

检查项：

1. 根目录下**只有**「录」目录（长度 2 的数字名，含前导零）；
2. 每录直接包含的文件、以及从属文件夹，都符合时间号命名；
3. 标准日记不使用时间号命名（形状像 `261220Sun.md` 就会提醒）；
4. 任何未预期的内容都反馈：多余文件、非 Markdown 文件、嵌套子目录、隐藏条目、符号链接等；
5. 每篇日记开头的 YAML Frontmatter（见下）。

输出里每条问题都带相对路径，可直接照着修：

```
diagnose: 发现 1 处问题（2 录、2 个日期目录、4 篇短篇日记、3 篇标准日记）
  14/261219Sat/261219Sat.md —— 标准日记应使用独立标题，不能用时间号命名
```

几个边界说清楚：

- 根下以 `.` 开头的条目（`.git`、`.gitignore`）与 `dtc.toml` 不算日记内容，不检查；**录内与日期目录内的隐藏条目不豁免**。
- 时间号**格式、日期合法性与周几都要对**：合法周几缩写且首字母大写、月 01–12、日在当月范围内，并且 `DOW` 必须与该日期在公历里的周几吻合。不吻合会直接写出「2026-11-20 是 Fri，不是 Tue」，不用自己翻日历。`YY` 表示 **2000–2099**（`00`→2000，`99`→2099），不按 strptime 的两段映射落到 1969–1999。
- Markdown 后缀沿用 `build` 的判定（`.md` / `.markdown`）。
- 空日期目录不算问题，也不检查「每个日期是否都配了一篇短篇日记」：那是写作习惯，不是结构约束。
- **不校验 Frontmatter 的 `date` 与文件名 / 所在日期目录是否一致**：那是另一层语义，需求里没要求；时间号自身的格式与周几照常校验。

### Frontmatter 检查

每篇日记（短篇与标准）开头都要有被 `---` 包裹的 YAML Frontmatter。用 PyYAML 解析，字段如下：

| key | 类型 | 说明 |
| --- | --- | --- |
| `title` | string | 标准日记必需；**短篇日记不应有** |
| `type` | string | `origin` / `derivation` |
| `method` | string | `manual` / `ocr` / `asr` / `ocr-revised` / `asr-revised` |
| `date` | string | 时间号 `YYMMDDDOW`，按上面的规则校验 |
| `wip` | bool | 唯一可选字段；存在时必须为 `true` / `yes` |

除 `wip` 外都必需；不在可选值内的值、未知字段、类型不对、短篇带了 `title`、`wip: false`，都会逐条报出来。

```yaml
---
title: 回望那天
type: origin
method: manual
date: 261219Sat
---
```

`method` 里 `ocr` / `asr` 虽然在枚举内，但**不是预期值**：分别表示「图像文字识别录入、尚未人工检查」与「语音识别录入、尚未人工检查」，是中间态；`ocr-revised` / `asr-revised` 才是校对过的。命中会单独报一条并说明原因，不会误报成「不在可选值内」。

### 输出体检报告 `-o`

`-o` 接一个**目录**，报告按当天日期自动命名为 `diagnose_YYYY-MM-DD.md`，人类可读的 Markdown，按问题类型分组、组内按路径排序，照着从上往下修即可：

```
# dtc diagnose 体检报告

- 检查目录：`/repo`
- 生成时间：2026-12-20 15:04:05 +0800
- 汇总：2 录、2 个日期目录、4 篇短篇日记、3 篇标准日记

共发现 **1 处问题**。

## Frontmatter（1）

- `14/261220Sun.md` —— 开头缺少被 --- 包裹的 Frontmatter
```

- **没有任何体检问题时，即使指定了 `-o` 也不输出文件**（不会留下空报告）。
- 目录不存在会自动创建；写失败按用法错误退出 2。
- 报告落在检查目录内部时，下次 `diagnose` 会把它当「未预期的内容」，命令会打一条 `hint` 提醒：建议 `-o` 指向目录外，或把该文件加进 `diagnose_exclude`。

### 排除不检查的路径

在 `dtc.toml` 里写 `diagnose_exclude`（**与 `ignore` 各管各的**：`ignore` 决定哪些 `.md` 不发布，`diagnose_exclude` 决定哪些路径不参与体检）：

```toml
diagnose_exclude = [
  "README.md",                  # 跳过单个文件
  "assets/",                    # 跳过目录，整棵不检查
  "14/261219Sat/草稿.png",       # 也可以是具体路径
]
```

- 相对路径按**配置文件所在目录**解析，从子目录调用也指向同一处。
- 根目录默认的 `templates/` 已内置豁免，不用写进来；`templates` 配了自定义目录名时，把新名字加到这里。
- 排除项会在汇总里报一行 `excluded: N 项按 diagnose_exclude 未检查`，不会悄悄少查东西。
- 只读取这一个键，不走 `build` 那套严格配置校验：配置里主题名拼错、有未知字段、甚至 TOML 语法坏掉，体检照样能跑，只会打一条提示并退化成「不应用排除项」。`build` 也把这个字段当合法名字放行，不会报未知字段。

## 日志

日志同时写到 stderr 与文件（默认 `~/.cache/dtc/dtc.log`，可用环境变量 `DTC_LOG_DIR` 改位置）。文件里**恒为 DEBUG**，比控制台更细，所以「刚才到底做了什么」总能事后查到。每次跑完会在末尾打印一行 `log: <路径>`。

## 项目结构

```
src/dtc/
├── __init__.py     # 包入口
├── __main__.py     # python -m dtc 入口
├── _version.py     # 版本号（独立模块，避免与 cli 循环导入）
├── cli.py          # typer 命令定义：build / diagnose / plugins，只负责 IO 与参数
├── config.py       # dtc.toml 的查找、解析、校验
├── diagnose.py     # 日记仓库健康检查（纯检查，不写文件）
├── frontmatter.py  # 日记 Frontmatter 的 YAML 解析与字段校验
├── timenum.py      # 时间号 YYMMDDDOW 的识别与周几/公历校验
├── ignore.py       # dtc.toml 的 ignore 规则匹配
├── batch.py        # 批量转换：目录遍历 / 指定文件命名、失败隔离、原子写出
├── progress.py     # 进度条（stderr）；非终端自动降级为逐行日志
├── logging.py      # 告警与日志分级、落盘
├── assets.py       # CDN 地址、高亮主题白名单、<head> 资源拼装、引导脚本
├── site.py         # 静态站点目录：本地资源、外链 head/tail、目录树索引
├── links.py        # [[...]] wiki 链接的改写与按构建树解析
├── template.py     # 模板层：MiniJinja 环境、页面上下文、Markdown 预处理
├── vendor/         # 随包分发的前端库（KaTeX + mhchem / Mermaid / highlight.js / 主题 / 字体）
├── core.py         # mistune 封装，纯函数，不认识 CLI 也不认识配置
└── plugins/        # 自研扩展：callout / mermaid / math 及各自家 CSS
tests/              # 与模块同构，另有一条"测试不得污染仓库"的哨兵用例
examples/sample.md  # 演示用样例
```

分层原则：`core` 不依赖 `cli` 也不依赖 `config`，换界面（比如以后加 HTTP 服务）不用动转换逻辑。着色发生在浏览器里，Python 侧不认识任何一门语言的语法。

## 测试

```bash
uv run pytest                          # 全量
uv run pytest -m "not network"         # 离线：跳过要访问 CDN 的用例
uv run ruff check src tests            # 风格与常见错误
uv run mypy                           # 类型检查（配置见 pyproject.toml）
```

`ruff` / `mypy` 与 `types-PyYAML` 都在 dev 依赖组里，`uv sync` 后即可用；规则集刻意只开稳定、无争议的几组，中文注释里的全角标点不会被当成歧义字符误报。测试的临时目录、配置查找上限与日志落点由 `tests/conftest.py` 统一隔离，不污染真实 home 与仓库。

## 已知边界

- 不生成目录（TOC），也不拷贝日记里的图片等正文资源——Markdown 里的图片引用不会被搬到输出目录；`_dtc/` 里只有站点运行所需的前端库
- 批量模式自带前端库，离线也有颜色；临时模式（`build <文件...>`）仍内联 CSS/JS 并引用 CDN
- 除代码块外不提供任何内置排版样式
- 原始 HTML 默认原样透出（等价于「输入可信」假设）；处理不可信输入时请设 `escape_html = true`
- 模板引擎是 MiniJinja：没有语法级 `*args` / `**kwargs`，不限数量传参走 `items=[]` / `opts={}` 这类集合参数；模板上下文只含普通数据，不能调 Python 对象的方法
- 未测 CommonMark 一致性套件，仅覆盖常用语法
