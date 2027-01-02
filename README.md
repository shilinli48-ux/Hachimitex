# Hachimitex

> **本地优先、Apple 极简设计的 AI 原生 LaTeX 科研写作工作台（面向数学与学术研究者，macOS + Windows）**

![Hachimitex Icon](ui/assets/icon.png)

## 官网与下载

- **官网下载页**：https://hachimitex.pages.dev（已开启 Cloudflare 边缘加速与断点续传）
- **GitHub Releases**：https://github.com/shilinli48-ux/Hachimitex/releases/latest
  - **macOS（Apple Silicon / Intel 通用版）**：`Hachimitex-macOS.dmg` / `Hachimitex-macOS.zip`（已内置 Universal Tectonic 与原生 PDFKit，开箱即编译）
  - **Windows（64 位）**：`Hachimitex-Windows-x64.zip`（解压后双击 `Hachimitex.exe`，已内置 Tectonic + PyMuPDF + 纯 Python SyncTeX，无需先装 TeX）
  - **已装老版本（v0.3.5+）**：直接在软件内点「设置 / 帮助 → 检查更新」，1 秒拉取约 300 KB 增量包即可原地升级，所有本地论文、API Key 与登录状态自动保留。

---

## 核心特性（v0.9.0）

### 一、专为数学与科研打造的深度写作工作台
- **跨文件定理依赖图（零 Token 本地分析）**：自动关联全项目 `theorem` / `lemma` / `proposition` / `definition` 与对应 `proof`，分层 SVG 可视化依赖链，自动标红循环依赖与未引用孤立引理，单击高亮上下游、双击直达源码。
- **数学模式 Tab 极速短语 & 交换图 (`tikz-cd`) 可视化绘制**：在公式内输入 `//`、`bbR`、`sum`、`int`、`ip`、`pdv` 等按 `Tab` 展开并支持 `$1 → $2` 多占位符跳转（支持自定义增删）；内置 2×2 ~ 5×5 `tikz-cd` 交换图网格绘制器与识图 `tikz` 模式，自动补齐 `\usepackage{tikz-cd}`。
- **Beamer 单帧极速预览 & 期刊模板一键无损改投**：Beamer 演示文稿支持仅编译光标所在的一帧幻灯片；论文支持在 `amsart` / `elsarticle` / `Springer` / `SIAM` / `IEEEtran` / `article` 间一键无损改投（100% 保留正文公式与宏定义，先看 Diff 后应用并自动留快照）。
- **跨项目 / 云端空间导入文件**：左侧项目文件栏可直接浏览其他本地项目与专属云端空间 `hachimitex-workspace` 内的论文，一键勾选导入 `.bib`（默认智能去重合并）/ `.sty` / `.cls` / `.tex` / 插图。
- **跨文件 `\ref` / `\eqref` / `\cite` 智能补全与光标悬停窥视**：自动索引全项目 `.tex` 与 `.bib`，输入交叉引用或文献键时实时补全；光标停在 `\ref` / `\eqref` / `\cite` 上即时浮窗预览对应定理、公式（离线 MathML 渲染）或文献详情，并支持一键跳转定义处。
- **括号/环境自动闭合、节/理双视图大纲与可逆证明折叠**：括号与 `\begin{env}` 自动闭合、实时配对高亮；左侧大纲支持「节 / 理」双视图一键切换章节与定理/引理/命题列表；支持可逆折叠长 `\begin{proof}` 块。
- **全论文数学符号表、冲突检测与数学模式安全重命名**：自动扫描全项目自定义宏与高频符号，检测重复定义、未使用宏与跨章节符号重定义冲突，一键生成 `booktabs` 符号表；安全重命名仅在数学区域内按词边界替换（如改 `\eps` 不误伤 `\epsilon`、英文正文或注释），应用前自动创建安全快照。
- **PDF 页内高亮搜索 & 框选区域问 AI**：支持 PDF 全文检索与精准高亮框定位（macOS 原生 PDFKit / Windows PyMuPDF）；按住 `⇧+拖拽`（或点击框选图标）框选 PDF 任意公式/定理/证明区域，自动裁切高清图并联动 SyncTeX 源码发给 AI 助手。
- **多页手写推导 / 黑板照片转 LaTeX 与推导核查**：视觉识别支持一次拖入多页手写推导或黑板照片，生成 `theorem + proof + align` 代码并可选附带逐步推导逻辑核查报告。
- **一键导出 Word `.docx` & Tectonic 宏包下载实时进度**：导出 `.docx` 优先调用 Pandoc 生成 Word 原生公式，未装 Pandoc 时内置纯 Python 零依赖回退；Tectonic 首次编译下载宏包时状态栏实时显示下载进度；附带可选 macOS Developer ID 签名公证指南（`docs/MACOS_NOTARIZATION.md`）。

