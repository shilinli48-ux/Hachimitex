"""Mathematics-Aware LaTeX Intelligence for Hachimitex (Zero-Token Local Engine).

Provides:
1. Cross-file `\label` & theorem/lemma/proposition/proof indexing (powers smart `\ref`/`\eqref`
   autocomplete, Hover Peek formula/theorem previews, Theorem Outline view, and Proof Folding).
2. Paper-wide Notation Table extraction (`\newcommand` / `\DeclareMathOperator` + math symbols)
   and notation conflict/redefinition detection.
3. Math-Mode-Aware Safe Symbol Renaming (only touches math regions with strict command/token
   boundaries — never corrupts English prose, `\label`/`\ref`/`\cite`, `%` comments, or prefixes
   like `\eps` inside `\epsilon`).
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set, Tuple

SKIP_DIRS = {".git", ".hachimitex", "_build", "__pycache__", ".vscode", ".idea", "node_modules"}

THEOREM_ENVS: Dict[str, str] = {
    "theorem": "定理",
    "thm": "定理",
    "lemma": "引理",
    "lem": "引理",
    "proposition": "命题",
    "prop": "命题",
    "corollary": "推论",
    "cor": "推论",
    "definition": "定义",
    "defn": "定义",
    "assumption": "假设",
    "assump": "假设",
    "remark": "注记",
    "rem": "注记",
    "example": "例",
    "claim": "断言",
    "conjecture": "猜想",
    "axiom": "公理",
    "problem": "问题",
}

MATH_ENVS: Set[str] = {
    "equation",
    "equation*",
    "align",
    "align*",
    "gather",
    "gather*",
    "multline",
    "multline*",
    "eqnarray",
    "eqnarray*",
    "flalign",
    "flalign*",
    "alignat",
    "alignat*",
    "math",
    "displaymath",
}

NON_SYMBOL_CMDS: Set[str] = {
    "begin", "end", "label", "ref", "eqref", "cref", "Cref", "cite", "text", "textrm",
    "textbf", "textit", "mathrm", "mathbf", "boldsymbol", "mathcal", "mathbb", "mathfrak",
    "mathscr", "operatorname", "left", "right", "big", "Big", "bigg", "Bigg", "bigl",
    "bigr", "Bigl", "Bigr", "frac", "dfrac", "tfrac", "sqrt", "sum", "prod", "int",
    "iint", "iiint", "oint", "lim", "limsup", "liminf", "sup", "inf", "max", "min",
    "arg", "det", "dim", "exp", "log", "ln", "sin", "cos", "tan", "cot", "sec", "csc",
    "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "ker", "deg", "gcd", "Pr",
    "cdot", "cdots", "ldots", "dots", "vdots", "ddots", "times", "otimes", "oplus",
    "circ", "pm", "mp", "le", "leq", "ge", "geq", "neq", "ne", "approx", "equiv", "sim",
    "simeq", "cong", "propto", "ll", "gg", "in", "notin", "ni", "subset", "subseteq",
    "supset", "supseteq", "cup", "cap", "bigcup", "bigcap", "setminus", "emptyset",
    "varnothing", "forall", "exists", "nexists", "neg", "land", "lor", "implies", "iff",
    "to", "rightarrow", "leftarrow", "leftrightarrow", "Rightarrow", "Leftarrow",
    "Leftrightarrow", "mapsto", "longmapsto", "longrightarrow", "infty", "partial",
    "nabla", "langle", "rangle", "lvert", "rvert", "lVert", "rVert", "lfloor", "rfloor",
    "lceil", "rceil", "quad", "qquad", "hspace", "vspace", "phantom", "nonumber",
    "notag", "tag", "displaystyle", "textstyle", "scriptstyle", "limits", "nolimits",
    "overline", "underline", "hat", "widehat", "tilde", "widetilde", "bar", "vec",
    "dot", "ddot", "coloneqq", "eqqcolon", "mid", "parallel", "perp", "setminus",
    "star", "ast", "dagger", "prime", "qedhere", "color", "textcolor", "boxed",
    "substack", "overset", "underset", "stackrel", "choose", "binom", "dbinom",
    "cases", "pmatrix", "bmatrix", "vmatrix", "matrix", "array", "aligned", "split",
    "gathered", "cr", "hline", "cline", "multicolumn",
}

BEGIN_RE = re.compile(r"\\begin\{([a-zA-Z0-9*]+)\}(?:\[([^\]]*)\])?")
END_RE = re.compile(r"\\end\{([a-zA-Z0-9*]+)\}")
LABEL_RE = re.compile(r"\\label\{([^}\n]+)\}")
SECTION_RE = re.compile(r"\\(part|chapter|section|subsection|subsubsection)\*?\{([^{}\n]*)\}")
NEWCMD_RE = re.compile(
    r"\\(?:re)?newcommand\*?\s*\{?(\\[a-zA-Z@]+)\}?\s*(?:\[(\d+)\])?(?:\[[^\]]*\])?\s*\{"
)
DECL_OP_RE = re.compile(
    r"\\DeclareMathOperator\*?\s*\{?(\\[a-zA-Z@]+)\}?\s*\{([^{}]*)\}"
)


def _strip_line_comment(line: str) -> str:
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


def _read_balanced_braces(text: str, open_idx: int) -> Tuple[str, int]:
    """Read `{...}` starting at `open_idx` (which points to `{`). Returns (inner, end_idx)."""
    n = len(text)
    if open_idx >= n or text[open_idx] != "{":
        return "", open_idx
    depth = 0
    i = open_idx
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1 : i], i + 1
        i += 1
    return text[open_idx + 1 :], n


def _list_tex_files(project_dir: Path, main_file: str = "main.tex") -> List[Tuple[str, Path]]:
    if not project_dir.is_dir():
        return []
    found: List[Tuple[str, Path]] = []
    for p in sorted(project_dir.rglob("*.tex")):
        if not p.is_file():
            continue
        rel = p.relative_to(project_dir)
        if any(part.startswith(".") or part in SKIP_DIRS for part in rel.parts):
            continue
        found.append((str(rel).replace("\\", "/"), p))
    # Put main_file first so primary definitions appear first
    found.sort(key=lambda item: (0 if item[0] == main_file else 1, item[0]))
    return found


def _iter_math_spans(tex: str) -> Iterator[Tuple[int, int, str]]:
    """Yield `(start, end, kind)` character spans of ALL LaTeX math regions in `tex`,
    strictly ignoring `%` comments and verbatim blocks.
    """
    n = len(tex)
    i = 0
    while i < n:
        ch = tex[i]

        # Skip % comment to end of line
        if ch == "%":
            nl = tex.find("\n", i)
            i = n if nl == -1 else nl + 1
            continue

        # Escaped characters & environments
        if ch == "\\":
            if i + 1 < n and tex[i + 1] == "(":
                end = tex.find("\\)", i + 2)
                if end != -1:
                    yield (i + 2, end, "inline")
                    i = end + 2
                    continue
            if i + 1 < n and tex[i + 1] == "[":
                end = tex.find("\\]", i + 2)
                if end != -1:
                    yield (i + 2, end, "display")
                    i = end + 2
                    continue
            if tex.startswith("\\begin{", i):
                close_b = tex.find("}", i + 7)
                if close_b != -1:
                    env = tex[i + 7 : close_b]
                    end_tag = f"\\end{{{env}}}"
                    if env in {"verbatim", "verbatim*", "lstlisting", "minted", "comment"}:
                        end = tex.find(end_tag, close_b + 1)
                        i = n if end == -1 else end + len(end_tag)
                        continue
                    if env in MATH_ENVS:
                        end = tex.find(end_tag, close_b + 1)
                        if end != -1:
                            yield (close_b + 1, end, "env")
                            i = end + len(end_tag)
                            continue
            i += 2
            continue

        # Display $$...$$
        if ch == "$" and i + 1 < n and tex[i + 1] == "$":
            j = i + 2
            while j + 1 < n:
                if tex[j] == "\\":
                    j += 2
                    continue
                if tex[j] == "$" and tex[j + 1] == "$":
                    yield (i + 2, j, "display")
                    i = j + 2
                    break
                j += 1
            else:
                i += 2
            continue

        # Inline $...$
        if ch == "$":
            j = i + 1
            while j < n:
                if tex[j] == "\\":
                    j += 2
                    continue
                if tex[j] == "\n" and j + 1 < n and tex[j + 1] == "\n":
                    # Blank line aborts unclosed $
                    i += 1
                    break
                if tex[j] == "$":
                    yield (i + 1, j, "inline")
                    i = j + 1
                    break
                j += 1
            else:
                i += 1
            continue

        i += 1


def _strip_comments_preserve_len(text: str) -> str:
    """Replace `%...` comments with spaces of identical length so character offsets stay exact."""
    out: List[str] = []
    for line in text.splitlines(keepends=True):
        code = _strip_line_comment(line.rstrip("\r\n"))
        eol = line[len(line.rstrip("\r\n")) :]
        pad = len(line) - len(eol) - len(code)
        out.append(code + (" " * max(0, pad)) + eol)
    return "".join(out)


def _clean_preview_snippet(lines: List[str], max_chars: int = 620) -> str:
    cleaned = []
    for ln in lines:
        c = _strip_line_comment(ln).rstrip()
        if c.strip():
            cleaned.append(c)
    joined = "\n".join(cleaned).strip()
    if len(joined) > max_chars:
        joined = joined[:max_chars].rstrip() + " …"
    return joined


def _extract_def_context(line: str, sym: str) -> Optional[str]:
    """Check if `line` explicitly defines/introduces `sym` (e.g. 'let $x$ be ...', 'where $\\lambda$ denotes ...')."""
    plain = _strip_line_comment(line).strip()
    if not plain:
        return None
    low = plain.lower()
    cue_words = ("let ", "where ", "denote", "define", "stands for", "represents", "设", "令", "记", "表示", "\\coloneqq", ":=")
    if not any(w in low for w in cue_words):
        return None
    if sym not in plain:
        return None
    return plain[:140]


def scan_project_math_index(
    project_dir: Path,
    main_file: str = "main.tex",
    active_file: Optional[str] = None,
    active_source: Optional[str] = None,
) -> Dict[str, object]:
    """Scan all `.tex` files in a project for labels, theorems, proofs, macros, symbols, and conflicts."""
    tex_files = _list_tex_files(project_dir, main_file=main_file)
    file_texts: Dict[str, str] = {}
    for rel, fp in tex_files:
        if active_file and rel == active_file and active_source is not None:
            file_texts[rel] = active_source
        else:
            try:
                file_texts[rel] = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
    if active_file and active_file.endswith(".tex") and active_source is not None and active_file not in file_texts:
        file_texts[active_file] = active_source

    labels: List[Dict[str, object]] = []
    seen_labels: Set[str] = set()
    theorems: List[Dict[str, object]] = []
    proofs: List[Dict[str, object]] = []
    macros: List[Dict[str, object]] = []
    macro_defs_by_cmd: Dict[str, List[Dict[str, object]]] = defaultdict(list)

    symbol_counts: Dict[str, int] = defaultdict(int)
    symbol_sections: Dict[str, List[str]] = defaultdict(list)
    symbol_first: Dict[str, Tuple[str, int]] = {}
    symbol_defs: Dict[str, List[Dict[str, object]]] = defaultdict(list)

    all_clean_body = "\n".join(_strip_comments_preserve_len(t) for t in file_texts.values())

    for rel, text in file_texts.items():
        lines = text.splitlines()
        n_lines = len(lines)

        # 1. Extract macros (\newcommand, \renewcommand, \DeclareMathOperator)
        clean_full = _strip_comments_preserve_len(text)
        for m in NEWCMD_RE.finditer(clean_full):
            cmd = m.group(1)
            arity = int(m.group(2)) if m.group(2) else 0
            open_brace = m.end() - 1
            defn, _ = _read_balanced_braces(clean_full, open_brace)
            line_no = clean_full[: m.start()].count("\n") + 1
            # Count usages across whole project (excluding definition itself)
            use_re = re.compile(re.escape(cmd) + r"(?![a-zA-Z@])")
            total_hits = len(use_re.findall(all_clean_body))
            usage_cnt = max(0, total_hits - 1)
            entry = {
                "cmd": cmd,
                "arity": arity,
                "definition": defn.strip()[:180],
                "file": rel,
                "line": line_no,
                "usage_count": usage_cnt,
            }
            macros.append(entry)
            macro_defs_by_cmd[cmd].append(entry)

        for m in DECL_OP_RE.finditer(clean_full):
            cmd = m.group(1)
            defn = m.group(2).strip()
            line_no = clean_full[: m.start()].count("\n") + 1
            use_re = re.compile(re.escape(cmd) + r"(?![a-zA-Z@])")
            usage_cnt = max(0, len(use_re.findall(all_clean_body)) - 1)
            entry = {
                "cmd": cmd,
                "arity": 0,
                "definition": f"\\operatorname{{{defn}}}",
                "file": rel,
                "line": line_no,
                "usage_count": usage_cnt,
            }
            macros.append(entry)
            macro_defs_by_cmd[cmd].append(entry)

        # 2. Walk lines tracking sections, theorem/proof/math/float environments, and \label{}
        env_stack: List[Dict[str, object]] = []
        current_section = "Preamble"
        current_section_line = 1
        line_to_section: List[str] = ["Preamble"] * (n_lines + 1)

        for idx, raw_line in enumerate(lines, start=1):
            code = _strip_line_comment(raw_line)
            m_sec = SECTION_RE.search(code)
            if m_sec:
                current_section = m_sec.group(2).strip() or m_sec.group(1)
                current_section_line = idx
            line_to_section[idx] = current_section

            # Detect \begin{...}
            for m_beg in BEGIN_RE.finditer(code):
                env_name = m_beg.group(1)
                opt_title = (m_beg.group(2) or "").strip()
                env_stack.append(
                    {
                        "env": env_name,
                        "title": opt_title,
                        "start_line": idx,
                        "labels": [],
                    }
                )

            # Detect \label{...}
            for m_lab in LABEL_RE.finditer(code):
                key = m_lab.group(1).strip()
                if not key:
                    continue
                if env_stack:
                    top_labels = env_stack[-1]["labels"]
                    if isinstance(top_labels, list):
                        top_labels.append(key)
                if key in seen_labels:
                    continue
                seen_labels.add(key)

                # Determine semantic kind & preview snippet
                kind = "section"
                title = current_section
                preview_lines: List[str] = []
                # Prefer innermost meaningful environment on stack
                meaningful = None
                for frame in reversed(env_stack):
                    ename = str(frame["env"])
                    base = ename.rstrip("*").lower()
                    if base in THEOREM_ENVS or ename in MATH_ENVS or base in {"figure", "table"}:
                        meaningful = frame
                        break

                if meaningful is not None:
                    ename = str(meaningful["env"])
                    base = ename.rstrip("*").lower()
                    s_line = int(meaningful["start_line"])
                    # Scan ahead to matching \end{ename}
                    end_line = min(n_lines, s_line + 30)
                    end_pat = f"\\end{{{ename}}}"
                    for k in range(idx, min(n_lines, s_line + 80) + 1):
                        if end_pat in _strip_line_comment(lines[k - 1]):
                            end_line = k
                            break
                    if base in THEOREM_ENVS:
                        kind = base
                        zh = THEOREM_ENVS[base]
                        opt = str(meaningful.get("title") or "")
                        opt_part = f" ({opt})" if opt else ""
                        title = f"{zh}{opt_part}"
                    elif ename in MATH_ENVS:
                        kind = "equation"
                        title = f"公式 ({ename})"
                    elif base == "figure":
                        kind = "figure"
                        title = "插图"
                    elif base == "table":
                        kind = "table"
                        title = "表格"
                    preview_lines = lines[s_line - 1 : end_line]
                else:
                    # Section or inline label
                    s_idx = max(0, idx - 2)
                    e_idx = min(n_lines, idx + 4)
                    preview_lines = lines[s_idx:e_idx]
                    if abs(idx - current_section_line) <= 2:
                        kind = "section"
                        title = f"§ {current_section}"

                labels.append(
                    {
                        "key": key,
                        "file": rel,
                        "line": idx,
                        "kind": kind,
                        "title": title,
                        "preview_tex": _clean_preview_snippet(preview_lines),
                    }
                )

            # Detect \end{...}
            for m_end in END_RE.finditer(code):
                ename = m_end.group(1)
                for s_i in range(len(env_stack) - 1, -1, -1):
                    if env_stack[s_i]["env"] == ename:
                        frame = env_stack.pop(s_i)
                        base = ename.rstrip("*").lower()
                        s_line = int(frame["start_line"])
                        flabels = frame.get("labels") or []
                        primary_label = flabels[0] if isinstance(flabels, list) and flabels else ""
                        if base in THEOREM_ENVS:
                            opt = str(frame.get("title") or "")
                            body_preview = _clean_preview_snippet(lines[s_line - 1 : idx], max_chars=240)
                            theorems.append(
                                {
                                    "id": f"thm_{rel}_{s_line}",
                                    "file": rel,
                                    "line": s_line,
                                    "end_line": idx,
                                    "kind": base,
                                    "kind_zh": THEOREM_ENVS[base],
                                    "title": opt or primary_label or f"{THEOREM_ENVS[base]} (L{s_line})",
                                    "label": primary_label,
                                    "section": line_to_section[s_line],
                                    "preview": body_preview,
                                }
                            )
                        elif base == "proof":
                            opt = str(frame.get("title") or "")
                            proofs.append(
                                {
                                    "file": rel,
                                    "line": s_line,
                                    "end_line": idx,
                                    "line_count": idx - s_line + 1,
                                    "header": opt or "Proof",
                                }
                            )
                        break

        # 3. Scan math spans for symbol table & potential cross-section notation redefinitions
        custom_macro_set = set(macro_defs_by_cmd.keys())
        sym_token_re = re.compile(
            r"(\\mathbb\{[A-Za-z]\}|\\mathcal\{[A-Za-z]\}|\\mathfrak\{[A-Za-z]\}|\\[a-zA-Z]{2,20}|(?<![a-zA-Z\\])[A-Za-z](?:_(?:\{[A-Za-z0-9,]+\}|[A-Za-z0-9]))?)"
        )
        for m_start, m_end, _ in _iter_math_spans(text):
            body = text[m_start:m_end]
            line_no = text[:m_start].count("\n") + 1
            sec_name = line_to_section[min(line_no, n_lines)] if n_lines else "Document"
            full_line = lines[line_no - 1] if 1 <= line_no <= n_lines else ""

            for tok_m in sym_token_re.finditer(body):
                sym = tok_m.group(1)
                if sym.startswith("\\") and not sym.startswith(("\\mathbb{", "\\mathcal{", "\\mathfrak{")):
                    cmd_name = sym[1:]
                    if cmd_name in NON_SYMBOL_CMDS and sym not in custom_macro_set:
                        continue
                # Skip single common index/dummy letters if used only rarely? Keep them for accurate counts
                symbol_counts[sym] += 1
                if sym not in symbol_first:
                    symbol_first[sym] = (rel, line_no)
                if sec_name and sec_name not in symbol_sections[sym]:
                    symbol_sections[sym].append(sec_name)
                ctx_def = _extract_def_context(full_line, sym)
                if ctx_def:
                    prev_secs = {str(d["section"]) for d in symbol_defs[sym]}
                    if sec_name not in prev_secs and len(symbol_defs[sym]) < 4:
                        symbol_defs[sym].append(
                            {
                                "section": sec_name,
                                "file": rel,
                                "line": line_no,
                                "snippet": ctx_def,
                            }
                        )

    # Sort symbols by frequency descending, keeping top 60 informative symbols
    ranked_symbols: List[Dict[str, object]] = []
    for sym, cnt in sorted(symbol_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        if len(sym) == 1 and cnt < 2 and not symbol_defs.get(sym):
            continue
        f_rel, f_line = symbol_first[sym]
        ranked_symbols.append(
            {
                "symbol": sym,
                "count": cnt,
                "sections": symbol_sections[sym][:6],
                "first_file": f_rel,
                "first_line": f_line,
                "definitions": symbol_defs.get(sym, []),
            }
        )
        if len(ranked_symbols) >= 60:
            break

    # 4. Build Conflict & Hygiene Warnings
    conflicts: List[Dict[str, object]] = []
    for cmd, defs in macro_defs_by_cmd.items():
        if len(defs) > 1:
            locs = ", ".join(f"{d['file']}:L{d['line']}" for d in defs[:4])
            conflicts.append(
                {
                    "severity": "warning",
                    "kind": "duplicate_macro",
                    "symbol": cmd,
                    "title": f"宏命令 {cmd} 重复定义（{len(defs)} 处）",
                    "detail": f"同时定义在 {locs}，可能导致跨文件合并时含义互相覆盖。",
                    "file": defs[0]["file"],
                    "line": defs[0]["line"],
                }
            )
        elif defs[0]["usage_count"] == 0:
            conflicts.append(
                {
                    "severity": "info",
                    "kind": "unused_macro",
                    "symbol": cmd,
                    "title": f"自定义宏 {cmd} 定义后未使用",
                    "detail": f"位于 {defs[0]['file']}:L{defs[0]['line']}（定义为 {defs[0]['definition']}），投稿前可按需清理。",
                    "file": defs[0]["file"],
                    "line": defs[0]["line"],
                }
            )

    for sym, dlist in symbol_defs.items():
        if len(dlist) >= 2:
            # Distinct sections both explicitly define this same symbol -> potential notation collision!
            sec_summary = " vs. ".join(f"「{d['section']}」(L{d['line']})" for d in dlist[:3])
            conflicts.append(
                {
                    "severity": "warning",
                    "kind": "symbol_redefined",
                    "symbol": sym,
                    "title": f"符号 {sym} 在多个章节被重复引入定义",
                    "detail": f"出现于 {sec_summary}，请核对前后数学含义是否一致。",
                    "file": dlist[0]["file"],
                    "line": dlist[0]["line"],
                }
            )

    # 5. Generate Ready-to-Insert LaTeX Notation Table (booktabs)
    table_rows: List[str] = []
    used_in_table: Set[str] = set()
    for m_item in macros[:12]:
        cmd = str(m_item["cmd"])
        if m_item["arity"] == 0 and cmd not in used_in_table:
            used_in_table.add(cmd)
            defn = str(m_item["definition"])
            safe_def = defn.replace("_", "\\_")
            table_rows.append(f"    ${cmd}$ & Notation for \\texttt{{{safe_def}}} \\\\")
    for s_item in ranked_symbols:
        if len(table_rows) >= 14:
            break
        sym = str(s_item["symbol"])
        if sym in used_in_table:
            continue
        if not s_item["definitions"] and len(sym) == 1:
            continue
        used_in_table.add(sym)
        desc = (
            s_item["definitions"][0]["snippet"][:60].replace("&", "\\&").replace("%", "\\%")
            if s_item["definitions"]
            else f"Used in {', '.join(s_item['sections'][:2])}"
        )
        table_rows.append(f"    ${sym}$ & {desc} \\\\")

    if not table_rows:
        table_rows.append(r"    $\R^d$ & $d$-dimensional Euclidean space \\")

    notation_table_tex = (
        "\\begin{table}[htbp]\n"
        "  \\centering\n"
        "  \\caption{Summary of Principal Mathematical Notation}\n"
        "  \\label{tab:notation}\n"
        "  \\begin{tabular}{ll}\n"
        "    \\toprule\n"
        "    Symbol & Meaning \\\\\n"
        "    \\midrule\n"
        + "\n".join(table_rows)
        + "\n    \\bottomrule\n"
        "  \\end{tabular}\n"
        "\\end{table}\n"
    )

    return {
        "ok": True,
        "labels": labels,
        "theorems": theorems,
        "proofs": proofs,
        "macros": macros,
        "symbols": ranked_symbols,
        "conflicts": conflicts,
        "notation_table_tex": notation_table_tex,
        "counts": {
            "labels": len(labels),
            "theorems": len(theorems),
            "proofs": len(proofs),
            "macros": len(macros),
            "symbols": len(ranked_symbols),
            "conflicts": len(conflicts),
        },
    }


def _build_math_symbol_pattern(old_sym: str) -> re.Pattern:
    s = old_sym.strip()
    if not s:
        raise ValueError("待重命名符号不能为空")
    escaped = re.escape(s)
    if s.startswith("\\"):
        # Command boundary: \eps must not match \epsilon
        if s[-1].isalpha():
            return re.compile(escaped + r"(?![a-zA-Z@])")
        return re.compile(escaped)
    # Identifier/variable boundary: x must not match \xi, \exp, x_0's letter part if full word, etc.
    prefix = r"(?<![\\a-zA-Z0-9])" if s[0].isalnum() else r"(?<!\\)"
    suffix = r"(?![a-zA-Z0-9])" if s[-1].isalnum() else ""
    return re.compile(prefix + escaped + suffix)


def _replace_in_math_region(segment: str, pattern: re.Pattern, new_sym: str, is_macro: bool) -> Tuple[str, int]:
    """Replace `pattern` inside a single math segment while avoiding `\\text{...}` prose words
    and `\\label{...}`/`\\ref{...}` arguments.
    """
    # Mask \label{...}, \ref{...}, \eqref{...}, \cite{...}, and (for non-macros) \text{...}
    skip_cmds = (
        r"\\(?:label|ref|eqref|cref|Cref|cite[a-zA-Z]*|tag)\{[^{}]*\}"
        if is_macro
        else r"\\(?:label|ref|eqref|cref|Cref|cite[a-zA-Z]*|tag|text|textrm|textbf|textit|operatorname)\{[^{}]*\}"
    )
    skip_re = re.compile(skip_cmds)
    out: List[str] = []
    last = 0
    total = 0
    for sm in skip_re.finditer(segment):
        chunk = segment[last : sm.start()]
        replaced, cnt = pattern.subn(lambda _: new_sym, chunk)
        out.append(replaced)
        total += cnt
        out.append(sm.group(0))
        last = sm.end()
    tail = segment[last:]
    replaced, cnt = pattern.subn(lambda _: new_sym, tail)
    out.append(replaced)
    total += cnt
    return "".join(out), total


def _find_scope_char_range(tex: str, cursor_line: int) -> Tuple[int, int]:
    """Return character `(start, end)` of enclosing theorem/proof or section around `cursor_line`."""
    lines = tex.splitlines(keepends=True)
    if not lines:
        return (0, 0)
    target = max(1, min(cursor_line, len(lines)))
    offsets = [0]
    for ln in lines:
        offsets.append(offsets[-1] + len(ln))

    # 1. Check enclosing theorem-like environment
    stack: List[Tuple[str, int]] = []
    for i, ln in enumerate(lines, start=1):
        code = _strip_line_comment(ln)
        for mb in BEGIN_RE.finditer(code):
            stack.append((mb.group(1), i))
        for me in END_RE.finditer(code):
            ename = me.group(1)
            for k in range(len(stack) - 1, -1, -1):
                if stack[k][0] == ename:
                    _, s_line = stack.pop(k)
                    if ename.rstrip("*").lower() in THEOREM_ENVS and s_line <= target <= i:
                        return (offsets[s_line - 1], offsets[i])
                    break

    # 2. Fall back to enclosing \section / \subsection
    sec_starts = [1]
    for i, ln in enumerate(lines, start=1):
        if SECTION_RE.search(_strip_line_comment(ln)):
            sec_starts.append(i)
    sec_starts.append(len(lines) + 1)
    for k in range(len(sec_starts) - 1):
        if sec_starts[k] <= target < sec_starts[k + 1]:
            return (offsets[sec_starts[k] - 1], offsets[sec_starts[k + 1] - 1])
    return (0, len(tex))


def rename_math_symbol_in_text(
    tex: str,
    old_sym: str,
    new_sym: str,
    char_range: Optional[Tuple[int, int]] = None,
    include_macro_def: bool = True,
) -> Tuple[str, int, List[Dict[str, object]]]:
    """Perform math-mode-aware symbol renaming on a single LaTeX string.
    Returns `(new_tex, replacement_count, line_previews)`.
    """
    old_clean = old_sym.strip()
    new_clean = new_sym.strip()
    if not old_clean or not new_clean or old_clean == new_clean:
        return tex, 0, []

    pattern = _build_math_symbol_pattern(old_clean)
    is_macro = old_clean.startswith("\\")
    r_start, r_end = char_range if char_range else (0, len(tex))

    edits: List[Tuple[int, int, str, int]] = []
    # 1. Replace inside every math span overlapping [r_start, r_end]
    for s0, s1, _ in _iter_math_spans(tex):
        if s1 <= r_start or s0 >= r_end:
            continue
        seg = tex[s0:s1]
        new_seg, cnt = _replace_in_math_region(seg, pattern, new_clean, is_macro=is_macro)
        if cnt > 0 and new_seg != seg:
            edits.append((s0, s1, new_seg, cnt))

    # 2. If renaming a macro (e.g. \eps -> \veps), also update \newcommand{\eps} / \DeclareMathOperator{\eps}
    if is_macro and include_macro_def:
        def_pat = re.compile(
            r"(\\(?:re)?newcommand\*?\s*\{?|\\DeclareMathOperator\*?\s*\{?)"
            + re.escape(old_clean)
            + r"(?![a-zA-Z@])"
        )
        for dm in def_pat.finditer(tex):
            if dm.end() <= r_start or dm.start() >= r_end:
                continue
            # Ensure we don't overlap an already-scheduled math edit
            if any(not (dm.end() <= e0 or dm.start() >= e1) for e0, e1, _, _ in edits):
                continue
            cmd_start = dm.start() + len(dm.group(1))
            edits.append((cmd_start, dm.end(), new_clean, 1))

    if not edits:
        return tex, 0, []

    edits.sort(key=lambda x: x[0])
    out_parts: List[str] = []
    cursor = 0
    total_cnt = 0
    for e0, e1, repl, cnt in edits:
        if e0 < cursor:
            continue
        out_parts.append(tex[cursor:e0])
        out_parts.append(repl)
        cursor = e1
        total_cnt += cnt
    out_parts.append(tex[cursor:])
    updated = "".join(out_parts)

    # Build concise line-by-line preview diff
    old_lines = tex.splitlines()
    new_lines = updated.splitlines()
    previews: List[Dict[str, object]] = []
    for idx in range(min(len(old_lines), len(new_lines))):
        if old_lines[idx] != new_lines[idx]:
            previews.append(
                {
                    "line": idx + 1,
                    "before": old_lines[idx][:180],
                    "after": new_lines[idx][:180],
                }
            )
            if len(previews) >= 40:
                break
    return updated, total_cnt, previews


def run_project_math_rename(
    project_dir: Path,
    main_file: str,
    old_sym: str,
    new_sym: str,
    scope: str = "file",  # "section" | "file" | "project"
    current_file: str = "main.tex",
    current_source: Optional[str] = None,
    cursor_line: int = 1,
    apply_changes: bool = False,
) -> Dict[str, object]:
    """Preview or apply math-aware symbol renaming across section, current file, or whole project."""
    old_clean = (old_sym or "").strip()
    new_clean = (new_sym or "").strip()
    if not old_clean or not new_clean:
        raise ValueError("请输入原符号与目标符号")
    if old_clean == new_clean:
        raise ValueError("新旧符号相同，无需替换")

    targets: List[Tuple[str, Optional[Path], str]] = []
    if scope in {"section", "file"}:
        fp = (project_dir / current_file).resolve()
        src = current_source if current_source is not None else fp.read_text(encoding="utf-8", errors="replace")
        targets.append((current_file, fp if fp.is_file() else None, src))
    else:
        for rel, fp in _list_tex_files(project_dir, main_file=main_file):
            if rel == current_file and current_source is not None:
                targets.append((rel, fp, current_source))
            else:
                try:
                    targets.append((rel, fp, fp.read_text(encoding="utf-8", errors="replace")))
                except OSError:
                    continue

    total_replacements = 0
    changed_files: List[Dict[str, object]] = []
    updated_current_source: Optional[str] = None

    for rel, fp, src in targets:
        crange = _find_scope_char_range(src, cursor_line) if (scope == "section" and rel == current_file) else None
        updated, cnt, previews = rename_math_symbol_in_text(
            src,
            old_clean,
            new_clean,
            char_range=crange,
            include_macro_def=(scope != "section"),
        )
        if cnt <= 0:
            continue
        total_replacements += cnt
        changed_files.append(
            {
                "file": rel,
                "replacements": cnt,
                "previews": previews,
            }
        )
        if apply_changes:
            if fp is not None and project_dir.resolve() in fp.parents:
                fp.write_text(updated, encoding="utf-8")
            if rel == current_file:
                updated_current_source = updated

    return {
        "ok": True,
        "applied": apply_changes,
        "scope": scope,
        "old_symbol": old_clean,
        "new_symbol": new_clean,
        "total_replacements": total_replacements,
        "changed_files": changed_files,
        "updated_current_source": updated_current_source,
    }


REF_CALL_RE = re.compile(r"\\(?:eq|c|C|auto|page|name)?ref\*?\{([^}\n]+)\}")
ORPHAN_CANDIDATE_KINDS: Set[str] = {"lemma", "lem", "proposition", "prop", "claim", "definition", "defn", "assumption", "assump"}
MAIN_RESULT_KINDS: Set[str] = {"theorem", "thm", "corollary", "cor"}


def build_theorem_dependency_graph(
    project_dir: Path,
    main_file: str = "main.tex",
    active_file: Optional[str] = None,
    active_source: Optional[str] = None,
) -> Dict[str, object]:
    """Build a cross-file Theorem/Lemma/Proposition/Proof Dependency Graph (Zero-Token Local Engine).

    - Associates each `\\begin{proof}...\\end{proof}` with its target theorem (explicit `[Proof of ...\\ref{...}]`
      or immediately preceding theorem in the same section).
    - Extracts directed dependency edges (`A -> B` means `A` or its proof cites `B`).
    - Detects dependency cycles (DFS) and orphan/unreferenced auxiliary results.
    - Computes longest-path topological layers for clean DAG visualization.
    """
    tex_files = _list_tex_files(project_dir, main_file=main_file)
    file_texts: Dict[str, str] = {}
    for rel, fp in tex_files:
        if active_file and rel == active_file and active_source is not None:
            file_texts[rel] = active_source
        else:
            try:
                file_texts[rel] = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
    if active_file and active_file.endswith(".tex") and active_source is not None and active_file not in file_texts:
        file_texts[active_file] = active_source

    nodes: List[Dict[str, object]] = []
    node_by_id: Dict[str, Dict[str, object]] = {}
    label_to_node_id: Dict[str, str] = {}
    node_refs_raw: Dict[str, List[Tuple[str, str]]] = defaultdict(list)  # nid -> [(ref_key, via)]
    global_ref_counts: Dict[str, int] = defaultdict(int)
    pending_proofs: List[Tuple[str, Optional[str], str, List[str]]] = []  # (file, fallback_nid, header, refs)

    for rel, text in file_texts.items():
        lines = text.splitlines()
        n_lines = len(lines)
        clean_full = _strip_comments_preserve_len(text)
        for m_ref in REF_CALL_RE.finditer(clean_full):
            for rk in m_ref.group(1).split(","):
                k = rk.strip()
                if k:
                    global_ref_counts[k] += 1

        env_stack: List[Dict[str, object]] = []
        current_section = "Document"
        last_theorem_nid: Optional[str] = None
        kind_counters: Dict[str, int] = defaultdict(int)

        for idx, raw_line in enumerate(lines, start=1):
            code = _strip_line_comment(raw_line)
            m_sec = SECTION_RE.search(code)
            if m_sec:
                current_section = m_sec.group(2).strip() or m_sec.group(1)
                last_theorem_nid = None

            for m_beg in BEGIN_RE.finditer(code):
                env_stack.append(
                    {
                        "env": m_beg.group(1),
                        "title": (m_beg.group(2) or "").strip(),
                        "start_line": idx,
                        "labels": [],
                        "refs": [],
                    }
                )

            if env_stack:
                for m_lab in LABEL_RE.finditer(code):
                    k = m_lab.group(1).strip()
                    if k:
                        for frame in reversed(env_stack):
                            b = str(frame["env"]).rstrip("*").lower()
                            if b in THEOREM_ENVS or b == "proof":
                                fl = frame["labels"]
                                if isinstance(fl, list) and k not in fl:
                                    fl.append(k)
                                break
                for m_rf in REF_CALL_RE.finditer(code):
                    for rk in m_rf.group(1).split(","):
                        k = rk.strip()
                        if k:
                            for frame in reversed(env_stack):
                                b = str(frame["env"]).rstrip("*").lower()
                                if b in THEOREM_ENVS or b == "proof":
                                    fr = frame["refs"]
                                    if isinstance(fr, list) and k not in fr:
                                        fr.append(k)
                                    break

            for m_end in END_RE.finditer(code):
                ename = m_end.group(1)
                for s_i in range(len(env_stack) - 1, -1, -1):
                    if env_stack[s_i]["env"] != ename:
                        continue
                    frame = env_stack.pop(s_i)
                    base = ename.rstrip("*").lower()
                    s_line = int(frame["start_line"])
                    flabels = list(frame.get("labels") or [])
                    frefs = list(frame.get("refs") or [])
                    opt = str(frame.get("title") or "")

                    if base in THEOREM_ENVS:
                        zh = THEOREM_ENVS[base]
                        kind_counters[zh] += 1
                        num = kind_counters[zh]
                        primary_label = flabels[0] if flabels else ""
                        nid = f"n_{len(nodes) + 1}"
                        short_label = f"{zh} {num}"
                        display_title = f"{short_label} ({opt})" if opt else (f"{short_label} · {primary_label}" if primary_label else short_label)
                        preview = _clean_preview_snippet(lines[s_line - 1 : min(n_lines, idx)], max_chars=260)
                        node: Dict[str, object] = {
                            "id": nid,
                            "label": primary_label,
                            "labels": flabels,
                            "kind": base,
                            "kind_zh": zh,
                            "short_label": short_label,
                            "title": display_title,
                            "file": rel,
                            "line": s_line,
                            "end_line": idx,
                            "section": current_section,
                            "preview": preview,
                            "has_proof": False,
                            "in_degree": 0,
                            "out_degree": 0,
                            "total_ref_count": 0,
                            "is_orphan": False,
                            "is_main": base in MAIN_RESULT_KINDS,
                            "in_cycle": False,
                            "layer": 0,
                        }
                        nodes.append(node)
                        node_by_id[nid] = node
                        for lb in flabels:
                            if lb not in label_to_node_id:
                                label_to_node_id[lb] = nid
                        for rf in frefs:
                            node_refs_raw[nid].append((rf, "statement"))
                        last_theorem_nid = nid
                    elif base == "proof":
                        pending_proofs.append((rel, last_theorem_nid, opt, frefs))
                        last_theorem_nid = None
                    break

    # Attach proof references to their target theorem node
    for _rel, fallback_nid, header, pre_refs in pending_proofs:
        target_nid: Optional[str] = None
        if header:
            for m_hr in REF_CALL_RE.finditer(header):
                for rk in m_hr.group(1).split(","):
                    k = rk.strip()
                    if k in label_to_node_id:
                        target_nid = label_to_node_id[k]
                        break
                if target_nid:
                    break
        if target_nid is None:
            target_nid = fallback_nid
        if target_nid and target_nid in node_by_id:
            node_by_id[target_nid]["has_proof"] = True
            for rf in pre_refs:
                node_refs_raw[target_nid].append((rf, "proof"))

    # Build directed dependency edges (from_id depends on to_id)
    edges: List[Dict[str, object]] = []
    seen_edges: Set[Tuple[str, str]] = set()
    adj: Dict[str, List[str]] = defaultdict(list)

    for from_nid, ref_list in node_refs_raw.items():
        for ref_key, via in ref_list:
            to_nid = label_to_node_id.get(ref_key)
            if not to_nid or to_nid == from_nid:
                continue
            pair = (from_nid, to_nid)
            if pair in seen_edges:
                continue
            seen_edges.add(pair)
            edges.append({"from_id": from_nid, "to_id": to_nid, "label_ref": ref_key, "via": via})
            adj[from_nid].append(to_nid)
            node_by_id[from_nid]["out_degree"] = int(node_by_id[from_nid]["out_degree"]) + 1
            node_by_id[to_nid]["in_degree"] = int(node_by_id[to_nid]["in_degree"]) + 1

    # Detect dependency cycles via 3-color DFS
    color: Dict[str, int] = {str(n["id"]): 0 for n in nodes}  # 0=unvisited, 1=visiting, 2=done
    path_stack: List[str] = []
    cycles: List[List[str]] = []
    cycle_nodes: Set[str] = set()

    def _dfs(u: str) -> None:
        color[u] = 1
        path_stack.append(u)
        for v in adj.get(u, []):
            if color.get(v, 0) == 1:
                idx_c = path_stack.index(v)
                cyc = path_stack[idx_c:] + [v]
                cycles.append(cyc)
                cycle_nodes.update(cyc)
            elif color.get(v, 0) == 0:
                _dfs(v)
        path_stack.pop()
        color[u] = 2

    for n in nodes:
        nid = str(n["id"])
        if color[nid] == 0:
            _dfs(nid)

    # Compute topological layer (0 = foundational/no deps; higher = depends on lower layers)
    layer_memo: Dict[str, int] = {}

    def _calc_layer(u: str, visiting: Set[str]) -> int:
        if u in layer_memo:
            return layer_memo[u]
        if u in visiting:
            return 0
        visiting.add(u)
        deps = adj.get(u, [])
        lv = 0 if not deps else (1 + max(_calc_layer(v, visiting) for v in deps))
        visiting.discard(u)
        layer_memo[u] = lv
        return lv

    orphans: List[str] = []
    for n in nodes:
        nid = str(n["id"])
        n["in_cycle"] = nid in cycle_nodes
        n["layer"] = _calc_layer(nid, set())
        ref_tot = sum(global_ref_counts.get(str(lb), 0) for lb in (n.get("labels") or []))
        n["total_ref_count"] = ref_tot
        is_orp = (str(n["kind"]) in ORPHAN_CANDIDATE_KINDS) and int(n["in_degree"]) == 0 and ref_tot == 0
        n["is_orphan"] = is_orp
        if is_orp:
            orphans.append(nid)

    return {
        "ok": True,
        "nodes": nodes,
        "edges": edges,
        "cycles": cycles,
        "orphans": orphans,
        "counts": {
            "nodes": len(nodes),
            "edges": len(edges),
            "cycles": len(cycles),
            "orphans": len(orphans),
        },
    }
