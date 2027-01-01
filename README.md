# Hachimitex

> **本地优先、Apple 极简设计的 AI 原生 LaTeX 论文编译工作台（macOS + Windows）**

![Hachimitex Icon](ui/assets/icon.png)

## 官网与下载

- **官网下载页**：https://hachimitex.pages.dev
- **GitHub Releases**：https://github.com/shilinli48-ux/Hachimitex/releases/latest
  - **macOS（Apple Silicon / Intel 通用版）**：`Hachimitex-macOS.dmg` / `Hachimitex-macOS.zip`（已内置 Tectonic，开箱即编译）
  - **Windows（64 位绿色版）**：`Hachimitex-Windows-x64.zip`（解压后双击 `Hachimitex.exe`，已内置 Tectonic + PyMuPDF + 纯 Python SyncTeX，无需先装 TeX）

## 核心亮点

- **开箱免装 TeX 编译 + 真模板兼容**：正式安装包已内置轻量级 **Tectonic** 引擎（首次编译按需自动缓存宏包，零配置出 PDF），同时自动优先识别本机 `XeLaTeX` / `pdfLaTeX` / `LuaLaTeX` / `BibTeX` / `Biber`（MiKTeX / MacTeX / TeX Live），完整兼容 IEEEtran、acmart、ctexart 与高校学位论文模板。
- **实时语法高亮 & 智能补全**：输入 `\`、`\cite{`、`\ref{`、`\begin{`、`\includegraphics{` 自动弹出上下文补全；支持 `⌘F` 查找替换、去宏精准字数统计与 `⌘Z`/`⇧⌘Z` 独立撤销重做栈。
- **高清分页预览 & SyncTeX 双向跳转**：源码 `⌘J` / `⌘+点击` / 双击行号直达 PDF 高亮位置；PDF 双击 / `⌘+点击` 精准回源码行。
- **按需单段翻译（保护公式与引用）**：按住 `⌥+点击`（Windows 为 `Alt+点击`）编辑器或 PDF 任意段落，通过 AST 占位符隔离数学公式与引用，支持 DeepSeek / Gemini / OpenAI / Claude / Ollama 本地模型（BYOK，密钥加密存于 macOS 钥匙串 / Windows DPAPI）。
- **学术文献一键加 BibTeX（`⌘K`）**：并行检索 DBLP / Crossref / arXiv / Semantic Scholar，支持 DOI / arXiv 号一键写入 `.bib` 并插入 `\cite{}`。
- **截图 `⌘V` 粘贴插图 & arXiv 干净投稿包**：截图直接粘贴保存至 `figures/` 并插入 `figure` 环境；一键导出干净 `.zip` 投稿包（自动剥离 `%` 注释并附带 `.bbl`）。
- **GitHub 一键登录 & 自动私有库同步**：无设备码一键浏览器授权、自动创建私有同步仓库、编译自动保存后台推送、换电脑在「云端论文库」一键克隆打开。
- **内置交互式帮助与 LaTeX 速查手册（`⌘/`）**：包含面向小白的 DeepSeek / Google Gemini / 硅基流动 / Ollama API 获取与一键配置教程、76 个可点击插入的数学符号、12 套语法模板、22 个高频学术宏包百科（一键写入导言区）与排错指南。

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

# 或打包独立绿色版 dist\Hachimitex\Hachimitex.exe
.\desktop\build_win.ps1
```

## 运行测试
```bash
python3 tests/test_engine.py
```