### 二、自主 AI 科研 Agent 与数学证明辅助
- **自动引用链上下文 + 项目写作记忆 + 自主多步工具循环**：发送 `@本节` / `@选区` 时自动跨文件追踪被引用的 `\ref` / `\eqref` / `\cite` 原文（含 1 跳上游引理/假设传递）与导言区自定义宏；内置 5 个跨模型通用调研工具（`lookup_label` / `read_section` / `search_project` / `list_project_structure` / `search_papers`），Agent 可自主多步查阅跨文件定理、符号与真实文献；每篇论文支持独立持久化的「写作规则记忆」并可从聊天中一键记住规则。
- **动态模型上限 + 最多 3 轮自动续写 + 补丁沙箱预检自修**：按模型动态拉满输出上限（Gemini 2.5 65K、DeepSeek-R1 / Claude 4 / GPT-4.1 / o4-mini 32K、GPT-4o 16K），超长整节补丁遇截断自动去重重叠并无缝续写最多 3 轮；所有 Diff 补丁展示前自动做 AST 语法与匹配预检，异常自动静默自修 1 轮并标注预检徽章。
- **右侧可折叠 AI 对话抽屉（`⌘L` / `Ctrl+L`，按项目持久化隔离）**：支持 DeepSeek（含 `deepseek-reasoner` 实时思考流）/ Google Gemini / OpenAI（含 `o4-mini` 推理模型）/ Claude / 硅基流动 / OpenRouter / Ollama 按帧零抖动流式渲染；提供 `@选区` / `@本节` / `+@子文件` / `@报错` / `@文献` / `@全文` 精准上下文，底部一键速切模型与单轮重新生成。
- **整节直接替换 + Diff 补丁定位 + 流式行内改写（`⌘I` / `Ctrl+I`）**：支持整节无回显替换协议与局部 `SEARCH/REPLACE` 红删绿增 Diff 卡片，内置「定位源码 / 应用替换 / 应用并重编」与 `⌘Z` 撤回；选中任意段落或公式按 `⌘I` 流式生成行内 Diff 并自动沿用论文自定义宏。
- **数学审稿回复 / 模拟审稿模式（`审稿回复`）**：自动挂载全论文定理与章节索引，支持粘贴审稿人意见生成逐条英文 Rebuttal 与论文修改 Diff 补丁，或以数学期刊审稿人视角逐条挑刺找逻辑漏洞。
- **多文件自动修编译报错闭环（最多 3 轮自愈）**：编译报错时自动先建安全快照 → 解析 TeX 日志定位主文件或 `\input` 子文件报错行 → 补宏包/修源码 → 自动重编验证，直到编通 PDF。
- **防幻觉真文献调研 Agent（🔍 调研写综述）**：撰写 Related Work 时强制先调用 DBLP / Crossref / arXiv / Semantic Scholar 检索真实论文并写入项目 `.bib`，再对生成的 `\cite{}` 做门禁核验，彻底杜绝 AI 编造假文献。
- **多模态拖图写代码**：将手写公式或实验数据表截图直接拖进 AI 抽屉（或在编辑器按 `⌘V` 选择 AI 识别），直接生成可编译的 `equation` / `booktabs` 三线表补丁。

### 三、隐私安心的 GitHub 专用空间与单篇论文协同编译
- **单一私有论文空间（`hachimitex-workspace`）**：无设备码一键浏览器授权登录 GitHub，个人论文默认仅读写唯一的私有库 `hachimitex-workspace`（每篇论文占 1 个文件夹），**彻底不扫描、不读取用户的其他 GitHub 代码库**。
- **单篇论文独立私有协作库 & 零门槛协同编译**：点击顶栏「共享与协同」图标即可为单篇论文单独创建私有协作库（`hachimitex-collab-*`，个人空间内其他论文保持完全隔离）；支持按 GitHub 用户名邀请「共同编辑 / 仅审阅」、合作者一键接受邀请克隆打开；后台自动感知远端更新并一键拉取重编 PDF。
- **可视化分块冲突合并 & 批注互通 & 改动对比 PDF**：不同文件或段落自动无感合并；同一段落冲突时弹出可视化分块合并面板（可选保留我的 / 采纳合作者 / 合并），绝不把冲突标记裸扔进源码；批注通过 `.hachimitex/comments.json` 随协作同步（不污染 `.tex`，导出 arXiv `.zip` 自动剔除），并支持一键生成合作者提交的红删蓝增 `latexdiff` 对比 PDF。
- **像 Overleaf 一样跨设备同步（`⌘O`）**：Mac 与 Windows 登录后在「我的论文库」即可看到全部云端论文，编译成功后台自动推送；同时在「高级」里保留导入/绑定独立 Git 仓库入口。

