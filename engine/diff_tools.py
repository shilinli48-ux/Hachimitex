"""Visual History Diff & One-Click Red/Blue `latexdiff` Revision PDF Engine.

1. `compute_visual_diff`: computes structured line-by-line hunks with per-hunk revert metadata.
2. `generate_latexdiff_tex`: uses system `latexdiff` CLI when available, with a pure-Python
   safe academic LaTeX diff fallback (works on Windows & macOS with built-in Tectonic and
   zero Perl dependency!) producing crisp red-strikethrough / blue-addition revision PDFs.
"""

from __future__ import annotations

import difflib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Tuple

_DIFF_PREAMBLE = r"""
% === Hachimitex Revision Diff Markup ===
\makeatletter
\@ifpackageloaded{xcolor}{}{\usepackage{xcolor}}
\@ifpackageloaded{ulem}{}{\usepackage[normalem]{ulem}}
\makeatother
\providecommand{\DIFadd}[1]{{\protect\color{blue}\uwave{#1}}}
\providecommand{\DIFdel}[1]{{\protect\color{red}\sout{#1}}}
\providecommand{\DIFaddmath}[1]{{\protect\color{blue}#1}}
\providecommand{\DIFdelmath}[1]{{\protect\color{red}#1}}
"""

# Structural / sensitive LaTeX lines that must NOT be wrapped inside \sout / \uwave
_STRUCTURAL_LINE_RE = re.compile(
    r"^\s*(?:\\(?:begin|end|section|subsection|subsubsection|chapter|paragraph|caption|label|"
    r"includegraphics|centering|toprule|midrule|bottomrule|hline|cline|multicolumn|title|author|"
    r"date|maketitle|bibliography|bibliographystyle|input|include|usepackage|documentclass|"
    r"newcommand|renewcommand|geometry|item)\b|%|$)"
)

_TOKEN_RE = re.compile(
    r"(\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|(?<!\\)\$[^$\n]+?(?<!\\)\$"
    r"|\\(?:cite[a-zA-Z]*|ref|eqref|cref|Cref|autoref|label|textbf|textit|emph|texttt|url)\*?(?:\[[^\]]*\])*\{[^{}]*\}"
    r"|\\[A-Za-z@]+\*?(?:\[[^\]]*\])?"
    r"|\s+|[\u4e00-\u9fff]|[A-Za-z0-9_'-]+|[^\s])"
)


def compute_visual_diff(old_text: str, new_text: str, context: int = 3) -> Dict[str, object]:
    """Compute structured visual diff hunks between old_text and new_text (with per-hunk revert coords)."""
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines)

    hunks: List[Dict[str, object]] = []
    added_total = 0
    removed_total = 0

    for h_idx, group in enumerate(matcher.get_grouped_opcodes(context)):
        first_i1, last_i2 = group[0][1], group[-1][2]
        first_j1, last_j2 = group[0][3], group[-1][4]
        rows: List[Dict[str, object]] = []
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for k in range(i2 - i1):
                    rows.append({"kind": "eq", "old_ln": i1 + k + 1, "new_ln": j1 + k + 1, "text": old_lines[i1 + k]})
            elif tag == "delete":
                for k in range(i1, i2):
                    rows.append({"kind": "del", "old_ln": k + 1, "new_ln": None, "text": old_lines[k]})
                    removed_total += 1
            elif tag == "insert":
                for k in range(j1, j2):
                    rows.append({"kind": "add", "old_ln": None, "new_ln": k + 1, "text": new_lines[k]})
                    added_total += 1
            elif tag == "replace":
                for k in range(i1, i2):
                    rows.append({"kind": "del", "old_ln": k + 1, "new_ln": None, "text": old_lines[k]})
                    removed_total += 1
                for k in range(j1, j2):
                    rows.append({"kind": "add", "old_ln": None, "new_ln": k + 1, "text": new_lines[k]})
                    added_total += 1

        # Exact changed span (excluding unchanged context lines) for surgical per-hunk restore
        chg_ops = [op for op in group if op[0] != "equal"]
        c_i1, c_i2 = chg_ops[0][1], chg_ops[-1][2]
        c_j1, c_j2 = chg_ops[0][3], chg_ops[-1][4]
        hunks.append(
            {
                "id": h_idx,
                "old_start": first_i1 + 1,
                "old_end": last_i2,
                "new_start": first_j1 + 1,
                "new_end": last_j2,
                "change_old_start": c_i1,
                "change_old_end": c_i2,
                "change_new_start": c_j1,
                "change_new_end": c_j2,
                "old_chunk": "\n".join(old_lines[c_i1:c_i2]),
                "new_chunk": "\n".join(new_lines[c_j1:c_j2]),
                "rows": rows,
            }
        )

    return {
        "ok": True,
        "identical": len(hunks) == 0,
        "added_lines": added_total,
        "removed_lines": removed_total,
        "hunk_count": len(hunks),
        "hunks": hunks,
    }


