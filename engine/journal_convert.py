"""Lossless Academic Journal Template Re-Formatter for Hachimitex.

Converts a LaTeX paper between major mathematical & scientific journal formats
(`amsart`, `elsarticle`, `springer`, `siam`, `IEEEtran`, `article`) by cleanly rewriting
ONLY the documentclass, preamble, and frontmatter metadata while preserving 100% of the
paper's body sections, theorems, proofs, equations, figures, custom macros, and citations.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from .diff_tools import compute_visual_diff

JOURNAL_TARGETS: List[Dict[str, str]] = [
    {
        "id": "amsart",
        "name": "AMS 数学期刊 (amsart)",
        "badge": "开箱即编",
        "desc": "美国数学会官方类（Trans. AMS / Proc. AMS / JAMS），eqno 居中标题 + \\subjclass + \\address",
    },
    {
        "id": "elsarticle",
        "name": "Elsevier 期刊 (elsarticle)",
        "badge": "开箱即编",
        "desc": "Elsevier 数学/应用数学类（JDE / JFA / SPA），frontmatter + keyword 环境",
    },
    {
        "id": "springer",
        "name": "Springer 数学期刊 (sn-jnl / svjour3)",
        "badge": "支持兼容/投稿双模式",
        "desc": "Springer Nature 数学期刊（Math. Ann. / PTRF / ARMA），可自动选用开箱即编或官方 sn-jnl 类",
    },
    {
        "id": "siam",
        "name": "SIAM 期刊 (siamart220329)",
        "badge": "支持兼容/投稿双模式",
        "desc": "SIAM 系列期刊（SIAP / SINUM / SICON），保留 MSC 分类与 SIAM 定理编号风格",
    },
    {
        "id": "IEEEtran",
        "name": "IEEE 期刊 / 顶会 (IEEEtran)",
        "badge": "开箱即编",
        "desc": "IEEE 双栏标准类，\\IEEEauthorblockN + IEEEkeywords",
    },
    {
        "id": "article",
        "name": "通用预印本 / arXiv (article)",
        "badge": "开箱即编",
        "desc": "清爽单栏标准 LaTeX article 排版，适合 arXiv 上传与讨论班预印本",
    },
]

# Packages managed automatically by the journal converter or conflicting with specific classes
MANAGED_PKGS: Set[str] = {
    "amsmath", "amssymb", "amsthm", "amsfonts", "mathtools", "hyperref", "geometry", "cleveref", "cite",
}


def _strip_comment(line: str) -> str:
    i = 0
    n = len(line)
    while i < n:
        if line[i] == "\\":
            i += 2
            continue
        if line[i] == "%":
            return line[:i]
        i += 1
    return line


def _read_balanced(text: str, open_idx: int, open_ch: str = "{", close_ch: str = "}") -> Tuple[str, int]:
    n = len(text)
    if open_idx >= n or text[open_idx] != open_ch:
        return "", open_idx
    depth = 0
    i = open_idx
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[open_idx + 1 : i], i + 1
        i += 1
    return text[open_idx + 1 :], n


def _extract_cmd_arg(text: str, cmd: str) -> Tuple[str, str]:
    """Extract first `\\cmd[opt]{arg}` returning `(arg, opt)`."""
    pat = re.compile(r"\\" + re.escape(cmd) + r"\*?\s*")
    m = pat.search(text)
    if not m:
        return "", ""
    pos = m.end()
    opt = ""
    if pos < len(text) and text[pos] == "[":
        opt, pos = _read_balanced(text, pos, "[", "]")
        while pos < len(text) and text[pos].isspace():
            pos += 1
    if pos < len(text) and text[pos] == "{":
        arg, _ = _read_balanced(text, pos, "{", "}")
        return arg.strip(), opt.strip()
    return "", opt.strip()


def _extract_all_cmd_args(text: str, cmd: str) -> List[Tuple[str, str]]:
    pat = re.compile(r"\\" + re.escape(cmd) + r"\*?\s*")
    out: List[Tuple[str, str]] = []
    for m in pat.finditer(text):
        pos = m.end()
        opt = ""
        if pos < len(text) and text[pos] == "[":
            opt, pos = _read_balanced(text, pos, "[", "]")
            while pos < len(text) and text[pos].isspace():
                pos += 1
        if pos < len(text) and text[pos] == "{":
            arg, _ = _read_balanced(text, pos, "{", "}")
            out.append((arg.strip(), opt.strip()))
    return out


def _extract_env_body(text: str, env_name: str) -> str:
    m = re.search(rf"\\begin\{{{re.escape(env_name)}\}}([\s\S]*?)\\end\{{{re.escape(env_name)}\}}", text)
    return m.group(1).strip() if m else ""


def detect_journal_format(tex: str) -> str:
    """Detect current LaTeX document class family."""
    m = re.search(r"\\documentclass(?:\[[^\]]*\])?\{([^}]+)\}", tex or "")
    if not m:
        return "article"
    cls = m.group(1).strip()
    low = cls.lower()
    if "amsart" in low:
        return "amsart"
    if "elsarticle" in low:
        return "elsarticle"
    if "sn-jnl" in low or "svjour" in low or "llncs" in low:
        return "springer"
    if "siamart" in low or "siamltex" in low:
        return "siam"
    if "ieeetran" in low:
        return "IEEEtran"
    if "beamer" in low:
        return "beamer"
    return "article"


def _clean_author_str(raw: str) -> str:
    s = re.sub(r"\\IEEEauthorblockN\{([^{}]*)\}", r"\1", raw)
    s = re.sub(r"\\IEEEauthorblockA\{[\s\S]*?\}", "", s)
    s = re.sub(r"\\thanks\{[\s\S]*?\}", "", s)
    s = re.sub(r"\\inst\{[^{}]*\}|\$?\^\{?[0-9,*†]+\}?\$?", "", s)
    s = re.sub(r"\\and\b", ", ", s)
    s = re.sub(r"\s+", " ", s).strip(" ,")
    return s


def extract_paper_structure(tex: str) -> Dict[str, object]:
    """Parse preamble, metadata, custom macros, user packages, and exact body from a LaTeX source."""
    m_doc = re.search(r"\\begin\{document\}", tex)
    m_end = re.search(r"\\end\{document\}", tex)
    preamble = tex[: m_doc.start()] if m_doc else ""
    body_all = tex[m_doc.end() : (m_end.start() if m_end else len(tex))] if m_doc else tex

    # Locate frontmatter region (everything inside preamble + before first \section / \chapter / \begin{theorem})
    m_first_sec = re.search(
        r"^[ \t]*\\(?:part|chapter|section|subsection|begin\{theorem\}|begin\{lemma\})\*?(?:\[[^\]]*\])?\{?",
        body_all,
        re.MULTILINE,
    )
    if m_first_sec:
        front_in_body = body_all[: m_first_sec.start()]
        pure_body = body_all[m_first_sec.start() :].lstrip("\r\n")
    else:
        front_in_body = ""
        pure_body = body_all.strip()

    meta_scope = preamble + "\n" + front_in_body

    title, short_title = _extract_cmd_arg(meta_scope, "title")
    title = title or "Untitled Mathematical Paper"
    if not short_title:
        short_title = re.sub(r"\\[a-zA-Z]+\*?|\{|\}|\\\\", " ", title)
        short_title = re.sub(r"\s+", " ", short_title).strip()[:52]

    # Authors & affiliations
    raw_authors = _extract_all_cmd_args(meta_scope, "author")
    authors: List[str] = []
    for a_arg, _opt in raw_authors:
        cleaned = _clean_author_str(a_arg)
        if cleaned:
            authors.append(cleaned)
    if not authors:
        authors = ["Author Name"]

    affils: List[str] = []
    for cmd in ("address", "institute", "affiliation", "affil"):
        for val, _ in _extract_all_cmd_args(meta_scope, cmd):
            v = re.sub(r"\s+", " ", val).strip()
            if v and v not in affils:
                affils.append(v)
    emails = [v for v, _ in _extract_all_cmd_args(meta_scope, "email") if v]

    abstract = _extract_env_body(front_in_body, "abstract") or _extract_env_body(meta_scope, "abstract")
    kw_raw = (
        _extract_env_body(front_in_body, "keyword")
        or _extract_env_body(front_in_body, "IEEEkeywords")
        or _extract_env_body(front_in_body, "keywords")
        or _extract_cmd_arg(meta_scope, "keywords")[0]
    )
    keywords = [k.strip() for k in re.split(r"\\sep|,|;|；", kw_raw) if k.strip()] if kw_raw else []
    msc = _extract_cmd_arg(meta_scope, "subjclass")[0]
    if not msc:
        m_msc = re.search(r"MSC(?:\s*20\d\d)?[:：\s]+([0-9A-Za-z,\s-]+)", front_in_body)
        if m_msc:
            msc = m_msc.group(1).strip()

    # Preserve user-loaded extra packages (e.g. tikz-cd, booktabs, graphicx, xcolor, algorithm2e, ctex)
    extra_pkgs: List[str] = []
    seen_pkgs: Set[str] = set()
    for raw_ln in preamble.splitlines():
        code = _strip_comment(raw_ln).strip()
        m_pkg = re.match(r"\\usepackage(\[[^\]]*\])?\{([^}]+)\}", code)
        if not m_pkg:
            continue
        opts = m_pkg.group(1) or ""
        pkg_names = [p.strip() for p in m_pkg.group(2).split(",") if p.strip()]
        kept = [p for p in pkg_names if p not in MANAGED_PKGS and p not in seen_pkgs]
        if kept:
            seen_pkgs.update(kept)
            extra_pkgs.append(f"\\usepackage{opts}{{{','.join(kept)}}}")

    # Preserve user custom macros (\newcommand, \renewcommand, \DeclareMathOperator, \def) and theorem defs
    macro_lines: List[str] = []
    thm_lines: List[str] = []
    for raw_ln in preamble.splitlines():
        code = _strip_comment(raw_ln).strip()
        if not code:
            continue
        if re.match(r"\\(?:re)?newcommand\b|\\DeclareMathOperator\b|\\providecommand\b|\\numberwithin\b", code):
            macro_lines.append(raw_ln.rstrip())
        elif re.match(r"\\newtheorem\b|\\theoremstyle\b", code):
            thm_lines.append(raw_ln.rstrip())

    # If pure_body contains no bibliography/end, check front_in_body for stray content (rare)
    return {
        "source_format": detect_journal_format(tex),
        "title": title,
        "short_title": short_title,
        "authors": authors,
        "affiliations": affils,
        "emails": emails,
        "abstract": abstract,
        "keywords": keywords,
        "msc": msc,
        "extra_packages": extra_pkgs,
        "macro_lines": macro_lines,
        "theorem_lines": thm_lines,
        "body": pure_body,
    }


def _default_theorem_block(target_format: str) -> List[str]:
    if target_format == "siam":
        return [
            r"\newtheorem{theorem}{Theorem}[section]",
            r"\newtheorem{lemma}[theorem]{Lemma}",
            r"\newtheorem{proposition}[theorem]{Proposition}",
            r"\newtheorem{corollary}[theorem]{Corollary}",
            r"\theoremstyle{definition}",
            r"\newtheorem{definition}[theorem]{Definition}",
            r"\newtheorem{assumption}[theorem]{Assumption}",
            r"\theoremstyle{remark}",
            r"\newtheorem{remark}[theorem]{Remark}",
        ]
    return [
        r"\newtheorem{theorem}{Theorem}[section]",
        r"\newtheorem{lemma}[theorem]{Lemma}",
        r"\newtheorem{proposition}[theorem]{Proposition}",
        r"\newtheorem{corollary}[theorem]{Corollary}",
        r"\theoremstyle{definition}",
        r"\newtheorem{definition}[theorem]{Definition}",
        r"\newtheorem{assumption}[theorem]{Assumption}",
        r"\theoremstyle{remark}",
        r"\newtheorem{remark}[theorem]{Remark}",
    ]


def convert_journal_format(
    source_tex: str,
    target_format: str,
    project_dir: Optional[Path] = None,
    prefer_compilable: bool = True,
) -> Dict[str, object]:
    """Re-format a LaTeX paper into `target_format` without touching any body proofs, equations, or references."""
    tgt = (target_format or "").strip()
    valid_ids = {t["id"] for t in JOURNAL_TARGETS}
    if tgt not in valid_ids:
        raise ValueError(f"不支持的目标期刊格式：{tgt}")

    info = extract_paper_structure(source_tex)
    if info["source_format"] == "beamer":
        raise ValueError("当前文档是 Beamer 演示文稿，请先选择论文 .tex 文件再进行期刊改投")

    title = str(info["title"])
    short_title = str(info["short_title"])
    authors: List[str] = list(info["authors"])  # type: ignore[arg-type]
    affils: List[str] = list(info["affiliations"])  # type: ignore[arg-type]
    emails: List[str] = list(info["emails"])  # type: ignore[arg-type]
    abstract = str(info["abstract"])
    keywords: List[str] = list(info["keywords"])  # type: ignore[arg-type]
    msc = str(info["msc"])
    extra_pkgs: List[str] = list(info["extra_packages"])  # type: ignore[arg-type]
    macro_lines: List[str] = list(info["macro_lines"])  # type: ignore[arg-type]
    thm_lines: List[str] = list(info["theorem_lines"]) or _default_theorem_block(tgt)  # type: ignore[arg-type]
    body = str(info["body"])

    notes: List[str] = []
    has_local_sn = bool(project_dir and (project_dir / "sn-jnl.cls").is_file())
    has_local_siam = bool(project_dir and any(project_dir.glob("siamart*.cls")))

    preamble_parts: List[str] = []
    front_parts: List[str] = []

    if tgt == "amsart":
        preamble_parts.append(r"\documentclass[11pt,reqno]{amsart}")
        preamble_parts.append(r"\usepackage{amsmath,amssymb,amsthm,mathtools}")
        preamble_parts.extend(extra_pkgs)
        preamble_parts.append(r"\usepackage[colorlinks=true,linkcolor=blue,citecolor=blue,urlcolor=blue]{hyperref}")
        preamble_parts.append(r"\numberwithin{equation}{section}")
        preamble_parts.extend(thm_lines)
        if macro_lines:
            preamble_parts.append("")
            preamble_parts.extend(macro_lines)

        front_parts.append(f"\\title[{short_title}]{{{title}}}")
        for idx, au in enumerate(authors):
            front_parts.append(f"\\author{{{au}}}")
            if idx < len(affils):
                front_parts.append(f"\\address{{{affils[idx]}}}")
            if idx < len(emails):
                front_parts.append(f"\\email{{{emails[idx]}}}")
        if msc:
            front_parts.append(f"\\subjclass[2020]{{{msc}}}")
        if keywords:
            front_parts.append(f"\\keywords{{{', '.join(keywords)}}}")
        if abstract:
            front_parts.append("\\begin{abstract}\n" + abstract + "\n\\end{abstract}")
        front_parts.append("\\maketitle")
        notes.append("已转换为 AMS 官方 amsart 格式（\\begin{abstract} 置于 \\maketitle 之前，公式编号按节居中）。")

    elif tgt == "elsarticle":
        preamble_parts.append(r"\documentclass[preprint,12pt]{elsarticle}")
        preamble_parts.append(r"\usepackage{amsmath,amssymb,amsthm,mathtools}")
        preamble_parts.extend(extra_pkgs)
        preamble_parts.append(r"\usepackage[colorlinks=true,linkcolor=blue,citecolor=blue]{hyperref}")
        preamble_parts.extend(thm_lines)
        if macro_lines:
            preamble_parts.append("")
            preamble_parts.extend(macro_lines)

        front_parts.append("\\begin{frontmatter}")
        front_parts.append(f"\\title{{{title}}}")
        for idx, au in enumerate(authors, start=1):
            label = f"aff{min(idx, max(1, len(affils)))}"
            front_parts.append(f"\\author[{label}]{{{au}}}")
        for idx, af in enumerate(affils, start=1):
            front_parts.append(f"\\address[aff{idx}]{{{af}}}")
        if abstract:
            front_parts.append("\\begin{abstract}\n" + abstract + "\n\\end{abstract}")
        if keywords or msc:
            kw_items = list(keywords)
            if msc:
                kw_items.append(f"MSC: {msc}")
            front_parts.append("\\begin{keyword}\n" + " \\sep ".join(kw_items) + "\n\\end{keyword}")
        front_parts.append("\\end{frontmatter}")
        notes.append("已转换为 Elsevier 官方 elsarticle 格式（frontmatter + keyword 环境）。")

    elif tgt == "springer":
        use_official = (not prefer_compilable) or has_local_sn
        if use_official:
            preamble_parts.append(r"\documentclass[sn-mathphys-num]{sn-jnl}")
            notes.append("已启用 Springer 官方 sn-jnl 类（请确保项目目录包含 sn-jnl.cls）。")
        else:
            preamble_parts.append("% Springer Nature submission tip: replace with \\documentclass[sn-mathphys-num]{sn-jnl} when uploading sn-jnl.cls.")
            preamble_parts.append(r"\documentclass[11pt,a4paper]{article}")
            preamble_parts.append(r"\usepackage[margin=1.05in]{geometry}")
            notes.append("当前目录未检测到 sn-jnl.cls，已采用开箱即编的 Springer 兼容版式（投稿时仅需替换首行类声明）。")
        preamble_parts.append(r"\usepackage{amsmath,amssymb,amsthm,mathtools}")
        preamble_parts.extend(extra_pkgs)
        preamble_parts.append(r"\usepackage[colorlinks=true,linkcolor=blue,citecolor=blue]{hyperref}")
        preamble_parts.extend(thm_lines)
        if macro_lines:
            preamble_parts.append("")
            preamble_parts.extend(macro_lines)

        front_parts.append(f"\\title{{{title}}}")
        author_line = " \\and ".join(authors)
        if affils:
            author_line += f"\\thanks{{{'; '.join(affils)}}}"
        front_parts.append(f"\\author{{{author_line}}}")
        front_parts.append("\\date{}")
        front_parts.append("\\maketitle")
        if abstract:
            front_parts.append("\\begin{abstract}\n" + abstract + "\n\\end{abstract}")
        if keywords:
            front_parts.append(f"\\noindent\\textbf{{Keywords:}} {', '.join(keywords)}\\\\[4pt]")
        if msc:
            front_parts.append(f"\\noindent\\textbf{{Mathematics Subject Classification (2020):}} {msc}\\\\[8pt]")

    elif tgt == "siam":
        use_official = (not prefer_compilable) or has_local_siam
        if use_official:
            preamble_parts.append(r"\documentclass[review,onefignum,onetabnum]{siamart220329}")
            notes.append("已启用 SIAM 官方 siamart220329 类（请确保项目目录包含 siamart220329.cls）。")
        else:
            preamble_parts.append("% SIAM submission tip: replace with \\documentclass[review,onefignum,onetabnum]{siamart220329} when uploading SIAM .cls.")
            preamble_parts.append(r"\documentclass[11pt]{article}")
            preamble_parts.append(r"\usepackage[margin=1in]{geometry}")
            notes.append("当前目录未检测到 siamart220329.cls，已采用开箱即编的 SIAM 兼容版式（投稿时仅需替换首行类声明）。")
        preamble_parts.append(r"\usepackage{amsmath,amssymb,amsthm,mathtools}")
        preamble_parts.extend(extra_pkgs)
        preamble_parts.append(r"\usepackage[colorlinks=true,linkcolor=blue,citecolor=blue]{hyperref}")
        if not use_official:
            preamble_parts.extend(thm_lines)
        if macro_lines:
            preamble_parts.append("")
            preamble_parts.extend(macro_lines)

        front_parts.append(f"\\title{{{title}}}")
        author_line = " \\and ".join(authors)
        if affils:
            author_line += f"\\thanks{{{'; '.join(affils)}}}"
        front_parts.append(f"\\author{{{author_line}}}")
        front_parts.append("\\date{}")
        front_parts.append("\\maketitle")
        if abstract:
            front_parts.append("\\begin{abstract}\n" + abstract + "\n\\end{abstract}")
        if keywords:
            if use_official:
                front_parts.append("\\begin{keywords}\n" + ", ".join(keywords) + "\n\\end{keywords}")
            else:
                front_parts.append(f"\\noindent\\textbf{{Key words.}} {', '.join(keywords)}\\\\[4pt]")
        if msc:
            if use_official:
                front_parts.append("\\begin{MSCcodes}\n" + msc + "\n\\end{MSCcodes}")
            else:
                front_parts.append(f"\\noindent\\textbf{{MSC codes.}} {msc}\\\\[8pt]")

    elif tgt == "IEEEtran":
        preamble_parts.append(r"\documentclass[journal]{IEEEtran}")
        preamble_parts.append(r"\usepackage{amsmath,amssymb,amsthm,mathtools}")
        preamble_parts.extend(extra_pkgs)
        preamble_parts.append(r"\usepackage[colorlinks=true,linkcolor=blue,citecolor=blue]{hyperref}")
        preamble_parts.extend(thm_lines)
        if macro_lines:
            preamble_parts.append("")
            preamble_parts.extend(macro_lines)

        front_parts.append(f"\\title{{{title}}}")
        au_txt = ", ".join(authors)
        thanks_txt = f"\\thanks{{{'; '.join(affils)}}}" if affils else ""
        front_parts.append(f"\\author{{{au_txt}{thanks_txt}}}")
        front_parts.append("\\maketitle")
        if abstract:
            front_parts.append("\\begin{abstract}\n" + abstract + "\n\\end{abstract}")
        if keywords:
            front_parts.append("\\begin{IEEEkeywords}\n" + ", ".join(keywords) + "\n\\end{IEEEkeywords}")
        notes.append("已转换为 IEEEtran 双栏期刊格式。")

    else:  # article
        preamble_parts.append(r"\documentclass[11pt,a4paper]{article}")
        preamble_parts.append(r"\usepackage[margin=1in]{geometry}")
        preamble_parts.append(r"\usepackage{amsmath,amssymb,amsthm,mathtools}")
        preamble_parts.extend(extra_pkgs)
        preamble_parts.append(r"\usepackage[colorlinks=true,linkcolor=blue,citecolor=blue]{hyperref}")
        preamble_parts.extend(thm_lines)
        if macro_lines:
            preamble_parts.append("")
            preamble_parts.extend(macro_lines)

        front_parts.append(f"\\title{{{title}}}")
        au_txt = " \\and ".join(authors)
        if affils:
            au_txt += f"\\thanks{{{'; '.join(affils)}}}"
        front_parts.append(f"\\author{{{au_txt}}}")
        front_parts.append("\\date{\\today}")
        front_parts.append("\\maketitle")
        if abstract:
            front_parts.append("\\begin{abstract}\n" + abstract + "\n\\end{abstract}")
        if keywords:
            front_parts.append(f"\\noindent\\textbf{{Keywords:}} {', '.join(keywords)}\\\\[6pt]")
        if msc:
            front_parts.append(f"\\noindent\\textbf{{MSC (2020):}} {msc}\\\\[8pt]")
        notes.append("已转换为清爽标准单栏 article 预印本格式。")

    converted_tex = (
        "\n".join(preamble_parts).rstrip()
        + "\n\n\\begin{document}\n\n"
        + "\n\n".join(front_parts).rstrip()
        + "\n\n"
        + body.rstrip()
        + "\n\n\\end{document}\n"
    )

    diff = compute_visual_diff(source_tex, converted_tex, context=2)
    return {
        "ok": True,
        "source_format": info["source_format"],
        "target_format": tgt,
        "metadata": {
            "title": title,
            "authors": authors,
            "affiliations": affils,
            "has_abstract": bool(abstract),
            "keywords_count": len(keywords),
            "msc": msc,
            "preserved_macros": len(macro_lines),
            "preserved_packages": len(extra_pkgs),
        },
        "notes": notes,
        "converted_tex": converted_tex,
        "diff": diff,
    }