### 四、全面追平并超越 Overleaf 的高频科研工具箱
- **公式即时悬浮预览 + Excel 粘贴一键转三线表**：光标停留在 `$...$` / `$$...$$` / `equation` / `align` 上毫秒级离线渲染预览（零 Token、不用等编译）；复制 Excel / Numbers / 网页表格直接 `⌘V` 自动转成规范 `booktabs` 三线表。
- **审稿大修神器：可视化历史 Diff + 红删蓝增 `latexdiff` PDF**：对照任意本地快照或 Git 提交，红绿高亮查看修改并支持按段还原；一键编译「红删蓝增」审稿对比 PDF（无系统 `latexdiff` CLI 时自动启用内置纯 Python 学术 Diff 引擎，免装 Perl）。
- **真正的多文件长论文管理**：`⇧⌘F` 跨文件全局查找与安全替换；文件树右键切换主编译文件（`main.tex` / `appendix.tex` / `rebuttal.tex`）、重命名/移动、新建子目录、拖拽导入 `.cls`/`.sty`/图片、点击图片大图预览。
- **丝滑自动编译 + 锁滚动位置 + 四种分屏 + 副屏独立 PDF**：顶部 ⚡ 开关支持停手 1.5 秒后台静默重编，重编后稳稳停在当前页绝不跳回第 1 页，报错保留上一版 PDF 不白屏；支持左右分屏、上 PDF 下源码、仅源码、仅 PDF 与一键弹出独立 PDF 窗口；编辑区与 PDF 中缝配备显式 `→` / `←` 双向 SyncTeX 跳转箭头。
- **空白起步 + 19 套数学期刊与 Beamer 模板广场（支持导入自定义模板）**：默认工作区像 Overleaf 一样保持干净空白；模板广场内置空白论文、**Elsevier / Springer / AMS / SIAM** 数学期刊、**5 套常见 Beamer 演示文稿**（Metropolis 极简风 / Madrid / Warsaw / CambridgeUS / 中文答辩），以及 IEEE、NeurIPS/ICML、CVPR、ACM、中文硕博、简历、审稿回复与排错示例，并支持将本地 `.cls` / Beamer 文件夹导入为「我的模板」长期复用。
- **投稿前一键「论文体检」+ 非侵入批注 / TODO + Zotero 联动**：一键扫描断链 `\ref`/`\cite`、未引用图表与文献、残留 `TODO`/`???`、严重 `Overfull \hbox` 与低清位图；批注独立存在本机 SQLite，导出 arXiv 投稿 `.zip` 时零泄露；`⌘K` 集成四源在线检索与本机 Zotero（只读临时副本不锁死进程）一键同步。
- **按需单段互译（`⌥+点击` / `⌥T`）**：AST 占位符完整保护公式与引用，译文弹窗内置离线 MathML 公式渲染。

---

## 常用快捷键速查（Windows 将 `⌘` 换为 `Ctrl`，`⌥` 换为 `Alt`）

| 快捷键 | 功能 |
| :--- | :--- |
| `⌘B` | 保存并编译 PDF（已绑定云端空间时自动后台同步） |
| `⌘L` | 打开 / 收起右侧 AI 科研 Agent 抽屉 |
| `⌘I` | 呼出 AI 行内改写浮条（先看红绿 Diff 再替换） |
| `⌥+点击` / `⌥T` | 自动选中当前段落并 AST 保护互译（支持直接点 PDF 段落） |
| `⌘J` / `双击 PDF` | 源码 ↔ PDF 精准 SyncTeX 双向跳转（也可点中缝 `→` / `←` 箭头） |
| `⌘K` | 搜论文自动加 BibTeX / Zotero 一键同步 |
| `⇧⌘F` / `⌘F` | 跨文件全局查找替换 / 页内查找替换 |
| `⌘O` | 打开「我的论文库」（云端 + 本机统一视图） |
| `⌘Z` / `⇧⌘Z` | 撤销 / 重做（含 AI 补丁、行内改写、表格粘贴、一键修复） |
| `⌘V` | 粘贴 Excel 自动转三线表；粘贴截图弹窗选插图或 AI 识公式/表格 |
| `⌘/` / `⌘,` | 帮助与 LaTeX 符号/语法/宏包速查手册 / 偏好设置 |

---

## 从源码运行

### macOS
```bash
./desktop/build_app.sh
open dist/Hachimitex.app
```

### Windows (PowerShell)
```powershell
# 直接运行
.\launch_win.bat

# 或打包 Windows 独立版 dist\Hachimitex\Hachimitex.exe
.\desktop\build_win.ps1
```

## 运行测试
```bash
python3 tests/test_engine.py
```
