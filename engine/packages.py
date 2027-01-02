"""Intelligent LaTeX Package Dependency Resolver & Auto-Injector.

Scans a DocumentAST to detect missing packages, load-order conflicts,
and required TeX engine capabilities (e.g. XeLaTeX for CJK/fontspec).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .parser import DocumentAST


@dataclass(frozen=True)
class PackageSpec:
    name: str
    default_options: str = ""
    order: int = 50  # lower loads earlier; hyperref=80, cleveref=90
    requires_xelatex: bool = False
    description: str = ""


PACKAGE_SPECS: Dict[str, PackageSpec] = {
    "ctex": PackageSpec("ctex", "UTF8", order=10, requires_xelatex=True, description="中文排版支持"),
    "fontspec": PackageSpec("fontspec", "", order=12, requires_xelatex=True, description="现代系统字体支持"),
    "amsmath": PackageSpec("amsmath", "", order=20, description="AMS 高级数学环境与公式"),
    "amssymb": PackageSpec("amssymb", "", order=22, description="AMS 数学符号（如 \\mathbb）"),
    "amsthm": PackageSpec("amsthm", "", order=24, description="定理/证明环境"),
    "mathtools": PackageSpec("mathtools", "", order=25, description="amsmath 扩展宏包"),
    "bm": PackageSpec("bm", "", order=26, description="数学粗体向量 \\bm"),
    "graphicx": PackageSpec("graphicx", "", order=30, description="插图支持 \\includegraphics"),
    "subcaption": PackageSpec("subcaption", "", order=32, description="子图 subfigure 支持"),
    "float": PackageSpec("float", "", order=34, description="浮动体 [H] 强制定位"),
    "booktabs": PackageSpec("booktabs", "", order=35, description="学术三线表 \\toprule/\\midrule/\\bottomrule"),
    "multirow": PackageSpec("multirow", "", order=36, description="表格跨行 \\multirow"),
    "tabularx": PackageSpec("tabularx", "", order=37, description="自适应宽度表格 tabularx"),
    "longtable": PackageSpec("longtable", "", order=38, description="跨页长表格 longtable"),
    "xcolor": PackageSpec("xcolor", "", order=40, description="文本与高亮颜色支持"),
    "geometry": PackageSpec("geometry", "", order=42, description="页面边距设置"),
    "enumitem": PackageSpec("enumitem", "", order=44, description="列表样式定制"),
    "url": PackageSpec("url", "", order=46, description="URL 自动换行排版"),
    "siunitx": PackageSpec("siunitx", "", order=48, description="国际单位与科学计数法"),
    "algorithm": PackageSpec("algorithm", "", order=52, description="算法浮动体环境"),
    "algpseudocode": PackageSpec("algpseudocode", "", order=54, description="伪代码 algorithmic 环境"),
    "listings": PackageSpec("listings", "", order=56, description="源代码高亮环境"),
    "tikz": PackageSpec("tikz", "", order=60, description="矢量绘图 TikZ"),
    "tikz-cd": PackageSpec("tikz-cd", "", order=61, description="交换图宏包 tikz-cd"),
    "pgfplots": PackageSpec("pgfplots", "", order=62, description="数据图表 PGFPlots"),
    "natbib": PackageSpec("natbib", "", order=65, description="作者-年份引用 \\citep/\\citet"),
    "hyperref": PackageSpec("hyperref", "", order=80, description="超链接与 PDF 书签"),
    "cleveref": PackageSpec("cleveref", "", order=90, description="智能交叉引用 \\cref"),
}

# Command (without \) -> Package name
COMMAND_TO_PACKAGE: Dict[str, str] = {
    # amsmath
    "text": "amsmath",
    "eqref": "amsmath",
    "operatorname": "amsmath",
    "DeclareMathOperator": "amsmath",
    "dfrac": "amsmath",
    "tfrac": "amsmath",
    "binom": "amsmath",
    "substack": "amsmath",
    "numberwithin": "amsmath",
    "xrightarrow": "amsmath",
    "xleftarrow": "amsmath",
    "boxed": "amsmath",
    "overset": "amsmath",
    "underset": "amsmath",
    "iint": "amsmath",
    "iiint": "amsmath",
    "notag": "amsmath",
    "intertext": "amsmath",
    # amssymb
    "mathbb": "amssymb",
    "mathfrak": "amssymb",
    "leqslant": "amssymb",
    "geqslant": "amssymb",
    "lesssim": "amssymb",
    "gtrsim": "amssymb",
    "therefore": "amssymb",
    "because": "amssymb",
    "checkmark": "amssymb",
    "blacksquare": "amssymb",
    "square": "amssymb",
    "triangleq": "amssymb",
    "varnothing": "amssymb",
    "nsubseteq": "amssymb",
    # mathtools
    "coloneqq": "mathtools",
    "eqqcolon": "mathtools",
    "DeclarePairedDelimiter": "mathtools",
    # bm
    "bm": "bm",
    # amsthm
    "newtheorem": "amsthm",
    "theoremstyle": "amsthm",
    # graphicx
    "includegraphics": "graphicx",
    "resizebox": "graphicx",
    "scalebox": "graphicx",
    "rotatebox": "graphicx",
    # booktabs
    "toprule": "booktabs",
    "midrule": "booktabs",
    "bottomrule": "booktabs",
    "cmidrule": "booktabs",
    "addlinespace": "booktabs",
    # multirow
    "multirow": "multirow",
    # xcolor
    "textcolor": "xcolor",
    "colorbox": "xcolor",
    "fcolorbox": "xcolor",
    "definecolor": "xcolor",
    "color": "xcolor",
    "rowcolor": "xcolor",
    # hyperref
    "href": "hyperref",
    "hyperref": "hyperref",
    "autoref": "hyperref",
    "hypersetup": "hyperref",
    # url
    "url": "url",
    # cleveref
    "cref": "cleveref",
    "Cref": "cleveref",
    "crefrange": "cleveref",
    # siunitx
    "SI": "siunitx",
    "qty": "siunitx",
    "num": "siunitx",
    "unit": "siunitx",
    # geometry
    "geometry": "geometry",
    # listings
    "lstset": "listings",
    "lstinline": "listings",
    # natbib
    "citep": "natbib",
    "citet": "natbib",
    "citealp": "natbib",
    # tikz / pgfplots
    "tikz": "tikz",
    "usetikzlibrary": "tikz",
    "pgfplotsset": "pgfplots",
    # fontspec
    "setmainfont": "fontspec",
    "setsansfont": "fontspec",
    "setmonofont": "fontspec",
    # ctex
    "setCJKmainfont": "ctex",
    "songti": "ctex",
    "heiti": "ctex",
    "kaishu": "ctex",
    # algpseudocode
    "State": "algpseudocode",
    "Require": "algpseudocode",
    "Ensure": "algpseudocode",
    "For": "algpseudocode",
    "EndFor": "algpseudocode",
    "While": "algpseudocode",
    "EndWhile": "algpseudocode",
}

ENV_TO_PACKAGE: Dict[str, str] = {
    # amsmath
    "align": "amsmath",
    "align*": "amsmath",
    "gather": "amsmath",
    "gather*": "amsmath",
    "multline": "amsmath",
    "multline*": "amsmath",
    "flalign": "amsmath",
    "flalign*": "amsmath",
    "split": "amsmath",
    "cases": "amsmath",
    "pmatrix": "amsmath",
    "bmatrix": "amsmath",
    "Bmatrix": "amsmath",
    "vmatrix": "amsmath",
    "Vmatrix": "amsmath",
    "subequations": "amsmath",
    # amsthm
    "proof": "amsthm",
    # subcaption
    "subfigure": "subcaption",
    "subtable": "subcaption",
    # tabularx / longtable
    "tabularx": "tabularx",
    "longtable": "longtable",
    # algorithm / algpseudocode
    "algorithm": "algorithm",
    "algorithmic": "algpseudocode",
    # listings
    "lstlisting": "listings",
    # tikz / pgfplots
    "tikzpicture": "tikz",
    "tikzcd": "tikz-cd",
    "axis": "pgfplots",
}

# Classes that already provide certain packages
CLASS_IMPLIES: Dict[str, Set[str]] = {
    "ctexart": {"ctex", "xeCJK", "fontspec"},
    "ctexrep": {"ctex", "xeCJK", "fontspec"},
    "ctexbook": {"ctex", "xeCJK", "fontspec"},
    "ctexbeamer": {"ctex", "xeCJK", "fontspec", "xcolor", "graphicx", "hyperref", "amsmath"},
    "beamer": {"xcolor", "graphicx", "hyperref", "amsmath", "amsthm"},
    "acmart": {"amsmath", "booktabs", "graphicx", "hyperref", "xcolor", "natbib"},
}

# Packages that implicitly load other packages
PACKAGE_IMPLIES: Dict[str, Set[str]] = {
    "ctex": {"xeCJK", "fontspec"},
    "xeCJK": {"fontspec"},
    "mathtools": {"amsmath"},
    "amssymb": {"amsfonts"},
    "tikz": {"xcolor", "graphicx"},
    "tikz-cd": {"tikz", "xcolor", "graphicx"},
    "pgfplots": {"tikz", "xcolor", "graphicx"},
    "hyperref": {"url"},
    "subcaption": {"caption"},
    "color": {"xcolor"},  # treat color as satisfying basic \color/\textcolor
    "colortbl": {"xcolor"},
    "algorithm2e": {"algorithm", "algpseudocode"},
    "algorithmicx": {"algpseudocode"},
    "CJKutf8": {"ctex"},
}


@dataclass
class MissingPackage:
    package: str
    options: str
    reason: str
    triggers: List[str]
    order: int
    requires_xelatex: bool
    description: str


@dataclass
class PackageConflict:
    code: str
    message: str
    line: int
    suggestion: str


@dataclass
class PackageAnalysis:
    declared: List[str]
    implied: Set[str]
    missing: List[MissingPackage]
    conflicts: List[PackageConflict]
    recommended_engine: str  # 'xelatex' or 'pdflatex'


def analyze_packages(ast: DocumentAST) -> PackageAnalysis:
    """Analyze declared, implied, and missing packages plus ordering conflicts."""
    declared_list = [p.name for p in ast.packages]
    effective: Set[str] = set(declared_list)

    # Expand class-implied packages
    cls_name = ""
    if ast.documentclass:
        cls_name = str(ast.documentclass.get("name", ""))
        effective |= CLASS_IMPLIES.get(cls_name, set())

    # Expand package-implied packages (transitively)
    changed = True
    while changed:
        changed = False
        for pkg in list(effective):
            for imp in PACKAGE_IMPLIES.get(pkg, set()):
                if imp not in effective:
                    effective.add(imp)
                    changed = True

    # Collect requirements from commands and environments
    needed_reasons: Dict[str, List[str]] = {}

    for cmd in ast.commands:
        base_name = cmd.name.rstrip("*")
        pkg = COMMAND_TO_PACKAGE.get(base_name)
        if pkg:
            # \newtheorem is built into LaTeX kernel; only need amsthm if \theoremstyle or proof env used
            if base_name == "newtheorem":
                continue
            needed_reasons.setdefault(pkg, [])
            label = f"\\{cmd.name}"
            if label not in needed_reasons[pkg]:
                needed_reasons[pkg].append(label)

    for env in ast.environments:
        pkg = ENV_TO_PACKAGE.get(env.name)
        if pkg:
            needed_reasons.setdefault(pkg, [])
            label = f"\\begin{{{env.name}}}"
            if label not in needed_reasons[pkg]:
                needed_reasons[pkg].append(label)
        # Check [H] float specifier on figure/table
        if env.name in {"figure", "figure*", "table", "table*"} and "H" in env.opt_arg:
            needed_reasons.setdefault("float", [])
            if f"\\begin{{{env.name}}}[H]" not in needed_reasons["float"]:
                needed_reasons["float"].append(f"\\begin{{{env.name}}}[H]")

    # Check CJK characters
    if ast.has_cjk and "ctex" not in effective and "xeCJK" not in effective:
        needed_reasons.setdefault("ctex", []).append("中文字符")

    missing: List[MissingPackage] = []
    for pkg, triggers in needed_reasons.items():
        if pkg in effective:
            continue
        spec = PACKAGE_SPECS.get(pkg, PackageSpec(pkg))
        # Special case: IEEEtran + hyperref shouldn't override bookmarks weirdly; keep clean default
        options = spec.default_options
        if pkg == "ctex" and cls_name in {"IEEEtran", "acmart"}:
            # Use UTF8,heading=false so ctex doesn't override IEEE section formatting!
            options = "UTF8,heading=false"
        reason = f"检测到使用了 {', '.join(triggers[:4])}"
        missing.append(
            MissingPackage(
                package=pkg,
                options=options,
                reason=reason,
                triggers=triggers[:6],
                order=spec.order,
                requires_xelatex=spec.requires_xelatex,
                description=spec.description or f"宏包 {pkg}",
            )
        )

    missing.sort(key=lambda m: (m.order, m.package))

    # Check package ordering conflicts
    conflicts: List[PackageConflict] = []
    pkg_pos: Dict[str, Tuple[int, int]] = {}  # pkg -> (index, line)
    for idx, p in enumerate(ast.packages):
        if p.name in pkg_pos:
            conflicts.append(
                PackageConflict(
                    code="PKG003",
                    message=f"宏包 `{p.name}` 在第 {p.line} 行重复加载（此前已在第 {pkg_pos[p.name][1]} 行加载）",
                    line=p.line,
                    suggestion=f"移除第 {p.line} 行重复的 \\usepackage{{{p.name}}}",
                )
            )
        else:
            pkg_pos[p.name] = (idx, p.line)

    if "hyperref" in pkg_pos and "cleveref" in pkg_pos:
        if pkg_pos["cleveref"][0] < pkg_pos["hyperref"][0]:
            conflicts.append(
                PackageConflict(
                    code="PKG002",
                    message="`cleveref` 必须在 `hyperref` 之后加载，否则交叉引用会异常",
                    line=pkg_pos["cleveref"][1],
                    suggestion="将 \\usepackage{cleveref} 移到 \\usepackage{hyperref} 之后",
                )
            )

    if "hyperref" in pkg_pos and "algorithm" in pkg_pos:
        if pkg_pos["hyperref"][0] < pkg_pos["algorithm"][0]:
            conflicts.append(
                PackageConflict(
                    code="PKG002",
                    message="`hyperref` 建议在 `algorithm` 之后加载，以避免算法跳转链接失效",
                    line=pkg_pos["hyperref"][1],
                    suggestion="将 \\usepackage{hyperref} 移至导言区末尾",
                )
            )

    # Recommend XeLaTeX whenever CJK, ctex, xeCJK, or fontspec is present or needed
    needs_xe = (
        ast.has_cjk
        or bool(effective & {"ctex", "xeCJK", "fontspec"})
        or any(m.requires_xelatex for m in missing)
    )
    recommended_engine = "xelatex" if needs_xe else "pdflatex"

    return PackageAnalysis(
        declared=declared_list,
        implied=effective - set(declared_list),
        missing=missing,
        conflicts=conflicts,
        recommended_engine=recommended_engine,
    )


def format_usepackage_line(pkg: str, options: str = "") -> str:
    if options:
        return f"\\usepackage[{options}]{{{pkg}}}"
    return f"\\usepackage{{{pkg}}}"


def inject_missing_packages(
    source: str,
    ast: DocumentAST,
    missing: List[MissingPackage],
    comment_header: bool = True,
) -> Tuple[str, List[str]]:
    """Return updated LaTeX source with missing packages safely injected into the preamble."""
    if not missing:
        return source, []

    lines_to_add = [format_usepackage_line(m.package, m.options) for m in missing]
    block_lines = (
        ["% [Hachimitex Auto-Package]"] + lines_to_add if comment_header else lines_to_add
    )
    block = "\n".join(block_lines) + "\n"

    # Insert before \usepackage{hyperref} if hyperref exists and we're adding earlier-order packages
    # Otherwise insert right before \begin{document}
    insert_pos: Optional[int] = ast.preamble_end
    hyperref_use = next((p for p in ast.packages if p.name == "hyperref"), None)

    if hyperref_use is not None and any(m.order < 80 for m in missing):
        # Split into pre-hyperref and post-hyperref
        pre = [format_usepackage_line(m.package, m.options) for m in missing if m.order < 80]
        post = [format_usepackage_line(m.package, m.options) for m in missing if m.order >= 80]
        updated = source
        # Apply from back to front so offsets stay valid
        if post and insert_pos is not None:
            post_block = ("\n% [Hachimitex Auto-Package]\n" if comment_header else "\n") + "\n".join(post) + "\n"
            updated = updated[:insert_pos] + post_block + updated[insert_pos:]
        if pre:
            h_pos = hyperref_use.start
            pre_block = ("% [Hachimitex Auto-Package]\n" if comment_header else "") + "\n".join(pre) + "\n"
            updated = updated[:h_pos] + pre_block + updated[h_pos:]
        return updated, [m.package for m in missing]

    if insert_pos is not None:
        prefix = "" if (insert_pos == 0 or source[insert_pos - 1] == "\n") else "\n"
        updated = source[:insert_pos] + prefix + block + source[insert_pos:]
        return updated, [m.package for m in missing]

    # Fallback: after \documentclass{...}
    if ast.documentclass:
        pos = int(ast.documentclass["end"])
        updated = source[:pos] + "\n" + block + source[pos:]
        return updated, [m.package for m in missing]

    # Last resort: top of file
    return block + source, [m.package for m in missing]
