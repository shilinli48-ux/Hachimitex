"""Built-in real-world academic LaTeX templates for immediate prototyping & testing."""

from __future__ import annotations

from typing import Dict

TEMPLATES: Dict[str, Dict[str, object]] = {
    "ieee_conference": {
        "id": "ieee_conference",
        "name": "IEEE 顶会双栏论文 (IEEEtran)",
        "description": "真实 IEEEtran 双栏模板 + BibTeX 文献引用，支持一键双语同步编译出中/英双栏 IEEE PDF",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[conference]{IEEEtran}
\usepackage{amsmath,amssymb}
\usepackage{booktabs}
\usepackage{graphicx}
\usepackage{hyperref}

\title{Hachimitex: Incremental AST-Protected Bilingual Compilation for Academic Publishing}

\author{
  \IEEEauthorblockN{Alex Chen}
  \IEEEauthorblockA{School of Computer Science\\
  Hachimitex Research Lab\\
  Email: researcher@example.edu}
}

\begin{document}
\maketitle

\begin{abstract}
Academic researchers frequently struggle with bloated TeX installations, cryptic macro errors, and bilingual drafting overhead. In this paper, we present Hachimitex, which bridges legacy TeX conference templates with a modern error-tolerant AST compiler front-end. By isolating mathematical expressions such as $E = mc^2$ and $\mathcal{L}(\theta) = \sum_{i=1}^{N} \ell(f_\theta(x_i), y_i)$ inside an atomic placeholder vault, Hachimitex enables real-time bilingual PDF compilation with zero equation corruption.
\end{abstract}

\section{Introduction}
\label{sec:intro}
Writing papers in LaTeX remains the de facto standard across computer science and engineering venues \cite{knuth1984texbook}. However, authors routinely lose hours debugging package conflicts, fixing cross-platform font mismatches, and translating drafts back and forth between Chinese and English. As shown in Table~\ref{tab:comparison}, existing toolchains leave a wide gap between template compatibility and modern authoring ergonomics.

\section{System Architecture}
\label{sec:arch}
Unlike naive machine translation that feeds raw source files into a language model, Hachimitex parses an error-tolerant AST, protects every equation, citation, and macro token, and performs content-hashed incremental translation. Given document segments $\mathcal{S} = \{s_1, \dots, s_m\}$, the incremental translation cost obeys Equation~\eqref{eq:latency}, re-translating only edited paragraphs.

\begin{equation}
\label{eq:latency}
T_{\text{bilingual}} = \sum_{s_i \in \Delta \mathcal{S}} t_{\text{API}}(s_i) + \max\big(T_{\text{src}},\, T_{\text{tgt}}\big)
\end{equation}

\begin{table}[t]
\centering
\caption{Comparison of LaTeX compilation workflows across key productivity metrics.}
\label{tab:comparison}
\begin{tabular}{lcccc}
\toprule
Workflow & Setup Size & Auto-Pkg & Bilingual & Offline \\
\midrule
Local TeX Live & 6.5 GB & No & No & Yes \\
Overleaf Web & 0 MB & No & No & No \\
\textbf{Hachimitex} & \textbf{Lightweight} & \textbf{Yes} & \textbf{Yes} & \textbf{Yes} \\
\bottomrule
\end{tabular}
\end{table}

\section{Conclusion}
We evaluated our prototype on real IEEE conference and Chinese thesis templates. Our static resolver automatically supplies missing packages while keeping every formula and reference intact across bilingual builds.

\bibliographystyle{IEEEtran}
\bibliography{refs}
\end{document}
""",
            "refs.bib": r"""@book{knuth1984texbook,
  title     = {The TeXbook},
  author    = {Knuth, Donald Ervin},
  year      = {1984},
  publisher = {Addison-Wesley}
}
@article{lamport1994latex,
  title   = {LaTeX: A Document Preparation System},
  author  = {Lamport, Leslie},
  year    = {1994},
  journal = {Addison-Wesley Professional}
}
""",
        },
    },
    "zh_thesis": {
        "id": "zh_thesis",
        "name": "中文学术/学位论文 (ctexart)",
        "description": "原生 XeLaTeX 中文排版模板，支持同步生成英文版学术 PDF 对照预览",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[UTF8,a4paper,11pt]{ctexart}
\usepackage{amsmath,amssymb}
\usepackage{booktabs}
\usepackage{geometry}
\usepackage{hyperref}
\geometry{margin=2.5cm}

\title{基于抽象语法树保护的双语 LaTeX 学术写作与编译系统}
\author{研究团队}
\date{\today}

\begin{document}
\maketitle

\begin{abstract}
在科研论文撰写过程中，作者经常面临 TeX 报错难以理解、宏包频繁缺失、跨平台字体不一致以及中英文反复对照修改等痛点。本文设计并实现了 Hachimitex 本地桌面编译工作台，在完全兼容真实顶会与高校模板的同时，利用占位符保护机制完整保留如 $\nabla_\theta J(\theta) = \mathbb{E}[\nabla_\theta \log \pi_\theta(a|s) A(s,a)]$ 等核心数学公式与交叉引用，实现毫秒级诊断与实时双语同步编译。
\end{abstract}

\section{研究背景与动机}
\label{sec:bg}
传统工作流需要安装数 GB 的本地环境或忍受云端编译超时；通过引入容错抽象语法树与静态依赖分析，系统能够在调用底层引擎前就精准定位语法错误与缺失宏包（详见第~\ref{sec:arch} 节）。

\section{核心编译架构}
\label{sec:arch}
为了避免大模型翻译破坏公式与文献标签，系统先将受保护的 LaTeX 语法单元隔离为原子占位符，再对每个段落计算 SHA-256 哈希实现增量缓存。如公式~\eqref{eq:cost} 所示，双语增量编译的耗时仅与被修改的段落集合 $\Delta \mathcal{P}$ 相关。

\begin{equation}
\label{eq:cost}
\mathcal{C}(\Delta \mathcal{P}) = \sum_{p \in \Delta \mathcal{P}} \text{Translate}(p) + T_{\text{XeLaTeX}}
\end{equation}

\section{实验对比与分析}
\label{sec:exp}
如表~\ref{tab:eval} 所示的对比结果，Hachimitex 在保持真实模板兼容性的前提下，显著降低了日常写作中的排错和双语修订门槛。

\begin{table}[h]
\centering
\caption{不同编译方案的性能与易用性对比}
\label{tab:eval}
\begin{tabular}{lccc}
\toprule
编译方案 & 中文兼容 & 智能排错 & 增量双语 \\
\midrule
传统本地编译 & 需手动配置 & 原始日志 & 不支持 \\
云端网页编译 & 易超时 & 原始日志 & 不支持 \\
\textbf{Hachimitex} & \textbf{开箱即用} & \textbf{AST + AI} & \textbf{实时同步} \\
\bottomrule
\end{tabular}
\end{table}

\section{总结与展望}
综上所述，本文验证了本地桌面端双语 LaTeX 编译器的可行性，后续将进一步完善多端账号云同步与协作体验。

\end{document}
""",
        },
    },
    "autofix_demo": {
        "id": "autofix_demo",
        "name": "智能排错 & 自动宏包演示",
        "description": "故意埋入缺失宏包（booktabs/amssymb/ctex/xcolor）、公式全角逗号、公式内空行和断引用的示例，体验一键诊断修复！",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass{article}
% 注意：这里故意没有加载 ctex、amsmath、amssymb、booktabs、xcolor 宏包！
% 观察右侧「实时诊断」和「自动宏包」面板，或直接点击「编译」测试自动宏包注入！

\title{自动宏包与智能语法诊断演示文档}
\author{Hachimitex Demo}

\begin{document}
\maketitle

\section{演示说明}
\label{sec:demo}
下面这行数学公式故意混入了中文全角逗号，且使用了 \texttt{amssymb} 的 $\mathbb{R}^n$（请点击右侧一键修复）：
令向量 $x \in \mathbb{R}^n， y = \text{softmax}(Wx + b)$。

下面这段公式中故意多了一个空行（传统 TeX 会报令人困惑的 Missing \$ inserted）：
\begin{equation}
f(x) = \int_{0}^{\infty} e^{-tx}\,dt

= \frac{1}{t}
\end{equation}

下面这张三线表使用了 \textcolor{blue}{booktabs} 宏包，但导言区并没有写 \texttt{\textbackslash usepackage\{booktabs\}}：
\begin{table}[h]
\centering
\caption{自动宏包检测示例}
\begin{tabular}{lc}
\toprule
检测项 & 状态 \\
\midrule
自动补全宏包 & 已就绪 \\
全角公式符号检测 & 已就绪 \\
\bottomrule
\end{tabular}
\end{table}

这里还有一个故意拼错的交叉引用：见第~\ref{sec:not_exist} 节。

\end{document}
""",
        },
    },
}