def _wrap_diff_tokens(tokens: List[str], kind: str) -> str:
    """Safely wrap changed prose tokens in \\DIFadd / \\DIFdel without breaking math or macros."""
    if not tokens:
        return ""
    out: List[str] = []
    prose_buf: List[str] = []

    def flush_prose() -> None:
        if not prose_buf:
            return
        chunk = "".join(prose_buf)
        prose_buf.clear()
        if not chunk.strip():
            out.append(chunk)
            return
        lead = chunk[: len(chunk) - len(chunk.lstrip())]
        trail = chunk[len(chunk.rstrip()) :]
        core = chunk.strip()
        cmd = r"\DIFadd" if kind == "add" else r"\DIFdel"
        out.append(f"{lead}{cmd}{{{core}}}{trail}")

    for tok in tokens:
        is_math = tok.startswith("$") or tok.startswith(r"\(") or tok.startswith(r"\[")
        is_macro = tok.startswith("\\")
        if is_math:
            flush_prose()
            mcmd = r"\DIFaddmath" if kind == "add" else r"\DIFdelmath"
            out.append(f"{mcmd}{{{tok}}}")
        elif is_macro:
            flush_prose()
            # Keep citations/refs safely colored without \sout breaking \cite
            if kind == "add":
                out.append(f"{{\\color{{blue}}{tok}}}")
            else:
                out.append(f"{{\\color{{red}}{tok}}}")
        else:
            prose_buf.append(tok)

    flush_prose()
    return "".join(out)


