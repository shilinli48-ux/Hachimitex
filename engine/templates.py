"""Built-in real-world academic LaTeX Templates Gallery (11 immediately-compilable templates).

Every template compiles out-of-the-box with built-in Tectonic / XeLaTeX / pdfLaTeX
without requiring proprietary downloaded `.cls` files.
"""

from __future__ import annotations

from typing import Dict, Tuple

# Only these 3 starter projects are seeded into a brand-new workspace;
# all templates are browsable in the Templates Gallery modal.
STARTER_TEMPLATE_IDS: Tuple[str, ...] = ("ieee_conference", "zh_thesis", "autofix_demo")

TEMPLATES: Dict[str, Dict[str, object]] = {
    "ieee_conference": {
        "id": "ieee_conference",
        "name": "IEEE 顶会双栏论文 (IEEEtran)",
        "category": "顶会论文",
        "badge": "双栏 · IEEE/ICRA/ICASSP",
        "preview_kind": "two_col",
        "description": "真实 IEEEtran 双栏模板 + BibTeX 文献引用，适用于 IEEE 会议与双栏顶会投稿",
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
    "neurips_paper": {
        "id": "neurips_paper",
        "name": "NeurIPS / ICML 机器学习顶会论文",
        "category": "顶会论文",
        "badge": "单栏 · ML 顶会版式",
        "preview_kind": "single_col",
        "description": "经典单栏 NeurIPS/ICML 风格论文框架，含定理环境、算法伪代码结构、消融实验三线表与 BibTeX",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[10pt]{article}
\usepackage[margin=1in]{geometry}
\usepackage{amsmath,amssymb,amsthm}
\usepackage{booktabs}
\usepackage{graphicx}
\usepackage{xcolor}
\usepackage[colorlinks=true,citecolor=blue!60!black,linkcolor=blue!60!black,urlcolor=blue!60!black]{hyperref}

\newtheorem{theorem}{Theorem}
\newtheorem{lemma}{Lemma}
\newtheorem{proposition}{Proposition}

\title{\textbf{Scalable Representation Learning under Distribution Shift}}
\author{
  Anonymous Author(s)\\
  \small Affiliation \quad \texttt{anonymous@example.edu}
}
\date{}

\begin{document}
\maketitle

\begin{abstract}
Deep neural networks achieve strong empirical performance under i.i.d.\ evaluation yet degrade sharply under domain shift. We propose an invariant risk alignment objective that regularizes latent representations with provable generalization bounds. Across standard benchmarks, our method improves worst-group accuracy by $+4.8\%$ while adding negligible training overhead.
\end{abstract}

\section{Introduction}
\label{sec:intro}
Generalizing beyond the training distribution remains a central challenge in modern machine learning \cite{vaswani2017attention}. Given input-label pairs $(x_i, y_i) \sim \mathcal{D}_e$ across environments $e \in \mathcal{E}$, our goal is to learn a predictor $f_\theta: \mathcal{X} \to \mathcal{Y}$ minimizing worst-case risk.

\section{Methodology}
\label{sec:method}
We optimize the regularized empirical risk in Equation~\eqref{eq:obj}:
\begin{equation}
\label{eq:obj}
\mathcal{L}(\theta) = \frac{1}{|\mathcal{E}|}\sum_{e \in \mathcal{E}} \mathbb{E}_{(x,y)\sim \mathcal{D}_e}\!\left[\ell(f_\theta(x), y)\right] + \lambda \|\nabla_\theta \Phi(\theta)\|_2^2.
\end{equation}

\begin{theorem}[Generalization Bound]
\label{thm:bound}
Suppose $\ell(\cdot, \cdot) \in [0, 1]$ is $L$-Lipschitz. With probability at least $1 - \delta$ over $N$ samples, the excess target risk is bounded by $\mathcal{O}\!\left(\sqrt{\frac{\log(1/\delta)}{N}}\right)$.
\end{theorem}

\section{Experiments}
\label{sec:exp}
Table~\ref{tab:ablation} reports ablation results across key model components.

\begin{table}[h]
\centering
\caption{Ablation study on benchmark accuracy (\%) and inference latency (ms).}
\label{tab:ablation}
\begin{tabular}{lccc}
\toprule
Method & ID Acc.\ ($\uparrow$) & OOD Acc.\ ($\uparrow$) & Latency (ms, $\downarrow$) \\
\midrule
ERM Baseline & 91.2 & 74.6 & 12.1 \\
+ Spectral Norm & 91.5 & 76.9 & 12.4 \\
\textbf{Ours (Full)} & \textbf{92.1} & \textbf{79.4} & \textbf{12.6} \\
\bottomrule
\end{tabular}
\end{table}

\section{Conclusion}
We presented a simple, theoretically grounded regularizer for out-of-distribution generalization.

\bibliographystyle{plain}
\bibliography{refs}
\end{document}
""",
            "refs.bib": r"""@inproceedings{vaswani2017attention,
  title     = {Attention Is All You Need},
  author    = {Vaswani, Ashish and Shazeer, Noam and Parmar, Niki and Uszkoreit, Jakob and Jones, Llion and Gomez, Aidan N. and Kaiser, Lukasz and Polosukhin, Illia},
  booktitle = {Advances in Neural Information Processing Systems (NeurIPS)},
  year      = {2017}
}
""",
        },
    },
    "cvpr_paper": {
        "id": "cvpr_paper",
        "name": "CVPR / ICCV 计算机视觉双栏论文",
        "category": "顶会论文",
        "badge": "双栏 · CVPR/ICCV",
        "preview_kind": "two_col",
        "description": "CVPR 风格紧凑双栏视觉论文模板，内置 Teaser 跨栏图位、SOTA 对比表与多文件章节结构",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[10pt,twocolumn,letterpaper]{article}
\usepackage[margin=0.75in,columnsep=0.28in]{geometry}
\usepackage{amsmath,amssymb}
\usepackage{booktabs}
\usepackage{graphicx}
\usepackage{xcolor}
\usepackage[colorlinks=true,citecolor=teal,linkcolor=red!70!black]{hyperref}

\title{\Large\textbf{Unified 3D Scene Reconstruction from Sparse Monocular Views}}
\author{
  Jane Doe \quad John Smith\\
  \small Vision Intelligence Lab \quad \texttt{\{jane, john\}@vision.edu}
}
\date{}

\begin{document}
\maketitle

\begin{abstract}
Reconstructing high-fidelity 3D geometry from sparse monocular images remains difficult under severe occlusion. We introduce a geometry-consistent Gaussian field that jointly refines depth priors and multi-view photometric consistency, achieving $+2.3$ dB PSNR at $60$ FPS.
\end{abstract}

\input{sec/intro}
\input{sec/experiments}

\bibliographystyle{plain}
\bibliography{refs}
\end{document}
""",
            "sec/intro.tex": r"""\section{Introduction}
\label{sec:intro}
Neural 3D representations have transformed novel-view synthesis \cite{mildenhall2020nerf}. Given sparse camera poses $\{\mathbf{P}_k\}_{k=1}^K$ and RGB observations $\{I_k\}_{k=1}^K$, our photometric loss minimizes:
\begin{equation}
\label{eq:photo}
\mathcal{L}_{\text{photo}} = (1 - \alpha)\,\|\hat{I} - I\|_1 + \alpha\,\big(1 - \text{SSIM}(\hat{I}, I)\big).
\end{equation}
""",
            "sec/experiments.tex": r"""\section{Experiments}
\label{sec:exp}
As summarized in Table~\ref{tab:sota}, our approach outperforms prior sparse-view baselines in both reconstruction fidelity and real-time rendering speed.

\begin{table}[t]
\centering
\caption{Quantitative comparison on sparse-view benchmarks (3 input views).}
\label{tab:sota}
\begin{tabular}{lccc}
\toprule
Method & PSNR ($\uparrow$) & SSIM ($\uparrow$) & FPS ($\uparrow$) \\
\midrule
NeRF-Sparse & 21.4 & 0.781 & 0.4 \\
3DGS-Init & 23.1 & 0.825 & 52.0 \\
\textbf{Ours} & \textbf{25.4} & \textbf{0.874} & \textbf{61.2} \\
\bottomrule
\end{tabular}
\end{table}

\section{Conclusion}
We demonstrated accurate real-time sparse-view 3D reconstruction via geometry-consistent supervision.
""",
            "refs.bib": r"""@inproceedings{mildenhall2020nerf,
  title     = {NeRF: Representing Scenes as Neural Radiance Fields for View Synthesis},
  author    = {Mildenhall, Ben and Srinivasan, Pratul P. and Tancik, Matthew and Barron, Jonathan T. and Ramamoorthi, Ravi and Ng, Ren},
  booktitle = {ECCV},
  year      = {2020}
}
""",
        },
    },
    "acm_sigconf": {
        "id": "acm_sigconf",
        "name": "ACM SIGCONF 双栏顶会论文 (KDD/CCS/CHI)",
        "category": "顶会论文",
        "badge": "双栏 · ACM 风格",
        "preview_kind": "two_col",
        "description": "ACM 会议双栏版式（含 CCS 关键词摘要与规范三线表），适配 KDD / SIGIR / CHI / CCS",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[10pt,twocolumn]{article}
\usepackage[margin=0.75in,columnsep=0.3in]{geometry}
\usepackage{amsmath,amssymb}
\usepackage{booktabs}
\usepackage{hyperref}

\title{\Large\textbf{Low-Latency Collaborative Indexing for Large-Scale Academic Graphs}}
\author{First Author, Second Author\\ \small Department of Computer Science}
\date{}

\begin{document}
\maketitle

\begin{abstract}
Interactive scholarly discovery requires sub-50ms retrieval over hundreds of millions of citation edges. We design a cache-aware hierarchical index that cuts p99 latency by $3.4\times$ with zero recall loss.
\end{abstract}

\noindent\textbf{Keywords:} Information Retrieval, Citation Graphs, Systems Performance.

\section{Introduction}
\label{sec:intro}
Modern literature search engines serve millions of daily queries across heterogeneous metadata \cite{knuth1984texbook}. Let $G = (V, E)$ denote the directed citation graph with $|V| = n$ publications.

\section{System Design}
\label{sec:design}
We partition $V$ into locality-preserving shards $\mathcal{C}_1, \dots, \mathcal{C}_k$ minimizing cross-shard edge cut:
\begin{equation}
\label{eq:cut}
\min_{\mathcal{C}} \sum_{(u,v) \in E} \mathbb{I}[\mathcal{C}(u) \neq \mathcal{C}(v)].
\end{equation}

\section{Evaluation}
Table~\ref{tab:perf} compares throughput and tail latency across baselines.

\begin{table}[h]
\centering
\caption{Query throughput (QPS) and p99 latency (ms).}
\label{tab:perf}
\begin{tabular}{lcc}
\toprule
System & QPS ($\uparrow$) & p99 Latency (ms, $\downarrow$) \\
\midrule
Baseline GraphDB & 1,420 & 142 \\
\textbf{Ours} & \textbf{4,890} & \textbf{39} \\
\bottomrule
\end{tabular}
\end{table}

\bibliographystyle{plain}
\bibliography{refs}
\end{document}
""",
            "refs.bib": r"""@book{knuth1984texbook,
  title     = {The TeXbook},
  author    = {Knuth, Donald Ervin},
  year      = {1984},
  publisher = {Addison-Wesley}
}
""",
        },
    },
    "elsevier_journal": {
        "id": "elsevier_journal",
        "name": "Elsevier / SCI 国际期刊论文",
        "category": "国际期刊",
        "badge": "单栏 · Highlights + SCI",
        "preview_kind": "single_col",
        "description": "SCI 期刊标准结构：包含 Research Highlights 亮点框、摘要、关键词、方法建模与伦理/基金致谢",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[11pt,a4paper]{article}
\usepackage[margin=2.5cm]{geometry}
\usepackage{amsmath,amssymb}
\usepackage{booktabs}
\usepackage{xcolor}
\usepackage{hyperref}

\title{\textbf{Physics-Informed Surrogate Modeling for Nonlinear Dynamical Systems}}
\author{Author One$^{a,*}$, Author Two$^{b}$\\
\small $^a$ School of Engineering \quad $^b$ Institute of Applied Mathematics\\
\small $^*$ Corresponding author: \texttt{corresponding@example.edu}}
\date{}

\begin{document}
\maketitle

\noindent\textbf{Highlights}
\begin{itemize}
  \item Formulates an energy-preserving surrogate operator with guaranteed stability.
  \item Achieves $42\times$ speedup over finite-element solvers with $<1\%$ relative $L_2$ error.
  \item Validated across three multi-physics benchmarks under noisy measurements.
\end{itemize}

\begin{abstract}
High-fidelity numerical simulation of nonlinear PDEs is computationally expensive for real-time control and inverse design. We propose a physics-informed operator network that enforces conservation laws directly in the latent state space.
\end{abstract}

\noindent\textbf{Keywords:} Surrogate Modeling; Physics-Informed Learning; Partial Differential Equations.

\section{Introduction}
\label{sec:intro}
Consider the parameterized evolutionary PDE $\partial_t u + \mathcal{N}_\mu(u) = 0$ on domain $\Omega \subset \mathbb{R}^d$.

\section{Numerical Results}
Table~\ref{tab:err} summarizes relative $L_2$ errors and wall-clock speedups.

\begin{table}[h]
\centering
\caption{Accuracy and acceleration across benchmark PDEs.}
\label{tab:err}
\begin{tabular}{lcc}
\toprule
Benchmark & Relative $L_2$ Error & Speedup \\
\midrule
Burgers 1D & $0.41\%$ & $38\times$ \\
Navier-Stokes 2D & $0.87\%$ & $45\times$ \\
\bottomrule
\end{tabular}
\end{table}

\section*{Declaration of Competing Interest}
The authors declare that they have no known competing financial interests.

\section*{Acknowledgments}
This work was supported by the National Science Foundation.
\end{document}
""",
        },
    },
    "zh_thesis": {
        "id": "zh_thesis",
        "name": "中文硕博学位论文 (ctexart)",
        "category": "中文论文",
        "badge": "中文 · 学位论文",
        "preview_kind": "single_col",
        "description": "原生 XeLaTeX/Tectonic 中文排版模板，自带目录、公式编号与三线表",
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
    "zh_journal": {
        "id": "zh_journal",
        "name": "中文核心期刊双栏论文",
        "category": "中文论文",
        "badge": "中文 · 双栏期刊",
        "preview_kind": "two_col",
        "description": "计算机学报 / 自动化学报风格中文双栏期刊模板，含中英文摘要、关键词与紧凑双栏正文",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[UTF8,a4paper,10pt,twocolumn]{ctexart}
\usepackage[margin=2.0cm,columnsep=0.7cm]{geometry}
\usepackage{amsmath,amssymb}
\usepackage{booktabs}
\usepackage{hyperref}

\title{\Large\textbf{面向复杂科研文档的增量编译与语义对齐方法}}
\author{张三$^{1}$ \quad 李四$^{1,2}$\\
\small $^1$ 某大学计算机科学与技术学院 \quad $^2$ 人工智能重点实验室}
\date{}

\begin{document}
\twocolumn[
\maketitle
\vspace{-1.2em}
\begin{quote}
\small\textbf{摘\ 要：}针对学术论文写作中多文件组织复杂、审稿大修对比繁琐及跨语种润色易损坏公式等问题，本文提出一种基于容错抽象语法树的增量编译与语义保护框架。实验结果表明，该方法在多篇顶会与中文学位论文上均能稳定保持公式零损坏，并将增量修改反馈延迟缩短至秒级。\\
\textbf{关键词：}学术排版；抽象语法树；增量编译；科学写作
\end{quote}
\vspace{0.8em}
]

\section{引\ 言}
\label{sec:intro}
随着科研协作日益频繁，高效的 LaTeX 本地编辑与审稿修订工具成为学者日常刚需。设文档由段落集合 $\mathcal{P}=\{p_1,\dots,p_n\}$ 组成。

\section{方法与实验}
如表~\ref{tab:res} 所示，本文方法在编译响应速度与公式保真度上均取得显著提升。

\begin{table}[h]
\centering
\caption{不同方案在中文长论文上的性能对比}
\label{tab:res}
\begin{tabular}{lcc}
\toprule
方案 & 增量耗时 (s) & 公式保真度 \\
\midrule
全量重编 & 6.8 & 100\% \\
\textbf{本文方法} & \textbf{1.2} & \textbf{100\%} \\
\bottomrule
\end{tabular}
\end{table}

\section{结\ 论}
本文方法兼顾了中文排版兼容性与现代化交互体验。
\end{document}
""",
        },
    },
    "beamer_slides": {
        "id": "beamer_slides",
        "name": "Beamer 科研组会 / 答辩 PPT",
        "category": "汇报 PPT",
        "badge": "16:9 宽屏 · Beamer",
        "preview_kind": "slides",
        "description": "极简 16:9 学术组会与毕业答辩幻灯片，内置封面、目录、双栏对比页、定理高亮块与公式展示页",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[aspectratio=169,11pt]{beamer}
\usetheme{Madrid}
\usecolortheme{default}
\setbeamertemplate{navigation symbols}{}
\usepackage{amsmath,amssymb}
\usepackage{booktabs}

\title[Weekly Research Talk]{Efficient Reasoning in Large Multimodal Models}
\subtitle{Group Meeting \& Progress Report}
\author{Alex Chen}
\institute{AI Systems Lab}
\date{\today}

\begin{document}

\begin{frame}
  \titlepage
\end{frame}

\begin{frame}{Outline}
  \tableofcontents
\end{frame}

\section{Motivation}
\begin{frame}{Why Adaptive Compute Matters}
  \begin{columns}[T]
    \begin{column}{0.52\textwidth}
      \textbf{Key Observations:}
      \begin{itemize}
        \item Easy queries waste up to $70\%$ of reasoning tokens.
        \item Hard mathematical proofs benefit from deeper verification.
        \item Goal: allocate compute dynamically per problem.
      \end{itemize}
    \end{column}
    \begin{column}{0.45\textwidth}
      \begin{block}{Core Objective}
        \[
          \min_{\pi} \mathbb{E}\!\left[\mathcal{L}_{\text{err}}(\pi) + \beta \cdot \text{Tokens}(\pi)\right]
        \]
      \end{block}
    \end{column}
  \end{columns}
\end{frame}

\section{Preliminary Results}
\begin{frame}{Benchmark Comparison}
  \begin{table}
    \centering
    \begin{tabular}{lccc}
      \toprule
      Model & MATH-500 & Avg.\ Tokens & Speedup \\
      \midrule
      Fixed CoT & 82.4\% & 2,410 & $1.0\times$ \\
      \textbf{Adaptive (Ours)} & \textbf{84.1\%} & \textbf{1,180} & \textbf{2.0$\times$} \\
      \bottomrule
    \end{tabular}
  \end{table}
\end{frame}

\begin{frame}{Next Steps}
  \begin{alertblock}{Action Items for Next Week}
    \begin{enumerate}
      \item Finish ablation on $\beta \in \{0.01, 0.05, 0.1\}$.
      \item Prepare camera-ready figures and supplementary appendix.
    \end{enumerate}
  \end{alertblock}
\end{frame}

\end{document}
""",
        },
    },
    "academic_cv": {
        "id": "academic_cv",
        "name": "极简学术简历 (Academic CV)",
        "category": "学术简历",
        "badge": "单栏 · 申博/求职",
        "preview_kind": "cv",
        "description": "Apple 风格干净利落的一页/两页英文学术 CV，含教育背景、顶会发表、科研经历与荣誉奖项",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[10.5pt,a4paper]{article}
\usepackage[margin=1.8cm]{geometry}
\usepackage{enumitem}
\usepackage{titlesec}
\usepackage{xcolor}
\usepackage[colorlinks=true,urlcolor=blue!60!black]{hyperref}

\pagestyle{empty}
\titleformat{\section}{\large\bfseries\color{black!85}}{}{0em}{}[\titlerule]
\titlespacing{\section}{0pt}{10pt}{5pt}
\setlist[itemize]{leftmargin=1.4em,itemsep=2pt,topsep=2pt}

\begin{document}

\begin{center}
  {\LARGE\textbf{Alex Chen}}\\[4pt]
  \small Ph.D.\ Candidate in Computer Science \quad|\quad \href{mailto:alex@example.edu}{alex@example.edu} \quad|\quad \href{https://github.com}{github.com/alexchen}
\end{center}

\section{Education}
\textbf{University of Example} \hfill \textit{2023 -- Present}\\
Ph.D.\ in Computer Science (Advisor: Prof.\ Jane Smith). Research focus: Machine Learning Systems.\\[4pt]
\textbf{Institute of Technology} \hfill \textit{2019 -- 2023}\\
B.Eng.\ in Computer Science, GPA: 3.94 / 4.00 (Top 2\%).

\section{Selected Publications}
\begin{itemize}
  \item \textbf{Alex Chen}, J.\ Smith. ``Incremental AST-Protected Compilation for Academic Publishing.'' \textit{NeurIPS}, 2026. (\textbf{Spotlight})
  \item \textbf{Alex Chen}, B.\ Li, J.\ Smith. ``Low-Latency Indexing for Scholarly Graphs.'' \textit{IEEE ICDE}, 2025.
\end{itemize}

\section{Research \& Engineering Experience}
\textbf{Research Intern, Frontier AI Lab} \hfill \textit{Summer 2025}
\begin{itemize}
  \item Designed a streaming multimodal inference pipeline reducing p99 latency by $38\%$.
  \item Open-sourced evaluation suite adopted by $1,200+$ researchers on GitHub.
\end{itemize}

\section{Honors \& Technical Skills}
\begin{itemize}
  \item \textbf{Awards:} National Scholarship (2024), Outstanding Graduate Thesis Award (2023).
  \item \textbf{Skills:} Python, C++, PyTorch, CUDA, LaTeX, Git, Linux.
\end{itemize}

\end{document}
""",
        },
    },
    "rebuttal_letter": {
        "id": "rebuttal_letter",
        "name": "顶会审稿回复信 (Rebuttal / Response)",
        "category": "审稿回复",
        "badge": "Q&A 高亮 · Major Revision",
        "preview_kind": "rebuttal",
        "description": "清晰优雅的审稿人逐条回复信模板（蓝字标注新增修改、灰色引用审稿意见），大修投稿必备",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[10.5pt,a4paper]{article}
\usepackage[margin=2.2cm]{geometry}
\usepackage{amsmath,amssymb}
\usepackage{booktabs}
\usepackage{xcolor}
\usepackage{hyperref}

\definecolor{revbg}{RGB}{245,246,248}
\definecolor{revblue}{RGB}{0,92,197}

\newcommand{\reviewer}[1]{\section*{Response to Reviewer #1}}
\newcommand{\comment}[2]{\par\medskip\noindent\textbf{Comment #1:} \textit{\color{black!70}#2}\par\smallskip}
\newcommand{\response}{\noindent\textbf{\color{revblue}Response:} }
\newcommand{\revision}[1]{{\color{revblue}#1}}

\begin{document}

\begin{center}
  {\Large\textbf{Response to Reviewers}}\\[4pt]
  \small Manuscript: \textit{Your Paper Title Here} \quad|\quad Submission ID: \#1234
\end{center}

\noindent We sincerely thank the Area Chair and all reviewers for their constructive and thorough feedback. Below we address each comment point by point, with newly added revisions highlighted in \revision{blue}.

\reviewer{1}

\comment{1.1}{Could the authors provide an ablation study on the hyperparameter $\lambda$ and report runtime overhead?}

\response Thank you for this insightful suggestion. We conducted a comprehensive sensitivity study across $\lambda \in \{0.01, 0.1, 0.5, 1.0\}$ (Table~\ref{tab:rebuttal}) and added these results to Section~4.3 of the revised manuscript: \revision{``Performance remains stable within $0.4\%$ across an order of magnitude of $\lambda$, while adding less than $3.1\%$ wall-clock overhead.''}

\begin{table}[h]
\centering
\caption{Sensitivity analysis of $\lambda$ added in the revision.}
\label{tab:rebuttal}
\begin{tabular}{lcccc}
\toprule
$\lambda$ & 0.01 & 0.1 & 0.5 & 1.0 \\
\midrule
Accuracy (\%) & 79.1 & \textbf{79.4} & 79.2 & 78.8 \\
Overhead (\%) & +2.9 & +3.1 & +3.1 & +3.2 \\
\bottomrule
\end{tabular}
\end{table}

\reviewer{2}

\comment{2.1}{Several minor typos appear in Section 2 and Equation (3).}

\response We carefully proofread the entire manuscript, corrected all typographical errors, and generated a full red/blue diff PDF for easy verification.

\end{document}
""",
        },
    },
    "autofix_demo": {
        "id": "autofix_demo",
        "name": "智能排错 & 自动宏包演示",
        "category": "演示示例",
        "badge": "新手体验 · 自动排错",
        "preview_kind": "single_col",
        "description": "故意埋入缺失宏包（booktabs/amssymb/ctex/xcolor）、公式全角逗号、公式内空行和断引用的示例，体验一键诊断修复",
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
