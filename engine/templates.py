"""Built-in real-world academic LaTeX Templates Gallery (19 immediately-compilable templates, math & Beamer ready).

Every template compiles out-of-the-box with built-in Tectonic / XeLaTeX / pdfLaTeX
without requiring proprietary downloaded `.cls` files.
"""

from __future__ import annotations

from typing import Dict, Tuple

# Overleaf-style clean workspace: brand-new users start with an empty project list
# and pick blank or gallery templates on demand.
STARTER_TEMPLATE_IDS: Tuple[str, ...] = ()
LEGACY_DEMO_TEMPLATE_IDS: Tuple[str, ...] = ("ieee_conference", "zh_thesis", "autofix_demo")

TEMPLATES: Dict[str, Dict[str, object]] = {
    "blank_article": {
        "id": "blank_article",
        "name": "空白论文 (Blank LaTeX)",
        "category": "空白模板",
        "badge": "极简空白 · 开箱可编",
        "preview_kind": "blank",
        "description": "干净的空白学术论文起点，预置 amsmath / amssymb / amsthm / geometry 与定理环境，打开即可专心写作",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[11pt,a4paper]{article}
\usepackage[margin=2.5cm]{geometry}
\usepackage{amsmath,amssymb,amsthm,mathtools}
\usepackage{xcolor}
\usepackage[colorlinks=true,citecolor=blue!65!black,linkcolor=blue!65!black,urlcolor=blue!65!black]{hyperref}

\numberwithin{equation}{section}

\theoremstyle{plain}
\newtheorem{theorem}{Theorem}[section]
\newtheorem{lemma}[theorem]{Lemma}
\newtheorem{proposition}[theorem]{Proposition}
\newtheorem{corollary}[theorem]{Corollary}

\theoremstyle{definition}
\newtheorem{definition}[theorem]{Definition}

\theoremstyle{remark}
\newtheorem{remark}[theorem]{Remark}

\title{Untitled Manuscript}
\author{Author Name}
\date{\today}

\begin{document}
\maketitle

\section{Introduction}
Start writing your manuscript here.

\end{document}
""",
        },
    },
    "elsevier_journal": {
        "id": "elsevier_journal",
        "name": "Elsevier 爱思唯尔数学期刊 (JDE / JFA / SPA)",
        "category": "数学期刊",
        "badge": "Elsevier · MSC 2020",
        "preview_kind": "single_col",
        "description": "爱思唯尔数学期刊标准框架（适配 JDE / JFA / Adv. Math. / SPA），含定理证明体系、MSC 分类号、Keywords 与 Highlights；投稿时可直接换 elsarticle",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""% Elsevier Mathematics Journal Template (JDE / JFA / SPA / Adv. Math.)
% Tip: Compiles out-of-the-box here; when submitting to Editorial Manager you may switch to \documentclass[preprint,12pt]{elsarticle}.
\documentclass[11pt,a4paper]{article}
\usepackage[margin=2.5cm]{geometry}
\usepackage{amsmath,amssymb,amsthm,mathtools}
\usepackage{booktabs}
\usepackage{xcolor}
\usepackage[colorlinks=true,citecolor=blue!65!black,linkcolor=blue!65!black,urlcolor=blue!65!black]{hyperref}

\numberwithin{equation}{section}

\theoremstyle{plain}
\newtheorem{theorem}{Theorem}[section]
\newtheorem{lemma}[theorem]{Lemma}
\newtheorem{proposition}[theorem]{Proposition}
\newtheorem{corollary}[theorem]{Corollary}

\theoremstyle{definition}
\newtheorem{definition}[theorem]{Definition}
\newtheorem{assumption}[theorem]{Assumption}

\theoremstyle{remark}
\newtheorem{remark}[theorem]{Remark}

\newcommand{\R}{\mathbb{R}}
\newcommand{\E}{\mathbb{E}}
\newcommand{\eps}{\varepsilon}
\newcommand{\norm}[1]{\left\lVert #1 \right\rVert}

\title{\Large\textbf{Large Deviation Principles for Multiscale Stochastic Differential Equations}}
\author{Author One$^{a,*}$, Author Two$^{b}$\\[4pt]
\small $^a$ School of Mathematical Sciences, University A\\
\small $^b$ Institute of Applied Mathematics, University B\\
\small $^*$ Corresponding author: \texttt{corresponding@example.edu}}
\date{}

\begin{document}
\maketitle

\noindent\rule{\linewidth}{0.6pt}
\begin{abstract}
We establish a Freidlin--Wentzell large deviation principle for a class of slow--fast stochastic differential equations with non-Lipschitz coefficients. Using the weak convergence approach combined with an invariant measure averaging estimate, we identify the explicit rate function and verify exponential tightness on $C([0,T]; \R^d)$.
\end{abstract}
\noindent\textbf{Keywords:} Slow--fast systems; Large deviations; Averaging principle; Stochastic differential equations.\\
\textbf{2020 Mathematics Subject Classification:} 60F10, 60H10, 34C29.
\noindent\rule{\linewidth}{0.6pt}

\section{Introduction}
\label{sec:intro}
Consider the multiscale stochastic system on a filtered probability space $(\Omega, \mathcal{F}, \{\mathcal{F}_t\}_{t\ge 0}, \mathbb{P})$:
\begin{equation}
\label{eq:sde}
\begin{cases}
  \mathrm{d}X_t^{\eps} = b(X_t^{\eps}, Y_t^{\eps})\,\mathrm{d}t + \sqrt{\eps}\,\sigma(X_t^{\eps})\,\mathrm{d}W_t, & X_0^{\eps} = x_0 \in \R^d,\\
  \mathrm{d}Y_t^{\eps} = \dfrac{1}{\delta(\eps)} f(X_t^{\eps}, Y_t^{\eps})\,\mathrm{d}t + \dfrac{1}{\sqrt{\delta(\eps)}} g(X_t^{\eps}, Y_t^{\eps})\,\mathrm{d}B_t, & Y_0^{\eps} = y_0 \in \R^m,
\end{cases}
\end{equation}
where $\eps \to 0^+$ and $\delta(\eps) = o(\eps)$. Classical large deviation theory for single-scale diffusions was pioneered by Freidlin and Wentzell~\cite{freidlin2012random}, while multiscale extensions via the weak convergence method were developed in~\cite{dupuis1997weak}.

\section{Main Results}
\label{sec:main}
\begin{assumption}
\label{ass:dissipative}
There exist constants $\lambda > 0$ and $C > 0$ such that for all $x \in \R^d$ and $y_1, y_2 \in \R^m$,
\[
  2\langle y_1 - y_2,\, f(x, y_1) - f(x, y_2)\rangle + \norm{g(x, y_1) - g(x, y_2)}_{\mathrm{HS}}^2 \le -\lambda |y_1 - y_2|^2.
\]
\end{assumption}

Under Assumption~\ref{ass:dissipative}, for each frozen $x \in \R^d$, the fast process admits a unique invariant probability measure $\mu^x(\mathrm{d}y)$, defining the averaged drift $\bar{b}(x) \coloneqq \int_{\R^m} b(x,y)\,\mu^x(\mathrm{d}y)$.

\begin{theorem}[Large Deviation Principle]
\label{thm:ldp}
Suppose Assumption~\ref{ass:dissipative} holds and $\delta(\eps)/\eps \to 0$ as $\eps \to 0^+$. Then $\{X^{\eps}\}_{\eps>0}$ satisfies a large deviation principle on $C([0,T]; \R^d)$ with good rate function
\begin{equation}
\label{eq:rate}
I(\varphi) = \inf\left\{\frac{1}{2}\int_0^T |h(s)|^2\,\mathrm{d}s : \varphi(t) = x_0 + \int_0^t \bar{b}(\varphi(s))\,\mathrm{d}s + \int_0^t \sigma(\varphi(s))h(s)\,\mathrm{d}s\right\}.
\end{equation}
\end{theorem}

\begin{lemma}[A Priori Energy Estimate]
\label{lem:apriori}
For every $p \ge 2$, there exists $C_{p,T} > 0$ independent of $\eps \in (0,1)$ such that $\sup_{t \in [0,T]} \E\big[|Y_t^{\eps}|^p\big] \le C_{p,T}(1 + |y_0|^p)$.
\end{lemma}

\begin{proof}
Applying It\^o's formula to $|Y_t^{\eps}|^2$ and using the dissipativity condition in Assumption~\ref{ass:dissipative}, we obtain
\begin{align}
  \frac{\mathrm{d}}{\mathrm{d}t}\E|Y_t^{\eps}|^2
  &= \frac{1}{\delta(\eps)}\,\E\Big[2\langle Y_t^{\eps}, f(X_t^{\eps}, Y_t^{\eps})\rangle + \norm{g(X_t^{\eps}, Y_t^{\eps})}_{\mathrm{HS}}^2\Big] \nonumber\\
  &\le -\frac{\lambda}{2\delta(\eps)}\,\E|Y_t^{\eps}|^2 + \frac{C}{\delta(\eps)}. \label{eq:gronwall}
\end{align}
Applying Gr\"onwall's inequality to~\eqref{eq:gronwall} yields the uniform moment bound.
\end{proof}

\section*{Declaration of Competing Interest}
The authors declare that they have no known competing financial interests or personal relationships that could have appeared to influence the work reported in this paper.

\section*{Acknowledgments}
This work was supported by the National Natural Science Foundation of China.

% 投稿时可改为 \bibliographystyle{elsarticle-num}
\bibliographystyle{plain}
\bibliography{refs}
\end{document}
""",
            "refs.bib": r"""@book{freidlin2012random,
  title     = {Random Perturbations of Dynamical Systems},
  author    = {Freidlin, Mark I. and Wentzell, Alexander D.},
  edition   = {3rd},
  year      = {2012},
  publisher = {Springer}
}
@book{dupuis1997weak,
  title     = {A Weak Convergence Approach to the Theory of Large Deviations},
  author    = {Dupuis, Paul and Ellis, Richard S.},
  year      = {1997},
  publisher = {John Wiley \& Sons}
}
""",
        },
    },
    "springer_math": {
        "id": "springer_math",
        "name": "Springer 斯普林格数学期刊 (Math. Ann. / PTRF / ARMA)",
        "category": "数学期刊",
        "badge": "Springer · svjour3/sn-jnl",
        "preview_kind": "single_col",
        "description": "斯普林格数学期刊标准版式（适配 Mathematische Annalen / PTRF / ARMA / J. Stat. Phys.），含定理体系、多行推导、MSC 2020 与声明模块",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""% Springer Mathematics Journal Template (Math. Ann. / PTRF / ARMA / Calc. Var.)
% Tip: Compiles cleanly out-of-the-box; for Springer Nature submission replace with \documentclass[sn-mathphys-num]{sn-jnl}.
\documentclass[11pt,a4paper]{article}
\usepackage[margin=2.6cm]{geometry}
\usepackage{amsmath,amssymb,amsthm,mathtools}
\usepackage{enumitem}
\usepackage{xcolor}
\usepackage[colorlinks=true,citecolor=teal!75!black,linkcolor=blue!65!black,urlcolor=blue!65!black]{hyperref}

\numberwithin{equation}{section}

\theoremstyle{plain}
\newtheorem{theorem}{Theorem}[section]
\newtheorem{proposition}[theorem]{Proposition}
\newtheorem{lemma}[theorem]{Lemma}
\newtheorem{corollary}[theorem]{Corollary}

\theoremstyle{definition}
\newtheorem{definition}[theorem]{Definition}
\newtheorem{example}[theorem]{Example}

\theoremstyle{remark}
\newtheorem{remark}[theorem]{Remark}

\newcommand{\R}{\mathbb{R}}
\newcommand{\N}{\mathbb{N}}
\newcommand{\dd}{\,\mathrm{d}}

\title{\Large\textbf{Global Regularity and Decay Estimates for Dissipative Nonlinear PDEs}}
\author{First Author$^{1}$ \and Second Author$^{2,*}$\\[6pt]
\small $^1$ Department of Mathematics, Institute A, City, Country\\
\small $^2$ School of Mathematical Sciences, University B, City, Country\\
\small $^*$ Corresponding author: \texttt{author@math.example.edu}}
\date{\small Received: date / Accepted: date}

\begin{document}
\maketitle

\begin{abstract}
We investigate global-in-time regularity and algebraic decay rates for weak solutions to a class of dissipative nonlinear partial differential equations in critical Sobolev spaces. By constructing a refined Littlewood--Paley energy functional, we derive sharp commutator estimates that close the bootstrap argument under small initial data.
\end{abstract}

\noindent\textbf{Keywords:} Global regularity $\cdot$ Critical Sobolev spaces $\cdot$ Energy estimates $\cdot$ Commutator bounds.\\[2pt]
\textbf{Mathematics Subject Classification (2020):} 35B65 $\cdot$ 35Q30 $\cdot$ 42B25.

\section{Introduction and Main Theorem}
\label{sec:intro}
Let $d \ge 2$ and consider the Cauchy problem on $\R^d$:
\begin{equation}
\label{eq:pde}
  \partial_t u + (-\Delta)^{\alpha} u + \nabla \cdot F(u) = 0, \qquad u|_{t=0} = u_0,
\end{equation}
where $\alpha \in (\frac{1}{2}, 1]$ and $F \in C^\infty(\R; \R^d)$ satisfies $F(0)=0$. Building on the classical framework of~\cite{evans2010pde}, our main result establishes global existence and decay in the homogeneous Sobolev space $\dot{H}^{s_c}(\R^d)$ with critical index $s_c = \frac{d}{2} + 1 - 2\alpha$.

\begin{theorem}[Global Well-Posedness]
\label{thm:global}
Let $\alpha \in (\frac{1}{2}, 1]$ and $s > s_c$. There exists $\eta_0 > 0$ such that whenever $\|u_0\|_{\dot{H}^{s_c}} \le \eta_0$, problem~\eqref{eq:pde} admits a unique global solution $u \in C([0,\infty); H^s(\R^d)) \cap L^2(0,\infty; \dot{H}^{s+\alpha}(\R^d))$ satisfying
\begin{equation}
\label{eq:energy}
  \|u(t)\|_{H^s}^2 + \int_0^t \|\Lambda^\alpha u(\tau)\|_{H^s}^2 \dd\tau \le C \|u_0\|_{H^s}^2 \qquad \forall t \ge 0.
\end{equation}
\end{theorem}

\section{Commutator Estimates and Proof of Theorem~\ref{thm:global}}
\label{sec:proof}
\begin{lemma}[Kato--Ponce Commutator Bound]
\label{lem:comm}
For every $s > 0$, there exists $C_s > 0$ such that
\[
  \big\|\Lambda^s (fg) - f\Lambda^s g\big\|_{L^2}
  \le C_s \Big(\|\nabla f\|_{L^\infty}\|\Lambda^{s-1} g\|_{L^2} + \|\Lambda^s f\|_{L^2}\|g\|_{L^\infty}\Big).
\]
\end{lemma}

\begin{proof}[Proof of Theorem~\ref{thm:global}]
Taking the $L^2$-inner product of~\eqref{eq:pde} with $\Lambda^{2s} u$ and integrating by parts yields
\begin{align}
  \frac{1}{2}\frac{\dd}{\dd t}\|u\|_{\dot{H}^s}^2 + \|\Lambda^{s+\alpha} u\|_{L^2}^2
  &= -\big\langle \Lambda^s \nabla\cdot F(u),\, \Lambda^s u \big\rangle \nonumber\\
  &\le C \|u\|_{\dot{H}^{s_c}}\, \|\Lambda^{s+\alpha} u\|_{L^2}^2, \label{eq:step}
\end{align}
where we applied Lemma~\ref{lem:comm} together with Sobolev embedding. Choosing $\eta_0 \le (2C)^{-1}$ absorbs the right-hand side of~\eqref{eq:step} into the dissipation term and completes the proof of~\eqref{eq:energy}.
\end{proof}

\section*{Declarations}
\textbf{Funding:} Supported by Grant No.~XXXX.\\
\textbf{Conflict of interest:} The authors declare no competing interests.\\
\textbf{Data availability:} Data sharing is not applicable to this article as no datasets were generated or analysed.

% 投稿时可改为 \bibliographystyle{sn-mathphys-num} 或 spmpsci
\bibliographystyle{plain}
\bibliography{refs}
\end{document}
""",
            "refs.bib": r"""@book{evans2010pde,
  title     = {Partial Differential Equations},
  author    = {Evans, Lawrence C.},
  edition   = {2nd},
  year      = {2010},
  publisher = {American Mathematical Society}
}
""",
        },
    },
    "ams_math": {
        "id": "ams_math",
        "name": "AMS 数学论文与 arXiv 预印本 (amsart)",
        "category": "数学期刊",
        "badge": "AMS · 原生 amsart",
        "preview_kind": "single_col",
        "description": "纯数学/概率/分析/几何最经典的原生 amsart 模板，含完整定理编号、MSC 2020 分类、作者单位页脚与 \\qedhere 证明格式",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[11pt,reqno]{amsart}
\usepackage[margin=2.8cm]{geometry}
\usepackage{amsmath,amssymb,amsthm,mathtools}
\usepackage{xcolor}
\usepackage[colorlinks=true,citecolor=blue!65!black,linkcolor=blue!65!black,urlcolor=blue!65!black]{hyperref}

\numberwithin{equation}{section}

\theoremstyle{plain}
\newtheorem{theorem}{Theorem}[section]
\newtheorem{lemma}[theorem]{Lemma}
\newtheorem{proposition}[theorem]{Proposition}
\newtheorem{corollary}[theorem]{Corollary}

\theoremstyle{definition}
\newtheorem{definition}[theorem]{Definition}

\theoremstyle{remark}
\newtheorem{remark}[theorem]{Remark}

\newcommand{\R}{\mathbb{R}}
\newcommand{\C}{\mathbb{C}}
\newcommand{\Z}{\mathbb{Z}}
\newcommand{\dd}{\,\mathrm{d}}

\title[Spectral Gap and Concentration]{Spectral Gap Estimates on Weighted Riemannian Manifolds}

\author{Author Name}
\address{Department of Mathematics, Research University, City, Country}
\email{researcher@math.example.edu}

\subjclass[2020]{Primary 58J50; Secondary 35P15, 60J60}
\keywords{Spectral gap, Bakry--\'Emery curvature, Poincar\'e inequality}

\begin{document}

\begin{abstract}
We prove a sharp lower bound for the first nontrivial Neumann eigenvalue of the weighted Laplacian $L = \Delta - \nabla V \cdot \nabla$ on compact manifolds with nonnegative Bakry--\'Emery Ricci curvature.
\end{abstract}

\maketitle

\section{Introduction}
\label{sec:intro}
Let $(M, g)$ be a $d$-dimensional compact connected Riemannian manifold equipped with the weighted probability measure $\dd\mu = Z^{-1} e^{-V}\dd\mathrm{vol}_g$, where $V \in C^2(M)$. Following~\cite{bakry2014analysis}, the symmetric diffusion operator $L = \Delta - \nabla V \cdot \nabla$ satisfies the integration-by-parts identity
\begin{equation}
\label{eq:ibp}
  \int_M f (-Lg)\dd\mu = \int_M \langle \nabla f, \nabla g\rangle \dd\mu \qquad \forall f, g \in C^\infty(M).
\end{equation}

\section{Main Theorem and Proof}
\label{sec:main}
\begin{theorem}[Poincar\'e Inequality]
\label{thm:poincare}
Suppose the Bakry--\'Emery curvature tensor satisfies $\mathrm{Ric}_V \coloneqq \mathrm{Ric} + \mathrm{Hess}\,V \ge \kappa g$ for some $\kappa > 0$. Then for every $f \in H^1(M,\mu)$ with $\int_M f\dd\mu = 0$,
\begin{equation}
\label{eq:poincare}
  \int_M f^2 \dd\mu \le \frac{1}{\kappa} \int_M |\nabla f|^2 \dd\mu.
\end{equation}
\end{theorem}

\begin{proof}
Let $P_t = e^{tL}$ be the Markov semigroup generated by $L$. By the Bochner--Bakry--\'Emery formula, $\Gamma_2(f) = |\mathrm{Hess}\,f|_{\mathrm{HS}}^2 + \mathrm{Ric}_V(\nabla f, \nabla f) \ge \kappa |\nabla f|^2$, which implies the gradient bound $|\nabla P_t f|^2 \le e^{-2\kappa t} P_t(|\nabla f|^2)$. Integrating along the semigroup from $t=0$ to $\infty$ gives
\begin{equation*}
  \mathrm{Var}_\mu(f)
  = -\int_0^\infty \frac{\dd}{\dd t}\int_M (P_t f)^2 \dd\mu \dd t
  = 2\int_0^\infty \int_M |\nabla P_t f|^2 \dd\mu \dd t
  \le \frac{1}{\kappa}\int_M |\nabla f|^2 \dd\mu. \qedhere
\end{equation*}
\end{proof}

\begin{remark}
Equality in~\eqref{eq:poincare} is attained for linear coordinate functions in the standard Gaussian space $(\R^d, \gamma_d)$ with $V(x) = \frac{\kappa}{2}|x|^2$.
\end{remark}

\bibliographystyle{amsplain}
\bibliography{refs}
\end{document}
""",
            "refs.bib": r"""@book{bakry2014analysis,
  title     = {Analysis and Geometry of Markov Diffusion Operators},
  author    = {Bakry, Dominique and Gentil, Ivan and Ledoux, Michel},
  year      = {2014},
  publisher = {Springer}
}
""",
        },
    },
    "siam_math": {
        "id": "siam_math",
        "name": "SIAM 应用与计算数学期刊 (SIAP / SINUM / SICON)",
        "category": "数学期刊",
        "badge": "SIAM · 收敛性分析",
        "preview_kind": "single_col",
        "description": "SIAM 应用数学、数值分析与控制论期刊版式，包含理论收敛阶定理与数值误差阶 booktabs 三线表",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""% SIAM Journal Template (SIAP / SINUM / SICON / SIMAX)
% Tip: Compiles cleanly out-of-the-box; on submission switch to \documentclass[review]{siamart220329}.
\documentclass[11pt]{article}
\usepackage[margin=2.5cm]{geometry}
\usepackage{amsmath,amssymb,amsthm,mathtools}
\usepackage{booktabs}
\usepackage{xcolor}
\usepackage[colorlinks=true,citecolor=blue!65!black,linkcolor=blue!65!black]{hyperref}

\numberwithin{equation}{section}
\newtheorem{theorem}{Theorem}[section]
\newtheorem{lemma}[theorem]{Lemma}
\newtheorem{proposition}[theorem]{Proposition}

\title{\Large\textbf{Structure-Preserving Schemes for Hamiltonian PDEs}}
\author{Author One\thanks{Department of Applied Mathematics (\texttt{one@example.edu}).} \and Author Two\thanks{School of Computational Mathematics (\texttt{two@example.edu}).}}
\date{}

\begin{document}
\maketitle

\begin{abstract}
We design a second-order energy-preserving finite difference discretization for nonlinear Hamiltonian partial differential equations and establish optimal $L^2$ error estimates under minimal regularity assumptions.
\end{abstract}

\noindent\textbf{Key words.} Structure-preserving schemes, energy conservation, convergence analysis.\\
\textbf{MSC codes.} 65M06, 65M12, 35Q55.

\section{Numerical Scheme and Convergence Theorem}
\label{sec:scheme}
Let $h = L/N$ and $\tau > 0$ denote the spatial mesh size and time step. Following the geometric integration framework of~\cite{hairer2006geometric}, we discretize $u_t = \mathcal{J} \frac{\delta \mathcal{H}}{\delta u}$ via the midpoint-SAV scheme, yielding discrete energy conservation $\mathcal{H}_h(u^{n+1}) = \mathcal{H}_h(u^n)$.

\begin{theorem}[Optimal Convergence Rate]
\label{thm:conv}
Assume the exact solution satisfies $u \in C^3([0,T]; H^4)$. For sufficiently small $\tau$ and $h$, the numerical solution satisfies
\begin{equation}
\label{eq:err}
  \max_{0 \le n \le T/\tau} \|u(\cdot, t_n) - u^n\|_{\ell^2_h} \le C(\tau^2 + h^2).
\end{equation}
\end{theorem}

\section{Numerical Verification}
Table~\ref{tab:rates} confirms the second-order convergence rate predicted by Theorem~\ref{thm:conv}.

\begin{table}[htbp]
\centering
\caption{Spatial $L^2$ errors and empirical convergence orders at $T=1.0$.}
\label{tab:rates}
\begin{tabular}{cccc}
\toprule
$N$ & $h$ & $\|e^N\|_{\ell^2_h}$ & Order \\
\midrule
64  & $1.56\times 10^{-2}$ & $4.12\times 10^{-3}$ & --- \\
128 & $7.81\times 10^{-3}$ & $1.04\times 10^{-3}$ & 1.99 \\
256 & $3.91\times 10^{-3}$ & $2.61\times 10^{-4}$ & 2.00 \\
\bottomrule
\end{tabular}
\end{table}

% 投稿时可改为 \bibliographystyle{siamplain}
\bibliographystyle{plain}
\bibliography{refs}
\end{document}
""",
            "refs.bib": r"""@book{hairer2006geometric,
  title     = {Geometric Numerical Integration},
  author    = {Hairer, Ernst and Lubich, Christian and Wanner, Gerhard},
  edition   = {2nd},
  year      = {2006},
  publisher = {Springer}
}
""",
        },
    },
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
    "beamer_modern": {
        "id": "beamer_modern",
        "name": "极简现代学术报告 (Metropolis 极简风 · 16:9)",
        "category": "演示文稿",
        "badge": "16:9 · 极简现代",
        "preview_kind": "slides_modern",
        "description": "科研会议最受欢迎的 Metropolis 极简留白宽屏风格（深石板灰顶栏 + 琥珀色分隔线 + 衬线数学公式），纯原生 Beamer 零字体报错",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""% Minimalist Modern 16:9 Academic Beamer (Metropolis-inspired, zero external font deps)
% Tip: If Fira fonts & beamertheme-metropolis are installed, you may also use \usetheme{metropolis}.
\documentclass[aspectratio=169,11pt]{beamer}
\usetheme{default}
\usefonttheme[onlymath]{serif}
\setbeamertemplate{navigation symbols}{}

\usepackage{amsmath,amssymb,amsthm,mathtools}
\usepackage{booktabs}
\usepackage{xcolor}

% Metropolis-inspired palette
\definecolor{mSlate}{HTML}{23373B}
\definecolor{mAccent}{HTML}{EB811B}
\definecolor{mBg}{HTML}{FAFAFA}
\definecolor{mSoft}{HTML}{EFF2F3}

\setbeamercolor{background canvas}{bg=mBg}
\setbeamercolor{normal text}{fg=mSlate}
\setbeamercolor{frametitle}{bg=mSlate,fg=white}
\setbeamercolor{title}{fg=mSlate}
\setbeamercolor{subtitle}{fg=mSlate!75}
\setbeamercolor{structure}{fg=mSlate}
\setbeamercolor{alerted text}{fg=mAccent}
\setbeamercolor{block title}{bg=mSoft,fg=mSlate}
\setbeamercolor{block body}{bg=mSoft!45,fg=mSlate}
\setbeamercolor{block title alerted}{bg=mAccent!18,fg=mSlate}
\setbeamercolor{block body alerted}{bg=mAccent!8,fg=mSlate}

\setbeamertemplate{frametitle}{%
  \nointerlineskip%
  \begin{beamercolorbox}[wd=\paperwidth,ht=2.4em,dp=0.9em,leftskip=1.2em]{frametitle}%
    \usebeamerfont{frametitle}\insertframetitle%
  \end{beamercolorbox}%
  \nointerlineskip%
  {\color{mAccent}\rule{\paperwidth}{1.2pt}}%
}
\setbeamertemplate{footline}{%
  \hfill\usebeamerfont{page number in head/foot}\color{mSlate!60}%
  \insertframenumber\,/\,\inserttotalframenumber\hspace{1.2em}\vspace{0.6em}%
}

\newcommand{\R}{\mathbb{R}}
\newcommand{\E}{\mathbb{E}}

\title{Sharp Convergence Rates for Multiscale Diffusions}
\subtitle{International Conference on Stochastic Analysis}
\author{Author Name}
\institute{Department of Mathematics, Research University}
\date{\today}

\begin{document}

\begin{frame}[plain]
  \vspace{2.2em}
  {\LARGE\bfseries\color{mSlate}\inserttitle}\\[0.5em]
  {\color{mAccent}\rule{0.92\textwidth}{1.5pt}}\\[0.9em]
  {\large\color{mSlate!75}\insertsubtitle}\\[2.2em]
  {\normalsize\insertauthor}\\[0.3em]
  {\small\color{mSlate!65}\insertinstitute \quad $\cdot$ \quad \insertdate}
\end{frame}

\begin{frame}{Problem Setup}
  Consider the slow--fast stochastic differential equation on $\R^d \times \R^m$:
  \[
    \begin{cases}
      \mathrm{d}X_t^\varepsilon = b(X_t^\varepsilon, Y_t^\varepsilon)\,\mathrm{d}t + \sigma(X_t^\varepsilon)\,\mathrm{d}W_t,\\
      \mathrm{d}Y_t^\varepsilon = \dfrac{1}{\varepsilon} f(X_t^\varepsilon, Y_t^\varepsilon)\,\mathrm{d}t + \dfrac{1}{\sqrt{\varepsilon}} g(X_t^\varepsilon, Y_t^\varepsilon)\,\mathrm{d}B_t.
    \end{cases}
  \]
  \vspace{0.5em}
  \begin{alertblock}{Central Question}
    What is the optimal strong $L^p$ convergence rate of $X_t^\varepsilon$ to the averaged limit $\bar{X}_t$ as $\varepsilon \to 0^+$?
  \end{alertblock}
\end{frame}

\begin{frame}{Main Theorem}
  \begin{theorem}[Optimal Strong Averaging Rate]
    Under uniform dissipativity of the fast variable and H\"older regularity of $(b, \sigma)$, there exists $C_T > 0$ independent of $\varepsilon$ such that
    \[
      \sup_{t \in [0,T]} \big(\E|X_t^\varepsilon - \bar{X}_t|^p\big)^{1/p} \le C_T \sqrt{\varepsilon}.
    \]
  \end{theorem}
  \vspace{0.6em}
  \textbf{Key Ingredients of the Proof:}
  \begin{itemize}
    \item Poisson equation regularization for the frozen generator $\mathcal{L}_2^x$. \pause
    \item Uniform exponential ergodicity of the invariant measure $\mu^x(\mathrm{d}y)$. \pause
    \item Quantitative It\^o--Tanaka trick to absorb the singular $\varepsilon^{-1}$ drift.
  \end{itemize}
\end{frame}

\begin{frame}{Summary \& Open Problems}
  \begin{columns}[T]
    \begin{column}{0.48\textwidth}
      \begin{block}{Contributions}
        \begin{itemize}
          \item Sharp order $\mathcal{O}(\varepsilon^{1/2})$ in strong $L^p$.
          \item Relaxed non-Lipschitz drift conditions.
          \item Extends to SPDEs on Hilbert spaces.
        \end{itemize}
      \end{block}
    \end{column}
    \begin{column}{0.48\textwidth}
      \begin{block}{Future Directions}
        \begin{itemize}
          \item Singular McKean--Vlasov interactions.
          \item Moderate \& large deviation regimes.
          \item Fully coupled diffusion $\sigma(x,y)$.
        \end{itemize}
      \end{block}
    \end{column}
  \end{columns}
  \vspace{1.2em}
  \centering{\large\bfseries\color{mSlate} Thank you for your attention!}
\end{frame}

\end{document}
""",
        },
    },
    "beamer_slides": {
        "id": "beamer_slides",
        "name": "经典数学学术报告 Beamer (Madrid · 16:9)",
        "category": "演示文稿",
        "badge": "16:9 · Madrid",
        "preview_kind": "slides",
        "description": "Beamer 最经典的 Madrid 宽屏数学报告模板，带底部作者/标题/页码三栏栏、定理块、分步证明动画与数值收敛阶表格",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[aspectratio=169,11pt]{beamer}
\usetheme{Madrid}
\usecolortheme{default}
\usefonttheme[onlymath]{serif}
\setbeamertemplate{navigation symbols}{}

\usepackage{amsmath,amssymb,amsthm}
\usepackage{booktabs}

\title[Energy-Preserving PDEs]{Structure-Preserving Methods for Nonlinear PDEs}
\subtitle{Department Colloquium \& Research Talk}
\author{Author Name}
\institute[Math Dept]{School of Mathematical Sciences}
\date{\today}

\begin{document}

\begin{frame}
  \titlepage
\end{frame}

\begin{frame}{Outline}
  \tableofcontents
\end{frame}

\section{Motivation \& Formulation}
\begin{frame}{Hamiltonian PDE Formulation}
  \begin{columns}[T]
    \begin{column}{0.52\textwidth}
      \textbf{Physical Invariants:}
      \begin{itemize}
        \item Mass conservation: $\mathcal{M}(u(t)) = \mathcal{M}(u_0)$.
        \item Energy conservation: $\mathcal{H}(u(t)) = \mathcal{H}(u_0)$.
        \item Goal: preserve both at the discrete level with optimal accuracy.
      \end{itemize}
    \end{column}
    \begin{column}{0.45\textwidth}
      \begin{block}{Governing Equation}
        \[
          \partial_t u = \mathcal{J}\,\frac{\delta \mathcal{H}}{\delta u}, \qquad u|_{t=0} = u_0.
        \]
      \end{block}
    \end{column}
  \end{columns}
\end{frame}

\section{Main Result \& Proof Sketch}
\begin{frame}{Optimal Error Estimate}
  \begin{theorem}[Second-Order Convergence]
    Suppose $u \in C^3([0,T]; H^4(\Omega))$. Then for sufficiently small $(\tau, h)$, the midpoint-SAV scheme satisfies
    \[
      \max_{0 \le n \le N} \|u(\cdot, t_n) - u^n\|_{\ell^2_h} \le C(\tau^2 + h^2).
    \]
  \end{theorem}
  \pause
  \begin{alertblock}{Proof Idea}
    \begin{enumerate}
      \item Discrete energy law yields uniform $H^1_h$ a priori stability.
      \item Discrete Gr\"onwall inequality closes the error recursion.
    \end{enumerate}
  \end{alertblock}
\end{frame}

\section{Numerical Experiments}
\begin{frame}{Empirical Convergence Orders}
  \begin{table}
    \centering
    \begin{tabular}{cccc}
      \toprule
      $N$ & $h$ & $\|e^N\|_{\ell^2_h}$ & Order \\
      \midrule
      64  & $1.56\times 10^{-2}$ & $4.12\times 10^{-3}$ & --- \\
      128 & $7.81\times 10^{-3}$ & $1.04\times 10^{-3}$ & $1.99$ \\
      256 & $3.91\times 10^{-3}$ & $2.61\times 10^{-4}$ & $\mathbf{2.00}$ \\
      \bottomrule
    \end{tabular}
  \end{table}
\end{frame}

\end{document}
""",
        },
    },
    "beamer_warsaw": {
        "id": "beamer_warsaw",
        "name": "数学讨论班与会议报告 (Warsaw 顶部导航)",
        "category": "演示文稿",
        "badge": "顶部导航 · Warsaw",
        "preview_kind": "slides_nav",
        "description": "纯数学讨论班（Seminar）与学术会议最经典的 Warsaw 主题，自带顶部章节进度导航、章节过渡目录页与分步定理推导",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[aspectratio=169,11pt]{beamer}
\usetheme{Warsaw}
\usecolortheme{whale}
\usefonttheme[onlymath]{serif}
\setbeamertemplate{navigation symbols}{}

\usepackage{amsmath,amssymb,amsthm,mathtools}

\AtBeginSection[]{
  \begin{frame}{Outline}
    \tableofcontents[currentsection]
  \end{frame}
}

\title[Spectral Gap Seminar]{Spectral Gap Inequalities on Weighted Manifolds}
\author{Speaker Name}
\institute{Analysis \& Geometry Seminar}
\date{\today}

\begin{document}

\begin{frame}
  \titlepage
\end{frame}

\section{Background}
\begin{frame}{Weighted Laplacian and Curvature}
  Let $(M, g)$ be a compact Riemannian manifold with probability measure $\mathrm{d}\mu = Z^{-1} e^{-V}\,\mathrm{d}\mathrm{vol}_g$.
  \begin{definition}[Bakry--\'Emery Ricci Tensor]
    \[
      \mathrm{Ric}_V \coloneqq \mathrm{Ric} + \mathrm{Hess}\,V.
    \]
  \end{definition}
  The symmetric diffusion operator $L = \Delta - \nabla V \cdot \nabla$ satisfies
  \[
    \int_M f(-Lg)\,\mathrm{d}\mu = \int_M \langle \nabla f, \nabla g \rangle\,\mathrm{d}\mu.
  \]
\end{frame}

\section{Main Theorem}
\begin{frame}{Poincar\'e Inequality via Semigroup Interpolation}
  \begin{theorem}
    If $\mathrm{Ric}_V \ge \kappa g$ for some $\kappa > 0$, then for every $f \in H^1(M,\mu)$,
    \[
      \mathrm{Var}_\mu(f) \le \frac{1}{\kappa} \int_M |\nabla f|^2\,\mathrm{d}\mu.
    \]
  \end{theorem}
  \pause
  \begin{proof}[Proof Sketch]
    By Bochner's formula, $|\nabla P_t f|^2 \le e^{-2\kappa t} P_t(|\nabla f|^2)$. Integrating $\frac{\mathrm{d}}{\mathrm{d}t}\int_M (P_t f)^2\,\mathrm{d}\mu = -2\int_M |\nabla P_t f|^2\,\mathrm{d}\mu$ over $t \in [0,\infty)$ gives the sharp constant $1/\kappa$.
  \end{proof}
\end{frame}

\section{Applications}
\begin{frame}{Concentration of Measure}
  \begin{corollary}[Exponential Integrability]
    Every $1$-Lipschitz function $F : M \to \mathbb{R}$ satisfies exponential tail decay around $\int_M F\,\mathrm{d}\mu$.
  \end{corollary}
  \vspace{0.8em}
  \begin{itemize}
    \item Sharpness attained on the Gaussian space $(\mathbb{R}^d, \gamma_d)$.
    \item Natural extension to Log-Sobolev inequalities under the same curvature bound.
  \end{itemize}
\end{frame}

\end{document}
""",
        },
    },
    "beamer_cambridge": {
        "id": "beamer_cambridge",
        "name": "经典红白学术答辩 / Colloquium (CambridgeUS)",
        "category": "演示文稿",
        "badge": "16:9 · CambridgeUS",
        "preview_kind": "slides_crimson",
        "description": "欧美高校数学系求职报告、Colloquium 与博士答辩经典红白配色主题（CambridgeUS），庄重清晰、层级分明",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[aspectratio=169,11pt]{beamer}
\usetheme{CambridgeUS}
\usefonttheme[onlymath]{serif}
\setbeamertemplate{navigation symbols}{}

\usepackage{amsmath,amssymb,amsthm}
\usepackage{booktabs}

\title[Global Regularity of PDEs]{Global Regularity for Critical Dissipative Equations}
\subtitle{Ph.D.\ Thesis Defense / Job Talk}
\author{Candidate Name}
\institute[Univ. Math]{Department of Mathematics, University}
\date{\today}

\begin{document}

\begin{frame}
  \titlepage
\end{frame}

\section{Introduction}
\begin{frame}{Critical Scaling and Motivation}
  Consider the fractional dissipative equation on $\mathbb{R}^d$:
  \[
    \partial_t u + (-\Delta)^\alpha u + \nabla \cdot F(u) = 0, \qquad \alpha \in (\tfrac{1}{2}, 1].
  \]
  \begin{block}{Scaling Invariance}
    The equation is invariant under $u_\lambda(t,x) = \lambda^{2\alpha - 1} u(\lambda^{2\alpha} t, \lambda x)$, selecting the critical Sobolev index $s_c = \frac{d}{2} + 1 - 2\alpha$.
  \end{block}
\end{frame}

\section{Main Results}
\begin{frame}{Global Well-Posedness and Decay}
  \begin{theorem}[Main Result]
    There exists $\eta_0 > 0$ such that for $\|u_0\|_{\dot{H}^{s_c}} \le \eta_0$, the solution exists globally and obeys
    \[
      \|u(t)\|_{H^s}^2 + \int_0^t \|\Lambda^\alpha u(\tau)\|_{H^s}^2\,\mathrm{d}\tau \le C \|u_0\|_{H^s}^2.
    \]
  \end{theorem}
  \pause
  \begin{exampleblock}{Key Technique}
    Sharp Kato--Ponce commutator bounds combined with Littlewood--Paley dyadic decomposition.
  \end{exampleblock}
\end{frame}

\section{Conclusion}
\begin{frame}{Concluding Remarks}
  \begin{itemize}
    \item Established global regularity in the critical space $\dot{H}^{s_c}(\mathbb{R}^d)$.
    \item Obtained sharp algebraic time-decay rates as $t \to \infty$.
    \item Future work: supercritical regime $\alpha < \frac{1}{2}$ and stochastic forcing.
  \end{itemize}
  \vspace{1em}
  \centering\textbf{Thank you! Questions and comments are welcome.}
\end{frame}

\end{document}
""",
        },
    },
    "beamer_zh_defense": {
        "id": "beamer_zh_defense",
        "name": "中文组会与学位答辩 Beamer (XeLaTeX)",
        "category": "演示文稿",
        "badge": "16:9 · 中文答辩",
        "preview_kind": "slides",
        "description": "专为中文数学组会、开题报告、中期考核与硕博论文答辩设计的 16:9 模板（自动调用 XeLaTeX + ctex），含章节目录高亮与致谢页",
        "main_file": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[aspectratio=169,11pt]{beamer}
\usepackage[UTF8]{ctex}
\usetheme{Madrid}
\usecolortheme{seahorse}
\usefonttheme[onlymath]{serif}
\setbeamertemplate{navigation symbols}{}

\usepackage{amsmath,amssymb,amsthm}
\usepackage{booktabs}

\AtBeginSection[]{
  \begin{frame}{报告提纲}
    \tableofcontents[currentsection]
  \end{frame}
}

\title[学位论文答辩]{非线性随机偏微分方程的渐近分析与大偏差原理}
\subtitle{硕士 / 博士学位论文答辩报告}
\author{答辩人：张三 \quad 导师：李四 教授}
\institute[数学科学学院]{某大学数学科学学院}
\date{\today}

\begin{document}

\begin{frame}
  \titlepage
\end{frame}

\begin{frame}{目录}
  \tableofcontents
\end{frame}

\section{研究背景与问题提出}
\begin{frame}{研究动机}
  \begin{itemize}
    \item 多尺度随机动力系统广泛存在于统计物理、流体力学与金融数学中。
    \item 现有文献通常要求快变量系数满足全局 Lipschitz 条件。
    \item \textbf{本文目标}：在弱耗散、非 Lipschitz 条件下建立精确的大偏差原理（LDP）。
  \end{itemize}
  \vspace{0.6em}
  \begin{block}{核心方程}
    \[
      \mathrm{d}X_t^\varepsilon = b(X_t^\varepsilon, Y_t^\varepsilon)\,\mathrm{d}t + \sqrt{\varepsilon}\,\sigma(X_t^\varepsilon)\,\mathrm{d}W_t.
    \]
  \end{block}
\end{frame}

\section{主要定理与证明思路}
\begin{frame}{主要理论结果}
  \begin{block}{定理 1（大偏差原理）}
    在耗散假设与尺度分离条件 $\delta(\varepsilon)/\varepsilon \to 0$ 下，$\{X^\varepsilon\}_{\varepsilon > 0}$ 在 $C([0,T]; \mathbb{R}^d)$ 上满足速率函数为 $I(\varphi)$ 的大偏差原理。
  \end{block}
  \pause
  \begin{alertblock}{证明关键步骤}
    \begin{enumerate}
      \item 利用弱收敛方法将 LDP 转化为受控骨架方程的紧性与收敛性。
      \item 构造时间离散逼近，结合不变测度 $\mu^x$ 证明平均化误差收敛。
    \end{enumerate}
  \end{alertblock}
\end{frame}

\section{总结与致谢}
\begin{frame}{总结与展望}
  \begin{columns}[T]
    \begin{column}{0.52\textwidth}
      \textbf{主要创新点：}
      \begin{itemize}
        \item 放宽了传统全局 Lipschitz 限制。
        \item 给出显式速率函数与一致矩估计。
      \end{itemize}
    \end{column}
    \begin{column}{0.44\textwidth}
      \begin{block}{后续工作}
        推广至带跳跃噪声（L\'evy 过程）的多尺度 SPDE 系统。
      \end{block}
    \end{column}
  \end{columns}
  \vspace{1.5em}
  \centering{\Large\bfseries 感谢各位评审专家聆听，敬请批评指正！}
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
