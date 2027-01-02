"""Beamer Single-Frame Fast Preview Extractor for Hachimitex.

Locates the `\\begin{frame}...\\end{frame}` block around the cursor inside a Beamer presentation
and builds a minimal standalone `.tex` preserving the full preamble (themes, colors, macros,
packages) so compiling previews ONLY the active slide in a fraction of a second.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

DOC_CLASS_BEAMER_RE = re.compile(r"\\documentclass(?:\[[^\]]*\])?\{beamer\}")
BEGIN_DOC_RE = re.compile(r"\\begin\{document\}")
END_DOC_RE = re.compile(r"\\end\{document\}")
BEGIN_FRAME_RE = re.compile(r"\\begin\{frame\}")
END_FRAME_RE = re.compile(r"\\end\{frame\}")
FRAMETITLE_RE = re.compile(r"\\frametitle(?:\[[^\]]*\])?\{([^{}\n]*)\}")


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


def is_beamer_document(tex: str) -> bool:
    """Return True if `tex` uses the Beamer document class (ignoring commented lines)."""
    for ln in (tex or "").splitlines()[:80]:
        if DOC_CLASS_BEAMER_RE.search(_strip_comment(ln)):
            return True
    return False


def _extract_frame_title(frame_lines: List[str], idx_1based: int) -> str:
    if not frame_lines:
        return f"Frame {idx_1based}"
    first = _strip_comment(frame_lines[0])
    # Check \begin{frame}[opt]{Title}
    m_beg = BEGIN_FRAME_RE.search(first)
    if m_beg:
        rest = first[m_beg.end() :].lstrip()
        # Skip optional overlays <...> and [fragile,...]
        while rest.startswith(("<", "[")):
            close_ch = ">" if rest[0] == "<" else "]"
            c_idx = rest.find(close_ch)
            if c_idx == -1:
                break
            rest = rest[c_idx + 1 :].lstrip()
        if rest.startswith("{"):
            depth = 0
            for k, ch in enumerate(rest):
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        t = rest[1:k].strip()
                        if t:
                            return t[:80]
                        break
    for ln in frame_lines[:10]:
        m_ft = FRAMETITLE_RE.search(_strip_comment(ln))
        if m_ft and m_ft.group(1).strip():
            return m_ft.group(1).strip()[:80]
    joined = "\n".join(frame_lines[:8])
    if "\\titlepage" in joined or "\\maketitle" in joined:
        return "封面页 (Title Page)"
    if "\\tableofcontents" in joined:
        return "目录页 (Outline)"
    return f"幻灯片 #{idx_1based}"


def extract_beamer_frame_at_line(tex: str, cursor_line: int = 1) -> Dict[str, object]:
    """Extract the `\\begin{frame}...\\end{frame}` enclosing (or nearest to) `cursor_line`."""
    if not is_beamer_document(tex):
        return {
            "ok": False,
            "is_beamer": False,
            "error": "当前文档不是 Beamer 演示文稿（未检测到 \\documentclass{beamer}）",
        }

    lines = tex.splitlines()
    n_lines = len(lines)
    doc_start_line = -1
    doc_end_line = n_lines + 1
    for i, raw in enumerate(lines, start=1):
        code = _strip_comment(raw)
        if doc_start_line == -1 and BEGIN_DOC_RE.search(code):
            doc_start_line = i
        elif doc_start_line != -1 and END_DOC_RE.search(code):
            doc_end_line = i
            break

    if doc_start_line == -1:
        return {"ok": False, "is_beamer": True, "error": "未找到 \\begin{document}"}

    # Locate all \begin{frame} ... \end{frame} ranges (respecting comment blocks)
    frames: List[Tuple[int, int, str]] = []
    in_comment_env = False
    open_start: Optional[int] = None

    for i in range(doc_start_line + 1, min(doc_end_line, n_lines + 1)):
        code = _strip_comment(lines[i - 1])
        if in_comment_env:
            if "\\end{comment}" in code:
                in_comment_env = False
            continue
        if "\\begin{comment}" in code and "\\end{comment}" not in code:
            in_comment_env = True
            continue
        if open_start is None and BEGIN_FRAME_RE.search(code):
            open_start = i
            if END_FRAME_RE.search(code):
                title = _extract_frame_title(lines[open_start - 1 : i], len(frames) + 1)
                frames.append((open_start, i, title))
                open_start = None
        elif open_start is not None and END_FRAME_RE.search(code):
            title = _extract_frame_title(lines[open_start - 1 : i], len(frames) + 1)
            frames.append((open_start, i, title))
            open_start = None

    if not frames:
        return {"ok": False, "is_beamer": True, "error": "当前 Beamer 文档中未找到 \\begin{frame}...\\end{frame} 幻灯片"}

    target_line = max(1, min(int(cursor_line or 1), n_lines))
    chosen_idx = 0
    best_dist = 10**9
    for idx, (s_ln, e_ln, _title) in enumerate(frames):
        if s_ln <= target_line <= e_ln:
            chosen_idx = idx
            best_dist = 0
            break
        dist = min(abs(target_line - s_ln), abs(target_line - e_ln))
        if dist < best_dist:
            best_dist = dist
            chosen_idx = idx

    s_ln, e_ln, f_title = frames[chosen_idx]
    preamble_lines = lines[:doc_start_line]  # includes \begin{document}
    frame_lines = lines[s_ln - 1 : e_ln]

    # Also carry the most recent \section{...} / \subsection{...} before this frame so Warsaw/Madrid headers show section name!
    sec_carry: List[str] = []
    last_sec = ""
    last_sub = ""
    for k in range(doc_start_line + 1, s_ln):
        code = _strip_comment(lines[k - 1]).strip()
        if re.match(r"\\section\*?(\[[^\]]*\])?\{", code):
            last_sec = lines[k - 1]
            last_sub = ""
        elif re.match(r"\\subsection\*?(\[[^\]]*\])?\{", code):
            last_sub = lines[k - 1]
    if last_sec:
        sec_carry.append(last_sec)
    if last_sub:
        sec_carry.append(last_sub)

    single_lines = preamble_lines + sec_carry + [""] + frame_lines + ["", "\\end{document}", ""]
    single_tex = "\n".join(single_lines)

    return {
        "ok": True,
        "is_beamer": True,
        "frame_index": chosen_idx + 1,
        "total_frames": len(frames),
        "frame_title": f_title,
        "start_line": s_ln,
        "end_line": e_ln,
        "frames": [
            {"index": i + 1, "start_line": a, "end_line": b, "title": t}
            for i, (a, b, t) in enumerate(frames)
        ],
        "single_frame_tex": single_tex,
    }