def _diff_prose_line(old_line: str, new_line: str) -> str:
    """Word-level LaTeX-safe diff between two prose lines."""
    t_old = _TOKEN_RE.findall(old_line)
    t_new = _TOKEN_RE.findall(new_line)
    sm = difflib.SequenceMatcher(None, t_old, t_new)
    parts: List[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            parts.append("".join(t_new[j1:j2]))
        elif tag == "delete":
            parts.append(_wrap_diff_tokens(t_old[i1:i2], "del"))
        elif tag == "insert":
            parts.append(_wrap_diff_tokens(t_new[j1:j2], "add"))
        elif tag == "replace":
            parts.append(_wrap_diff_tokens(t_old[i1:i2], "del"))
            parts.append(_wrap_diff_tokens(t_new[j1:j2], "add"))
    return "".join(parts)


def _builtin_py_latexdiff(old_tex: str, new_tex: str) -> str:
    """Pure-Python safe academic latexdiff generator (zero Perl dependency)."""
    m_new = re.search(r"\\begin\{document\}", new_tex)
    m_end_new = re.search(r"\\end\{document\}", new_tex)
    if not m_new:
        return new_tex

    preamble = new_tex[: m_new.start()]
    body_new = new_tex[m_new.end() : (m_end_new.start() if m_end_new else len(new_tex))]
    tail_new = new_tex[m_end_new.start() :] if m_end_new else "\n\\end{document}\n"

    m_old = re.search(r"\\begin\{document\}", old_tex)
    m_end_old = re.search(r"\\end\{document\}", old_tex)
    body_old = old_tex[m_old.end() : (m_end_old.start() if m_end_old else len(old_tex))] if m_old else old_tex

    old_lines = body_old.splitlines()
    new_lines = body_new.splitlines()
    sm = difflib.SequenceMatcher(None, old_lines, new_lines)

    # Track whether we are inside a sensitive environment (equation/tabular/align/verbatim)
    sensitive_envs = {"equation", "equation*", "align", "align*", "gather", "gather*", "tabular", "tabular*", "verbatim", "lstlisting", "tikzpicture"}
    in_sensitive = 0
    out_lines: List[str] = []

    def update_env_depth(line: str) -> None:
        nonlocal in_sensitive
        for bm in re.finditer(r"\\begin\{([^}]+)\}", line):
            if bm.group(1) in sensitive_envs:
                in_sensitive += 1
        for em in re.finditer(r"\\end\{([^}]+)\}", line):
            if em.group(1) in sensitive_envs:
                in_sensitive = max(0, in_sensitive - 1)

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for ln in new_lines[j1:j2]:
                out_lines.append(ln)
                update_env_depth(ln)
        elif tag == "insert":
            for ln in new_lines[j1:j2]:
                if in_sensitive > 0 or _STRUCTURAL_LINE_RE.match(ln):
                    out_lines.append(ln)
                else:
                    out_lines.append(_wrap_diff_tokens(_TOKEN_RE.findall(ln), "add"))
                update_env_depth(ln)
        elif tag == "delete":
            for ln in old_lines[i1:i2]:
                if in_sensitive > 0 or _STRUCTURAL_LINE_RE.match(ln):
                    continue
                out_lines.append(_wrap_diff_tokens(_TOKEN_RE.findall(ln), "del"))
        elif tag == "replace":
            old_blk = old_lines[i1:i2]
            new_blk = new_lines[j1:j2]
            if in_sensitive == 0 and len(old_blk) == len(new_blk):
                for ol, nl in zip(old_blk, new_blk):
                    if _STRUCTURAL_LINE_RE.match(ol) or _STRUCTURAL_LINE_RE.match(nl):
                        out_lines.append(nl)
                    else:
                        out_lines.append(_diff_prose_line(ol, nl))
                    update_env_depth(nl)
            else:
                # Emit deleted prose first, then added prose (or keep structural lines untouched)
                if in_sensitive == 0:
                    for ol in old_blk:
                        if not _STRUCTURAL_LINE_RE.match(ol):
                            out_lines.append(_wrap_diff_tokens(_TOKEN_RE.findall(ol), "del"))
                for nl in new_blk:
                    if in_sensitive > 0 or _STRUCTURAL_LINE_RE.match(nl):
                        out_lines.append(nl)
                    else:
                        out_lines.append(_wrap_diff_tokens(_TOKEN_RE.findall(nl), "add"))
                    update_env_depth(nl)

    return preamble + _DIFF_PREAMBLE + "\n\\begin{document}\n" + "\n".join(out_lines) + "\n" + tail_new


def generate_latexdiff_tex(old_tex: str, new_tex: str) -> Tuple[str, str]:
    """Generate a red/blue revision diff `.tex` file (prefers system `latexdiff`, falls back to pure Python)."""
    ld_bin = shutil.which("latexdiff")
    if ld_bin:
        try:
            with tempfile.TemporaryDirectory() as td:
                old_p = Path(td) / "old.tex"
                new_p = Path(td) / "new.tex"
                old_p.write_text(old_tex, encoding="utf-8")
                new_p.write_text(new_tex, encoding="utf-8")
                kwargs: Dict[str, object] = {}
                if sys.platform == "win32":
                    kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                proc = subprocess.run(
                    [ld_bin, "--encoding=utf8", "--flatten", str(old_p), str(new_p)],
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                    **kwargs,
                )
                if proc.returncode == 0 and "\\begin{document}" in (proc.stdout or ""):
                    return proc.stdout, "latexdiff-cli"
        except Exception:
            pass

    return _builtin_py_latexdiff(old_tex, new_tex), "builtin-pydiff"
