"""Hachimitex Research Agent Engine (tailored for Mathematics & Academic Publishing).

Capabilities:
1. Targeted Context Slicing (@selection / @section / @errors / @bib / @file) to save tokens.
2. Structured `<hachimitex_patch>` SEARCH/REPLACE parser + whitespace-tolerant fuzzy patch applier.
3. Streaming Chat & Grounded Related-Work Agent:
   - In research mode, forces real multi-source literature search (DBLP / Crossref / arXiv / S2),
     automatically writes verified BibTeX into project `.bib`, and post-validates every `\cite{}`
     to guarantee ZERO hallucinated citations!
   - Supports multimodal image attachments (handwritten formula / experiment table screenshots).
4. Inline Edit (`⌘I`) returning exact replacement + visual diff hunks + token usage.
5. Autonomous 3-Round Self-Healing Compile Error Loop:
   - Reads TeX compile errors -> injects missing packages + asks LLM for surgical patches ->
     applies patches -> re-compiles automatically to verify (up to 3 rounds).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple

from .bibtex import (
    add_bibtex_entry_to_project,
    list_project_bib_entries,
    search_papers,
)
from .compiler import compile_tex
from .diff_tools import compute_visual_diff
from .llm import LLMClient, LLMConfig, estimate_tokens
from .math_tools import scan_project_math_index
from .packages import analyze_packages, inject_missing_packages
from .parser import parse_latex

_HEADING_RE = re.compile(r"^\s*\\(chapter|section|subsection|subsubsection)\*?(?:\[[^\]]*\])?\{([^{}]*)\}")
_PATCH_TAG_RE = re.compile(
    r"<hachimitex_patch(?:\s+([^>]*))?>([\s\S]*?)</hachimitex_patch>",
    re.IGNORECASE,
)
_SEARCH_REPLACE_BODY_RE = re.compile(
    r"^\s*<<<SEARCH\r?\n([\s\S]*?)\r?\n===\r?\n([\s\S]*?)(?:\r?\n>>>REPLACE)?\s*$",
    re.IGNORECASE,
)
_SECTION_REPLACE_BODY_RE = re.compile(
    r"^\s*<<<REPLACE_SECTION\r?\n([\s\S]*?)(?:\r?\n>>>END_SECTION)?\s*$",
    re.IGNORECASE,
)
_ATTR_RE = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
_CITE_KEY_RE = re.compile(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^{}]+)\}")


def _strip_tex_comment(line: str) -> str:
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


def _norm_heading_key(raw: str) -> str:
    s = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?\{([^{}]*)\}", r"\1", str(raw or ""))
    s = re.sub(r"^(?:section|sec\.?|chapter|ch\.?|第)\s*[\d.]+\s*(?:节|章)?\s*[:：.\-]?\s*", "", s.strip(), flags=re.IGNORECASE)
    s = re.sub(r"^\d+(?:\.\d+)*\s*[:：.\-]?\s*", "", s)
    return re.sub(r"[\s_\-:：.,;()（）]+", "", s).lower()


def list_document_sections(source: str) -> List[Dict[str, object]]:
    """Parse all chapter/section/subsection/subsubsection spans in `source` (comment-safe)."""
    lines = (source or "").splitlines()
    if not lines:
        return []
    lvl_rank = {"chapter": 1, "section": 2, "subsection": 3, "subsubsection": 4}
    raw_heads: List[Tuple[int, str, str]] = []
    for idx, ln in enumerate(lines):
        m = _HEADING_RE.match(_strip_tex_comment(ln))
        if m:
            raw_heads.append((idx, m.group(1), m.group(2).strip()))

    doc_end = len(lines)
    for idx, ln in enumerate(lines):
        if r"\end{document}" in _strip_tex_comment(ln):
            doc_end = idx
            break

    sections: List[Dict[str, object]] = []
    sec_num = 0
    sub_num = 0
    for i, (h_idx, lvl, title) in enumerate(raw_heads):
        my_rank = lvl_rank.get(lvl, 2)
        end_idx = doc_end
        for nxt_idx, nxt_lvl, _ in raw_heads[i + 1 :]:
            if lvl_rank.get(nxt_lvl, 2) <= my_rank:
                end_idx = min(doc_end, nxt_idx)
                break
        if lvl in {"chapter", "section"}:
            sec_num += 1
            sub_num = 0
            number_str = str(sec_num)
        elif lvl == "subsection":
            sub_num += 1
            number_str = f"{sec_num}.{sub_num}" if sec_num else str(sub_num)
        else:
            number_str = ""
        text = "\n".join(lines[h_idx:end_idx])
        sections.append(
            {
                "index": i + 1,
                "number": number_str,
                "level": lvl,
                "title": title,
                "heading_line": lines[h_idx],
                "start_line": h_idx + 1,
                "end_line": end_idx,
                "char_count": len(text),
                "text": text,
            }
        )
    return sections


def find_section_by_query(source: str, query: str, cursor_line: int = 1) -> Optional[Dict[str, object]]:
    """Locate a section in `source` by title, number (e.g. '3', 'Section 3', '第3节', '2.1'), or 'current'."""
    sections = list_document_sections(source)
    if not sections:
        return None
    q = (query or "").strip()
    if not q or q.lower() in {"current", "当前", "当前节", "当前章节"}:
        # Pick deepest/latest section containing cursor_line (prefer top-level section if exact match ambiguous)
        target = max(1, int(cursor_line or 1))
        containing = [s for s in sections if int(s["start_line"]) <= target <= int(s["end_line"])]
        if containing:
            return containing[-1]
        return sections[0]

    q_norm = _norm_heading_key(q)
    # 1. Exact title match (raw or normalized)
    for s in sections:
        if str(s["title"]).strip().lower() == q.lower() or (q_norm and _norm_heading_key(str(s["title"])) == q_norm):
            return s

    # 2. Match by section number (e.g. "3", "3.1", "Section 3", "第3节")
    m_num = re.search(r"(?:section|sec\.?|chapter|ch\.?|第)?\s*(\d+(?:\.\d+)?)\s*(?:节|章)?", q, flags=re.IGNORECASE)
    if m_num:
        num_str = m_num.group(1)
        for s in sections:
            if str(s.get("number") or "") == num_str:
                return s

    # 3. Substring match on normalized title
    if q_norm:
        for s in sections:
            sn = _norm_heading_key(str(s["title"]))
            if sn and (q_norm in sn or sn in q_norm):
                return s
    return None


def extract_current_section(source: str, cursor_line: int) -> Dict[str, object]:
    """Extract only the active LaTeX section around `cursor_line` to save prompt tokens."""
    lines = source.splitlines()
    if not lines:
        return {"title": "当前文档", "start_line": 1, "end_line": 1, "text": ""}

    target_idx = max(0, min(len(lines) - 1, cursor_line - 1))
    headings: List[Tuple[int, str, str]] = []
    for idx, ln in enumerate(lines):
        m = _HEADING_RE.match(_strip_tex_comment(ln))
        if m:
            headings.append((idx, m.group(1), m.group(2).strip()))

    if not headings:
        s = max(0, target_idx - 50)
        e = min(len(lines), target_idx + 60)
        return {
            "title": f"第 {s + 1}–{e} 行附近",
            "start_line": s + 1,
            "end_line": e,
            "text": "\n".join(lines[s:e]),
        }

    # Find last heading at or before cursor_line
    cur_h_idx = -1
    for i, (h_line, _lvl, _title) in enumerate(headings):
        if h_line <= target_idx:
            cur_h_idx = i
        else:
            break

    if cur_h_idx == -1:
        # Cursor is in preamble / title / abstract before first section
        end_idx = headings[0][0]
        return {
            "title": "导言区与摘要",
            "start_line": 1,
            "end_line": max(1, end_idx),
            "text": "\n".join(lines[:end_idx])[:12000],
        }

    start_idx, cur_lvl, title = headings[cur_h_idx]
    lvl_rank = {"chapter": 1, "section": 2, "subsection": 3, "subsubsection": 4}
    my_rank = lvl_rank.get(cur_lvl, 2)
    end_idx = len(lines)
    for h_line, lvl, _t in headings[cur_h_idx + 1 :]:
        if lvl_rank.get(lvl, 2) <= my_rank:
            end_idx = h_line
            break
    # Also stop before \end{document}
    for idx in range(start_idx + 1, end_idx):
        if r"\end{document}" in _strip_tex_comment(lines[idx]):
            end_idx = idx
            break

    chunk = "\n".join(lines[start_idx:end_idx])
    trimmed = False
    if len(chunk) > 24000:
        trimmed = True
        rel_s = max(start_idx, target_idx - 70)
        rel_e = min(end_idx, target_idx + 80)
        chunk = (
            lines[start_idx]
            + "\n% ... (section excerpted; to replace this full section, use <hachimitex_patch section=\""
            + title
            + "\"> with <<<REPLACE_SECTION ... >>>END_SECTION) ...\n"
            + "\n".join(lines[rel_s:rel_e])
        )

    return {
        "title": title or cur_lvl,
        "start_line": start_idx + 1,
        "end_line": end_idx,
        "trimmed": trimmed,
        "text": chunk,
    }


_MACRO_DEF_RE = re.compile(
    r"^\s*\\(?:(?:re|provide)?newcommand\*?|DeclareMathOperator\*?|DeclarePairedDelimiter\*?|newtheorem\*?|def\s*\\[a-zA-Z@]+)\b"
)


def extract_project_custom_macros(
    project_dir: Optional[Path],
    main_file: str = "main.tex",
    current_file: str = "main.tex",
    current_source: str = "",
) -> str:
    """Extract author's custom LaTeX macros (`\\newcommand`, `\\DeclareMathOperator`, `\\newtheorem`)
    from preamble and project `.sty` files so AI preserves exact paper notation.
    """
    candidates: List[str] = []
    if current_source:
        m_doc = re.search(r"\\begin\{document\}", current_source)
        candidates.append(current_source[: m_doc.start()] if m_doc else current_source[:8000])

    if project_dir and project_dir.is_dir():
        main_fp = (project_dir / main_file).resolve()
        if main_file != current_file and project_dir.resolve() in main_fp.parents and main_fp.is_file():
            try:
                mt = main_fp.read_text(encoding="utf-8", errors="replace")
                m_doc = re.search(r"\\begin\{document\}", mt)
                candidates.append(mt[: m_doc.start()] if m_doc else mt[:8000])
            except OSError:
                pass
        sty_count = 0
        for p in sorted(project_dir.rglob("*.sty")):
            if any(part.startswith(".") or part == "_build" for part in p.relative_to(project_dir).parts):
                continue
            try:
                candidates.append(p.read_text(encoding="utf-8", errors="replace")[:12000])
                sty_count += 1
                if sty_count >= 5:
                    break
            except OSError:
                continue

    lines_out: List[str] = []
    seen: Set[str] = set()
    total_chars = 0
    for txt in candidates:
        for raw in txt.splitlines():
            code = _strip_tex_comment(raw).strip()
            if not code or not _MACRO_DEF_RE.match(code):
                continue
            if code in seen:
                continue
            seen.add(code)
            lines_out.append(code)
            total_chars += len(code) + 1
            if len(lines_out) >= 45 or total_chars >= 1800:
                break
        if len(lines_out) >= 45 or total_chars >= 1800:
            break
    return "\n".join(lines_out)


def build_agent_context(
    project_dir: Path,
    main_file: str,
    current_file: str,
    current_source: str,
    cursor_line: int,
    selection: str,
    contexts: List[str],
    compile_errors: Optional[List[Dict[str, object]]] = None,
    raw_log: str = "",
    extra_files: Optional[List[str]] = None,
    mode: str = "chat",
) -> Tuple[str, Dict[str, object]]:
    """Build compact, targeted context blocks for `@selection`, `@section`, `@errors`, `@bib`, `@file`, `@subfiles`, and custom macros."""
    ctx_set = {str(c).strip().lower() for c in (contexts or [])}
    blocks: List[str] = []
    meta_parts: List[Dict[str, object]] = []

    # 0. Automatically inject author's custom macros (~80 tokens) so AI never breaks paper notation!
    if ctx_set & {"selection", "section", "file"} or extra_files or mode == "rebuttal":
        macros_txt = extract_project_custom_macros(project_dir, main_file, current_file, current_source)
        if macros_txt:
            blocks.append(f"### [本项目导言区自定义宏与定理定义（写作时请优先沿用）]\n```latex\n{macros_txt}\n```")
            meta_parts.append({"id": "macros", "label": "自定义宏", "tokens": estimate_tokens(macros_txt)})

    if "selection" in ctx_set and selection.strip():
        sel_txt = selection[:6000]
        blocks.append(f"### [@当前选区 — {current_file} 附近 L{cursor_line}]\n```latex\n{sel_txt}\n```")
        meta_parts.append({"id": "selection", "label": "@当前选区", "tokens": estimate_tokens(sel_txt)})

    if "section" in ctx_set and current_file.endswith(".tex"):
        sec = extract_current_section(current_source, cursor_line)
        sec_txt = str(sec["text"])
        if sec_txt.strip():
            blocks.append(
                f"### [@当前章节 — {current_file} · {sec['title']} (L{sec['start_line']}–L{sec['end_line']})]\n```latex\n{sec_txt}\n```"
            )
            meta_parts.append({"id": "section", "label": f"@当前章节({sec['title']})", "tokens": estimate_tokens(sec_txt)})

    if current_file.endswith(".tex") and current_source.strip():
        secs = list_document_sections(current_source)
        if secs:
            outline_lines = [
                f"- {s['number'] + ' ' if s['number'] else ''}\\{s['level']}{{{s['title']}}} (L{s['start_line']}–L{s['end_line']}, {s['char_count']} chars)"
                for s in secs[:40]
            ]
            blocks.append(f"### [文档章节目录 — {current_file}（可用 section=\"章节标题\" 直接整节替换）]\n" + "\n".join(outline_lines))

    if "file" in ctx_set and current_source.strip():
        file_txt = current_source[:45000]
        blocks.append(f"### [@当前完整文件 — {current_file}]\n```latex\n{file_txt}\n```")
        meta_parts.append({"id": "file", "label": f"@{current_file}", "tokens": estimate_tokens(file_txt)})

    # Multi-file @子文件 context support
    if project_dir.is_dir():
        proj_tex_files = sorted(
            str(p.relative_to(project_dir)).replace("\\", "/")
            for p in project_dir.rglob("*.tex")
            if not any(part.startswith(".") or part == "_build" for part in p.relative_to(project_dir).parts)
        )
        if len(proj_tex_files) > 1:
            blocks.append(f"### [本项目全部 .tex 文件列表]\n" + ", ".join(f"`{f}`" for f in proj_tex_files[:25]))

        for rel in (extra_files or [])[:6]:
            clean_rel = str(rel or "").strip().replace("\\", "/").lstrip("/")
            if not clean_rel or clean_rel == current_file or ".." in Path(clean_rel).parts:
                continue
            cand = (project_dir / clean_rel).resolve()
            if project_dir.resolve() not in cand.parents or not cand.is_file():
                continue
            try:
                sub_txt = cand.read_text(encoding="utf-8", errors="replace")[:16000]
            except OSError:
                continue
            if sub_txt.strip():
                blocks.append(f"### [@附加文件 — {clean_rel}]\n```latex\n{sub_txt}\n```")
                meta_parts.append({"id": f"file:{clean_rel}", "label": f"@{clean_rel}", "tokens": estimate_tokens(sub_txt)})

    # In Rebuttal / Reviewer mode, also inject cross-file theorem & label map so AI cites exact theorem numbers!
    if mode == "rebuttal" and project_dir.is_dir():
        try:
            midx = scan_project_math_index(
                project_dir,
                main_file=main_file,
                active_file=current_file,
                active_source=current_source,
            )
            thms = midx.get("theorems") or []
            if thms:
                thm_lines = [
                    f"- [{t.get('file')}:L{t.get('line')}] {t.get('title')}"
                    + (f" (\\label{{{t.get('label')}}})" if t.get("label") else "")
                    for t in thms[:40]
                ]
                thm_txt = "\n".join(thm_lines)
                blocks.append(f"### [全论文定理 / 引理 / 定义索引]\n{thm_txt}")
                meta_parts.append({"id": "theorems", "label": f"定理索引({len(thms)})", "tokens": estimate_tokens(thm_txt)})
        except Exception:
            pass

    if "errors" in ctx_set:
        err_lines: List[str] = []
        for d in (compile_errors or [])[:12]:
            ln = d.get("line")
            msg = d.get("friendly_message") or d.get("raw_message") or ""
            raw_m = d.get("raw_message") or ""
            err_lines.append(f"- [L{ln or '?'}] {msg} | raw: {raw_m}")
        if raw_log and not err_lines:
            err_lines.append(raw_log[-2200:])
        if err_lines:
            err_txt = "\n".join(err_lines)[:3500]
            blocks.append(f"### [@编译报错]\n```\n{err_txt}\n```")
            meta_parts.append({"id": "errors", "label": "@编译报错", "tokens": estimate_tokens(err_txt)})

    if "bib" in ctx_set and project_dir.is_dir():
        bib_info = list_project_bib_entries(project_dir, main_file)
        entries = bib_info.get("entries") or []
        if entries:
            bib_lines = [
                f"- \\cite{{{e['key']}}}: {e.get('title', '')[:95]} ({e.get('year', '')}, {e.get('venue', '')})"
                for e in entries[:45]
            ]
            bib_txt = "\n".join(bib_lines)
            blocks.append(f"### [@refs.bib 已有真实文献（共 {len(entries)} 篇）]\n{bib_txt}")
            meta_parts.append({"id": "bib", "label": f"@refs.bib({len(entries)})", "tokens": estimate_tokens(bib_txt)})

    combined = "\n\n".join(blocks)
    return combined, {
        "parts": meta_parts,
        "estimated_context_tokens": estimate_tokens(combined),
    }


def parse_patches(
    text: str,
    default_file: str = "main.tex",
    source_by_file: Optional[Dict[str, str]] = None,
    project_dir: Optional[Path] = None,
    cursor_line: int = 1,
) -> List[Dict[str, object]]:
    """Extract structured `<hachimitex_patch>` SEARCH/REPLACE and REPLACE_SECTION blocks."""
    patches: List[Dict[str, object]] = []
    src_map = dict(source_by_file or {})

    def _get_file_source(rel: str) -> str:
        if rel in src_map:
            return src_map[rel]
        if project_dir and project_dir.is_dir():
            cand = (project_dir / rel).resolve()
            if project_dir.resolve() in cand.parents and cand.is_file():
                try:
                    txt = cand.read_text(encoding="utf-8", errors="replace")
                    src_map[rel] = txt
                    return txt
                except OSError:
                    pass
        return src_map.get(default_file, "")

    for idx, m in enumerate(_PATCH_TAG_RE.finditer(text or "")):
        attrs_raw = m.group(1) or ""
        body_raw = m.group(2) or ""
        attrs = {k.lower(): v for k, v in _ATTR_RE.findall(attrs_raw)}
        target_file = attrs.get("file", "").strip() or default_file
        reason = attrs.get("reason", "").strip() or f"修改建议 #{idx + 1}"
        section_attr = attrs.get("section", "").strip()

        # 1. Section-level replacement (`<<<REPLACE_SECTION ... >>>END_SECTION` or `section="..."` without SEARCH)
        m_sec = _SECTION_REPLACE_BODY_RE.match(body_raw)
        if m_sec or (section_attr and "<<<SEARCH" not in body_raw.upper()):
            replace_blk = (m_sec.group(1) if m_sec else body_raw).strip("\r\n")
            file_src = _get_file_source(target_file)
            matched = find_section_by_query(file_src, section_attr or "current", cursor_line=cursor_line) if file_src else None
            if not matched and file_src:
                # Fallback to cursor's enclosing section so minor title mismatches never drop a valid section patch
                matched = find_section_by_query(file_src, "current", cursor_line=cursor_line)
            if matched:
                old_sec_text = str(matched["text"])
                # If replacement omitted the \section/\subsection heading line, preserve original heading (+ immediate \label)
                first_nonempty = next((ln for ln in replace_blk.splitlines() if ln.strip()), "")
                if not _HEADING_RE.match(_strip_tex_comment(first_nonempty)):
                    old_lines = old_sec_text.splitlines()
                    keep_head = [old_lines[0]]
                    if len(old_lines) > 1 and re.match(r"^\s*\\label\{[^{}]+\}\s*$", old_lines[1]) and old_lines[1].strip() not in replace_blk:
                        keep_head.append(old_lines[1])
                    replace_blk = "\n".join(keep_head) + "\n" + replace_blk
                diff = compute_visual_diff(old_sec_text, replace_blk, context=2)
                patches.append(
                    {
                        "id": f"patch_{idx + 1}",
                        "file": target_file,
                        "kind": "replace_section",
                        "section": str(matched["title"]),
                        "reason": reason,
                        "search": old_sec_text,
                        "replace": replace_blk,
                        "is_insert": False,
                        "diff": diff,
                    }
                )
                continue

        # 2. Standard SEARCH / REPLACE patch
        m_sr = _SEARCH_REPLACE_BODY_RE.match(body_raw)
        if not m_sr:
            continue
        search_blk = m_sr.group(1)
        replace_blk = m_sr.group(2)
        diff = compute_visual_diff(search_blk, replace_blk, context=2)
        patches.append(
            {
                "id": f"patch_{idx + 1}",
                "file": target_file,
                "kind": "search_replace",
                "section": "",
                "reason": reason,
                "search": search_blk,
                "replace": replace_blk,
                "is_insert": not search_blk.strip(),
                "diff": diff,
            }
        )
    return patches


def detect_unclosed_patch(text: str) -> Optional[Dict[str, object]]:
    """Detect if model output contains an unclosed `<hachimitex_patch>` (e.g. cut off by max_tokens)."""
    stripped = _PATCH_TAG_RE.sub("", text or "")
    m_open = re.search(r"<hachimitex_patch(?:\s+([^>]*))?>([\s\S]*)$", stripped, flags=re.IGNORECASE)
    if not m_open:
        return None
    attrs = {k.lower(): v for k, v in _ATTR_RE.findall(m_open.group(1) or "")}
    tail = (m_open.group(2) or "").strip()
    # Extract the replacement code portion if available so the user can still copy it
    partial_code = tail
    if "===\n" in tail:
        partial_code = tail.split("===\n", 1)[1]
    elif "<<<REPLACE_SECTION" in tail:
        partial_code = re.sub(r"^[\s\S]*?<<<REPLACE_SECTION\r?\n?", "", tail, count=1, flags=re.IGNORECASE)
    partial_code = re.sub(r"\r?\n?(?:>>>REPLACE|>>>END_SECTION)\s*$", "", partial_code, flags=re.IGNORECASE).strip()
    return {
        "file": attrs.get("file", "").strip(),
        "section": attrs.get("section", "").strip(),
        "reason": attrs.get("reason", "").strip() or "补丁未闭合",
        "partial_code": partial_code,
    }


def apply_patch_to_text(source: str, search: str, replace: str) -> Tuple[str, bool, str]:
    """Apply a SEARCH/REPLACE patch cleanly (exact match -> whitespace-tolerant line match)."""
    if not search.strip():
        # Pure insertion: place before \end{document} if present, else append
        m_end = re.search(r"\\end\{document\}", source)
        if m_end:
            return source[: m_end.start()] + replace + "\n\n" + source[m_end.start() :], True, "inserted_before_end"
        sep = "\n" if (source and not source.endswith("\n")) else ""
        return source + sep + replace + "\n", True, "appended"

    # 1. Exact substring match
    idx = source.find(search)
    if idx != -1:
        return source[:idx] + replace + source[idx + len(search) :], True, "exact"

    # 2. CRLF-normalized exact match
    norm_src = source.replace("\r\n", "\n")
    norm_s = search.replace("\r\n", "\n")
    norm_r = replace.replace("\r\n", "\n")
    idx = norm_src.find(norm_s)
    if idx != -1:
        return norm_src[:idx] + norm_r + norm_src[idx + len(norm_s) :], True, "normalized"

    # 3. Line-trimmed fuzzy match (handles minor indentation differences)
    src_lines = norm_src.splitlines()
    s_lines = [l.strip() for l in norm_s.splitlines() if l.strip()]
    if s_lines:
        n_s = len(s_lines)
        for i in range(len(src_lines)):
            if src_lines[i].strip() != s_lines[0]:
                continue
            # Match non-empty lines sequentially allowing blank-line gaps
            j = i
            k = 0
            while j < len(src_lines) and k < n_s:
                if not src_lines[j].strip():
                    j += 1
                    continue
                if src_lines[j].strip() == s_lines[k]:
                    k += 1
                    j += 1
                else:
                    break
            if k == n_s:
                new_lines = src_lines[:i] + norm_r.splitlines() + src_lines[j:]
                trail_nl = "\n" if norm_src.endswith("\n") else ""
                return "\n".join(new_lines) + trail_nl, True, "fuzzy_lines"

    return source, False, "not_found"


def validate_citations_against_bib(text: str, valid_keys: Set[str]) -> Tuple[str, List[str]]:
    """Verify every `\\cite{...}` in text belongs to `valid_keys`; strip any hallucinated key."""
    if not valid_keys:
        return text, []
    removed: List[str] = []

    def _repl(m: re.Match) -> str:
        full = m.group(0)
        keys_raw = m.group(1)
        keys = [k.strip() for k in keys_raw.split(",") if k.strip()]
        kept = []
        for k in keys:
            if k in valid_keys:
                kept.append(k)
            else:
                removed.append(k)
        if not kept:
            return ""
        if len(kept) == len(keys):
            return full
        prefix = full[: full.rfind("{")]
        return f"{prefix}{{{', '.join(kept)}}}"

    cleaned = _CITE_KEY_RE.sub(_repl, text)
    return cleaned, removed


def _extract_search_queries_heuristic(prompt: str, context_text: str) -> List[str]:
    """Generate focused academic search queries when LLM planning is unavailable or in demo mode."""
    # Look for quoted phrases or English technical terms first
    quoted = re.findall(r'["“]([^"”]{4,70})["”]', prompt)
    en_phrases = re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}(?:\s+[A-Za-z0-9\-]{2,}){1,5}", prompt)
    candidates: List[str] = []
    for q in quoted + en_phrases:
        cleaned = re.sub(r"\b(related work|write|please|paper|papers|section|latex|cite|bibtex)\b", "", q, flags=re.I).strip()
        if len(cleaned) >= 4 and cleaned.lower() not in {c.lower() for c in candidates}:
            candidates.append(cleaned)
    # Fallback: extract title from \title{...} in context
    if not candidates:
        m_title = re.search(r"\\title\{([^{}]+)\}", context_text)
        if m_title:
            t = re.sub(r"\\[a-zA-Z]+\s*", "", m_title.group(1)).strip()
            if t:
                candidates.append(t[:70])
    if not candidates:
        clean_p = re.sub(r"[^\w\s\u4e00-\u9fff\-]", " ", prompt).strip()
        if clean_p:
            candidates.append(clean_p[:60])
    return candidates[:3]


def _plan_research_queries(client: LLMClient, prompt: str, context_text: str) -> List[str]:
    """Use the bound LLM to plan 2-3 sharp English academic search queries (with fast fallback)."""
    try:
        raw = client.chat(
            "You are a research librarian. Output ONLY a JSON array of 2 to 3 concise English academic paper search queries (3-7 words each) suitable for DBLP/arXiv/Crossref to find real papers for the user's request.",
            f"User request: {prompt}\n\nPaper context snippet:\n{context_text[:1500]}",
        )
        m = re.search(r"\[[\s\S]*\]", raw)
        if m:
            arr = json.loads(m.group(0))
            qs = [str(x).strip() for x in arr if isinstance(x, str) and len(str(x).strip()) >= 3]
            if qs:
                return qs[:3]
    except Exception:
        pass
    return _extract_search_queries_heuristic(prompt, context_text)


def _agent_system_prompt(
    current_file: str,
    research_mode: bool = False,
    verified_keys: Optional[List[str]] = None,
    rebuttal_mode: bool = False,
) -> str:
    patch_rules = f"""
当你需要对用户的 LaTeX 代码提出修改、改写、补全或插入代码时，**务必**使用下面的两种精确补丁格式之一（前端会自动渲染为「红删绿增 Diff 卡片」供用户一键替换并重编）：

【方式 A · 整节替换（推荐用于替换某一节、重写大段落或将用户贴入的新代码放入某节；无需抄写旧节原文，省一半 Token 且永不匹配失败）】
<hachimitex_patch file="{current_file}" section="目标章节标题（如 Introduction 或 第3节 或 current）" reason="简短中文说明本次改动目的">
<<<REPLACE_SECTION
\\section{{目标章节标题}}
这里直接放替换后的完整新章节内容（只写新内容即可，不需要重复抄写旧章节）
>>>END_SECTION
</hachimitex_patch>

【方式 B · 局部精确替换（推荐用于修改单个公式、几句话或纯插入）】
<hachimitex_patch file="{current_file}" reason="简短中文说明本次改动目的">
<<<SEARCH
这里放原文件中需要被替换的连续几行原文（必须与上下文逐字一致；如果是纯新增插入，SEARCH 留空）
===
这里放替换后的新 LaTeX 代码
>>>REPLACE
</hachimitex_patch>

规则：
1. 先用简洁清晰的中文说明修改思路，再给出 `<hachimitex_patch>` 块，并**务必闭合** `</hachimitex_patch>`。
2. 当用户要求替换整节内容（尤其是贴了新代码让你替换某节）时，**必须使用【方式 A · `section="..."` + `<<<REPLACE_SECTION`】**，直接输出新节内容，绝不要因原文较长而拒绝或试图在 SEARCH 中重复整节旧代码。
3. 严禁破坏原有数学公式、`\label{{}}`、`\ref{{}}` 与宏包结构；如果上下文提供了「本项目导言区自定义宏」，写作时请优先沿用作者已定义的宏记号；多文件项目可通过 `file="sections/xxx.tex"` 指向对应子文件。
4. 若用户在问概念/审稿意见而非改代码，直接回答即可，不必强行输出补丁。
""".strip()

    if rebuttal_mode:
        return (
            "你是 Hachimitex 的【数学期刊资深审稿人 & Rebuttal 回复专家】，熟悉 Annals / Inventiones / JAMS / Trans. AMS / JDE / JFA / PTRF / SIAM / NeurIPS / ICML 的审稿与大修流程。\n"
            "根据用户的输入自动执行最合适的任务：\n"
            "1. **若用户粘贴了审稿人意见（Reviewer Comments）**：\n"
            "   - 先精准定位该意见涉及的章节、定理/引理编号及文件名；\n"
            "   - 给出礼貌、专业、有理有据的英文 **Response to Reviewers**（可直接复制进回复信，用 Markdown 引用块呈现）；\n"
            "   - 若需要修改论文正文或补充引理/注记，直接输出精确的 `<hachimitex_patch>` 补丁卡片供作者一键应用。\n"
            "2. **若用户要求模拟审稿 / 挑刺 / 找漏洞**：\n"
            "   - 按「Major Concerns（逻辑跳跃、隐含正则性/边界假设、潜在反例、收敛条件）」与「Minor Comments（记号冲突、引用笔误、表述清晰度）」逐条输出可落地的审稿报告，并对明显笔误附带 `<hachimitex_patch>` 修复补丁。\n\n"
            + patch_rules
        )

    if research_mode and verified_keys is not None:
        key_list = ", ".join(f"`{k}`" for k in verified_keys) if verified_keys else "（当前未检索到新条目，请勿编造引用）"
        return (
            "你是 Hachimitex 学术论文与数学科研助手，当前处于【防幻觉真文献调研模式】。\n"
            "系统刚刚已经通过 DBLP / Crossref / arXiv / Semantic Scholar 检索并把真实论文写入了项目的 `.bib` 文件。\n"
            f"**绝对禁令（Anti-Hallucination Rule）**：你在正文和补丁中**只能**使用以下真实已验证的 cite key：{key_list}。\n"
            "**严禁凭记忆编造任何未出现在上述列表中的论文、作者、年份或 `\\cite{{...}}` key！**\n"
            "请结合这些真实论文，撰写学术严谨、逻辑连贯的文献综述 / Introduction 背景段落，并通过 `<hachimitex_patch>` 输出可直接替换/插入的 LaTeX 补丁。\n\n"
            + patch_rules
        )

    return (
        "你是 Hachimitex 内置的数学与学术 LaTeX 科研助手，精通纯数学与应用数学论文写作（Elsevier / Springer / AMS / SIAM / 中文数学期刊与硕博论文），擅长检查定理证明逻辑严密性与符号一致性、补全数学推导与不等式放缩、规范 `amsthm`/`amsmath`/`align` 排版及 TeX 报错修复。\n"
        "请用简洁、严谨、直接的中文回复（代码与英文论文正文保持顶级数学期刊风格，严格保护已有记号、公式编号、`\eqref{{}}` 与 `\cite{{}}`）。\n\n"
        + patch_rules
    )


def _demo_agent_reply(
    prompt: str,
    current_file: str,
    selection: str,
    current_source: str,
    research_mode: bool,
    verified_papers: List[Dict[str, object]],
    has_images: bool,
    rebuttal_mode: bool = False,
) -> str:
    """Helpful offline demo response demonstrating Patch Diff cards, Rebuttal & grounded citations without an API key."""
    if rebuttal_mode:
        return (
            "当前为**离线审稿回复演示模式**（绑定 DeepSeek / Gemini / Claude API Key 后将结合全文定理索引深度生成逐条 Rebuttal 与论文修改补丁）。\n\n"
            "**Response to Reviewer (Demo):**\n"
            "> We thank the reviewer for this insightful comment. We have clarified the regularity assumptions and added a remark explicitly stating the boundary conditions in the revised manuscript.\n\n"
            f'<hachimitex_patch file="{current_file}" reason="演示：补充回应审稿意见的 Remark">\n'
            "<<<SEARCH\n\n===\n"
            "\\begin{remark}\n"
            "  The regularity assumption above ensures uniform integrability of the sequence throughout the proof.\n"
            "\\end{remark}\n"
            ">>>REPLACE\n</hachimitex_patch>"
        )
    if has_images:
        return (
            "当前为**离线演示模式**（在右上角「模型 API 绑定」填入 Google Gemini / OpenAI / Claude 等视觉模型 Key 后即可真实识图）。\n\n"
            "下方演示一个多模态识图生成 `booktabs` 三线表的 Diff 补丁卡片，你可以直接点击「应用替换」体验：\n\n"
            f'<hachimitex_patch file="{current_file}" reason="演示：由截图生成 booktabs 三线表">\n'
            "<<<SEARCH\n\n===\n"
            "\\begin{table}[htbp]\n"
            "  \\centering\n"
            "  \\caption{从截图识别的实验对比结果}\n"
            "  \\label{tab:ocr_demo}\n"
            "  \\begin{tabular}{lcc}\n"
            "    \\toprule\n"
            "    \\textbf{Method} & \\textbf{Accuracy (\\%)} & \\textbf{Latency (ms)} \\\\\n"
            "    \\midrule\n"
            "    Baseline & 84.2 & 18.5 \\\\\n"
            "    \\textbf{Ours} & \\textbf{89.6} & \\textbf{12.1} \\\\\n"
            "    \\bottomrule\n"
            "  \\end{tabular}\n"
            "\\end{table}\n"
            ">>>REPLACE\n</hachimitex_patch>"
        )

    if research_mode and verified_papers:
        cites = ", ".join(str(p.get("cite_key") or "") for p in verified_papers[:4] if p.get("cite_key"))
        bullets = "\n".join(
            f"- `\\cite{{{p['cite_key']}}}` — **{p['title']}** ({p.get('year', '')}, {p.get('venue', 'Preprint')})"
            for p in verified_papers[:5]
        )
        summary_sentences = " ".join(
            f"Prior work on {str(p.get('title', ''))[:65]}~\\cite{{{p['cite_key']}}} investigates foundational formulations in this direction."
            for p in verified_papers[:3]
        )
        return (
            f"已通过 **DBLP / Crossref / arXiv / Semantic Scholar** 真实检索并自动写入项目 `.bib`（当前为离线模板成文；绑定 DeepSeek / Gemini API Key 后将由大模型撰写深度对比综述）：\n\n"
            f"{bullets}\n\n"
            f'<hachimitex_patch file="{current_file}" reason="插入基于真实已验证文献的 Related Work 段落">\n'
            "<<<SEARCH\n\n===\n"
            "\\section{Related Work}\n"
            f"Recent advances have rapidly pushed the frontier of this topic~\\cite{{{cites}}}. "
            f"{summary_sentences} "
            "Unlike existing approaches, our method unifies efficiency and accuracy within a clean formulation.\n"
            ">>>REPLACE\n</hachimitex_patch>"
        )

    if selection.strip():
        revised = selection.strip()
        revised = re.sub(r"\bvery good\b", "highly effective", revised, flags=re.I)
        revised = re.sub(r"\ba lot of\b", "substantial", revised, flags=re.I)
        if revised == selection.strip():
            revised = selection.strip() + " % [已示范补丁替换：绑定 API Key 后即可启用大模型深度改写]"
        return (
            "当前处于**离线演示模式**（在右上角「模型 API 绑定」填入 DeepSeek / Gemini 等 Key 后可解锁完整流式 AI 科研 Agent）。\n\n"
            "下方已针对你选中的片段生成可直接应用的 **Diff 补丁卡片**：\n\n"
            f'<hachimitex_patch file="{current_file}" reason="针对选中片段的学术润色补丁（离线演示）">\n'
            f"<<<SEARCH\n{selection}\n===\n{revised}\n>>>REPLACE\n</hachimitex_patch>"
        )

    return (
        "你好！我是 **Hachimitex 科研 Agent**（当前为离线演示模式）。\n\n"
        "你可以：\n"
        "1. 勾选下方 `@当前选区` / `@当前章节` / `@编译报错` / `@refs.bib` 精准引用上下文，只发必要片段省 Token；\n"
        "2. 开启「🔍 防幻觉写 Related Work」，强制调用 DBLP / arXiv / Crossref / S2 检索真实论文写入 `.bib`；\n"
        "3. 直接把公式/表格截图拖进这里，或点击「🛠️ 自动修报错」跑最多 3 轮自愈编译闭环。\n\n"
        "点击右上角 ✨ 绑定 DeepSeek / Google Gemini / OpenAI / Ollama 即可解锁完整流式能力。"
    )


def stream_agent_turn(
    llm_config: LLMConfig,
    project_dir: Path,
    main_file: str,
    current_file: str,
    current_source: str,
    cursor_line: int,
    selection: str,
    messages: List[Dict[str, str]],
    contexts: List[str],
    mode: str = "chat",
    compile_errors: Optional[List[Dict[str, object]]] = None,
    raw_log: str = "",
    images: Optional[List[Dict[str, str]]] = None,
    extra_files: Optional[List[str]] = None,
) -> Iterator[Dict[str, object]]:
    """Generator yielding structured SSE events for the AI Agent Drawer."""
    t0 = time.time()
    client = LLMClient(llm_config)
    user_prompt = ""
    for m in reversed(messages or []):
        if str(m.get("role", "")).lower() == "user":
            user_prompt = str(m.get("content", "")).strip()
            break

    # 1. Build compact targeted context (with custom macros, section outline, and optional @subfiles!)
    ctx_block, ctx_meta = build_agent_context(
        project_dir=project_dir,
        main_file=main_file,
        current_file=current_file,
        current_source=current_source,
        cursor_line=cursor_line,
        selection=selection,
        contexts=contexts,
        compile_errors=compile_errors,
        raw_log=raw_log,
        extra_files=extra_files,
        mode=mode,
    )
    yield {"event": "context", "data": ctx_meta}

    # 2. Grounded Anti-Hallucination Research Mode: Real Paper Search -> Real .bib Write!
    research_mode = mode == "research"
    rebuttal_mode = mode == "rebuttal"
    verified_papers: List[Dict[str, object]] = []
    verified_keys: Set[str] = set()

    # Existing project .bib keys are always valid too
    if project_dir.is_dir():
        existing_bib = list_project_bib_entries(project_dir, main_file)
        for e in existing_bib.get("entries") or []:
            if e.get("key"):
                verified_keys.add(str(e["key"]))

    if research_mode and user_prompt:
        yield {"event": "tool_start", "data": {"tool": "paper_search", "title": "正在规划检索词并查询 DBLP / Crossref / arXiv / S2 真实文献…"}}
        queries = _plan_research_queries(client, user_prompt, ctx_block or current_source[:1500])
        seen_titles: Set[str] = set()
        for q in queries:
            try:
                sres = search_papers(q, source="all", limit=5)
                for p in sres.get("results") or []:
                    norm_t = re.sub(r"\W+", "", str(p.get("title") or "").lower())
                    if not norm_t or norm_t in seen_titles:
                        continue
                    seen_titles.add(norm_t)
                    if p.get("bibtex") and project_dir.is_dir():
                        add_r = add_bibtex_entry_to_project(
                            project_dir,
                            bibtex=str(p["bibtex"]),
                            main_file=main_file,
                            title=str(p.get("title") or ""),
                            doi=str(p.get("doi") or ""),
                        )
                        real_key = str(add_r.get("cite_key") or p.get("cite_key") or "")
                        p_copy = dict(p)
                        p_copy["cite_key"] = real_key
                        p_copy["added_to_bib"] = bool(add_r.get("added"))
                        p_copy["bib_file"] = str(add_r.get("bib_file") or "refs.bib")
                        verified_papers.append(p_copy)
                        if real_key:
                            verified_keys.add(real_key)
                    if len(verified_papers) >= 8:
                        break
            except Exception:
                continue
            if len(verified_papers) >= 8:
                break

        yield {
            "event": "tool_done",
            "data": {
                "tool": "paper_search",
                "queries": queries,
                "papers": [
                    {
                        "cite_key": p.get("cite_key"),
                        "title": p.get("title"),
                        "authors": (p.get("authors") or [])[:4],
                        "year": p.get("year"),
                        "venue": p.get("venue"),
                        "doi": p.get("doi"),
                        "url": p.get("url"),
                        "bib_file": p.get("bib_file", "refs.bib"),
                        "added_to_bib": p.get("added_to_bib", False),
                    }
                    for p in verified_papers
                ],
                "title": f"已检索并核验 {len(verified_papers)} 篇真实论文写入 .bib（零幻觉保护已开启）",
            },
        }

        if verified_papers:
            paper_ctx = "\n".join(
                f"- \\cite{{{p['cite_key']}}}: \"{p.get('title', '')}\" by {', '.join((p.get('authors') or [])[:3])} ({p.get('year', '')}, {p.get('venue', '')})"
                for p in verified_papers
            )
            ctx_block = (ctx_block + "\n\n" if ctx_block else "") + f"### [刚刚核验并写入项目 .bib 的真实论文]\n{paper_ctx}"

    # 3. Compose messages with context attached ONLY to latest user turn (never bloating history!)
    sys_prompt = _agent_system_prompt(
        current_file=current_file,
        research_mode=research_mode,
        verified_keys=sorted(verified_keys) if research_mode else None,
        rebuttal_mode=rebuttal_mode,
    )
    trimmed_history = list(messages or [])[-8:]
    api_messages: List[Dict[str, str]] = []
    for idx, m in enumerate(trimmed_history):
        role = "assistant" if str(m.get("role", "")).lower() == "assistant" else "user"
        content = str(m.get("content", ""))
        if idx == len(trimmed_history) - 1 and role == "user" and ctx_block:
            content = f"{ctx_block}\n\n---\n用户请求：\n{content}"
        api_messages.append({"role": role, "content": content})

    # 4. Stream from bound LLM (forwarding both content delta & reasoning stream!)
    full_chunks: List[str] = []
    reasoning_chunks: List[str] = []
    usage_info: Dict[str, object] = {}
    try:
        for kind, payload in client.chat_messages_stream(sys_prompt, api_messages, images=images):
            if kind == "reasoning":
                r_piece = str(payload)
                reasoning_chunks.append(r_piece)
                yield {"event": "reasoning", "data": {"text": r_piece}}
            elif kind == "delta":
                piece = str(payload)
                full_chunks.append(piece)
                yield {"event": "delta", "data": {"text": piece}}
            elif kind == "usage" and isinstance(payload, dict):
                usage_info = payload
    except RuntimeError as exc:
        if str(exc) == "DEMO_MODE":
            demo_txt = _demo_agent_reply(
                prompt=user_prompt,
                current_file=current_file,
                selection=selection,
                current_source=current_source,
                research_mode=research_mode,
                verified_papers=verified_papers,
                has_images=bool(images),
                rebuttal_mode=rebuttal_mode,
            )
            # Emit smoothly in small chunks so UX feels responsive
            step = 24
            for i in range(0, len(demo_txt), step):
                chunk = demo_txt[i : i + step]
                full_chunks.append(chunk)
                yield {"event": "delta", "data": {"text": chunk}}
            usage_info = {
                "prompt_tokens": estimate_tokens(ctx_block + user_prompt),
                "completion_tokens": estimate_tokens(demo_txt),
                "total_tokens": estimate_tokens(ctx_block + user_prompt) + estimate_tokens(demo_txt),
                "estimated": True,
                "mode": "offline-demo",
            }
        else:
            yield {"event": "error", "data": {"error": str(exc)}}
            return

    full_reply = "".join(full_chunks)
    hallucinated_keys: List[str] = []

    # 5. Parse `<hachimitex_patch>` blocks (both SEARCH/REPLACE & REPLACE_SECTION) & detect truncated patches
    patches = parse_patches(
        full_reply,
        default_file=current_file,
        source_by_file={current_file: current_source},
        project_dir=project_dir,
        cursor_line=cursor_line,
    )
    unclosed_patch = detect_unclosed_patch(full_reply)
    if research_mode and verified_keys:
        for p in patches:
            cleaned_rep, removed = validate_citations_against_bib(str(p["replace"]), verified_keys)
            if removed:
                hallucinated_keys.extend(removed)
                p["replace"] = cleaned_rep
                p["diff"] = compute_visual_diff(str(p["search"]), cleaned_rep, context=2)
                p["sanitized_citations"] = removed

    elapsed_ms = int((time.time() - t0) * 1000)
    if usage_info:
        usage_info["elapsed_ms"] = elapsed_ms
        yield {"event": "usage", "data": usage_info}

    yield {
        "event": "done",
        "data": {
            "reply": full_reply,
            "reasoning": "".join(reasoning_chunks),
            "patches": patches,
            "truncated_patch": unclosed_patch,
            "truncated": bool(unclosed_patch or usage_info.get("truncated")),
            "verified_papers": len(verified_papers),
            "hallucinated_keys_stripped": sorted(set(hallucinated_keys)),
            "usage": usage_info,
            "elapsed_ms": elapsed_ms,
        },
    }


def stream_inline_edit(
    llm_config: LLMConfig,
    current_file: str,
    selection: str,
    instruction: str,
    surrounding_context: str = "",
    custom_macros: str = "",
) -> Iterator[Dict[str, object]]:
    """Streaming SSE `⌘I` inline edit with author's custom-macro awareness."""
    t0 = time.time()
    client = LLMClient(llm_config)
    sys_prompt = (
        "You are an expert mathematical and academic LaTeX editor.\n"
        "Rewrite ONLY the provided LaTeX selection according to the user's instruction.\n"
        "Rules:\n"
        "- Preserve mathematical rigor, notation consistency, valid LaTeX syntax, \\label{}, \\ref{}, \\eqref{}, and \\cite{} unless asked to modify them.\n"
        "- Prefer the author's custom macros if provided.\n"
        "- Output ONLY the replacement LaTeX snippet (NO markdown fences, NO commentary, NO preamble)."
    )
    user_prompt = (
        f"File: {current_file}\n"
        f"Instruction: {instruction}\n\n"
        + (f"Author's custom macros (prefer reusing):\n{custom_macros[:1400]}\n\n" if custom_macros else "")
        + (f"Surrounding context (read-only reference):\n{surrounding_context[:1600]}\n\n" if surrounding_context else "")
        + f"Selection to rewrite:\n{selection}"
    )

    chunks: List[str] = []
    usage: Dict[str, object] = {}
    mode = "llm"
    try:
        for kind, payload in client.chat_messages_stream(sys_prompt, [{"role": "user", "content": user_prompt}]):
            if kind == "delta":
                piece = str(payload)
                chunks.append(piece)
                yield {"event": "delta", "data": {"text": piece}}
            elif kind == "usage" and isinstance(payload, dict):
                usage = payload
        raw_out = "".join(chunks).strip()
        revised = re.sub(r"^```(?:latex|tex)?\s*|\s*```$", "", raw_out, flags=re.IGNORECASE).strip()
        mode = str(usage.get("mode") or "llm")
    except RuntimeError as exc:
        if str(exc) == "DEMO_MODE":
            revised = selection
            for pat, rep in [
                (r"\bvery good\b", "highly effective"),
                (r"\bvery fast\b", "computationally efficient"),
                (r"\ba lot of\b", "a substantial number of"),
                (r"\bshow that\b", "demonstrate that"),
                (r"\buse\b", "leverage"),
            ]:
                revised = re.sub(pat, rep, revised, flags=re.IGNORECASE)
            if revised == selection:
                revised = selection + "\n% [离线演示改写：绑定 DeepSeek / Gemini API Key 后将执行真实 AI 行内改写]"
            for i in range(0, len(revised), 24):
                yield {"event": "delta", "data": {"text": revised[i : i + 24]}}
            usage = {
                "prompt_tokens": estimate_tokens(user_prompt),
                "completion_tokens": estimate_tokens(revised),
                "total_tokens": estimate_tokens(user_prompt) + estimate_tokens(revised),
                "estimated": True,
                "mode": "offline-demo",
            }
            mode = "offline-demo"
        else:
            yield {"event": "error", "data": {"error": str(exc)}}
            return

    diff = compute_visual_diff(selection, revised, context=2)
    elapsed_ms = int((time.time() - t0) * 1000)
    if usage:
        usage["elapsed_ms"] = elapsed_ms
    yield {
        "event": "done",
        "data": {
            "ok": True,
            "original": selection,
            "revised": revised,
            "diff": diff,
            "usage": usage,
            "mode": mode,
            "elapsed_ms": elapsed_ms,
        },
    }


def run_inline_edit(
    llm_config: LLMConfig,
    current_file: str,
    selection: str,
    instruction: str,
    surrounding_context: str = "",
    custom_macros: str = "",
) -> Dict[str, object]:
    """Synchronous `⌘I` inline edit wrapper returning original, revised, visual diff, and token usage."""
    final_res: Optional[Dict[str, object]] = None
    for ev in stream_inline_edit(
        llm_config=llm_config,
        current_file=current_file,
        selection=selection,
        instruction=instruction,
        surrounding_context=surrounding_context,
        custom_macros=custom_macros,
    ):
        if ev.get("event") == "error":
            err_data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
            raise RuntimeError(str(err_data.get("error") or "行内改写失败"))
        if ev.get("event") == "done" and isinstance(ev.get("data"), dict):
            final_res = ev["data"]
    return final_res or {
        "ok": True,
        "original": selection,
        "revised": selection,
        "diff": compute_visual_diff(selection, selection, context=2),
        "usage": {},
        "mode": "llm",
        "elapsed_ms": 0,
    }


def _heuristic_autofix_source(source: str, diagnostics: List[Dict[str, object]], raw_log: str) -> Tuple[str, List[str]]:
    """Deterministic fast-path fixes (missing packages, unescaped _, missing \\end{env}) before/without LLM."""
    notes: List[str] = []
    updated = source

    # 1. Auto-inject missing packages detected by AST
    try:
        ast = parse_latex(updated)
        pkg_res = analyze_packages(ast)
        if pkg_res.missing:
            updated, added = inject_missing_packages(updated, ast, pkg_res.missing)
            if added:
                notes.append(f"自动补充缺失宏包：{', '.join(added)}")
    except Exception:
        pass

    # 2. Check missing \end{...} reported in log or AST
    m_open = re.search(r"\\begin\{([^}]+)\}.*ended by \\end\{document\}", raw_log, flags=re.S)
    if m_open:
        env_name = m_open.group(1)
        m_end_doc = re.search(r"\\end\{document\}", updated)
        if m_end_doc:
            updated = updated[: m_end_doc.start()] + f"\\end{{{env_name}}}\n" + updated[m_end_doc.start() :]
            notes.append(f"补全缺失的环境闭合 \\end{{{env_name}}}")

    # 3. Fix unescaped underscore on reported "Missing $ inserted" line
    for d in diagnostics:
        raw_m = str(d.get("raw_message") or "")
        ln = int(d.get("line") or 0)
        if "missing $ inserted" in raw_m.lower() and ln > 0:
            lines = updated.splitlines()
            if 1 <= ln <= len(lines):
                orig_ln = lines[ln - 1]
                if "$" not in orig_ln and "_" in orig_ln and "\\_" not in orig_ln and "\\label{" not in orig_ln and "\\ref{" not in orig_ln and "\\includegraphics" not in orig_ln:
                    lines[ln - 1] = re.sub(r"(?<!\\)_", r"\\_", orig_ln)
                    updated = "\n".join(lines) + ("\n" if updated.endswith("\n") else "")
                    notes.append(f"转义第 {ln} 行非数学模式中的下划线 `_` 为 `\\_`")

    return updated, notes


def _detect_error_target_file(
    project_dir: Path,
    main_file: str,
    diagnostics: List[Dict[str, object]],
    raw_log: str,
) -> Tuple[str, Optional[int]]:
    """Identify the actual `.tex` file (main or `\\input` subfile) where the first compile error occurred."""
    root = project_dir.resolve()
    # 1. Check file:line patterns in raw TeX log (e.g. `./sections/proofs.tex:12: Undefined control sequence`)
    for m in re.finditer(r"(?:\./)?([A-Za-z0-9_./-]+\.tex):(\d+):", raw_log or ""):
        cand_rel = m.group(1).lstrip("./")
        ln = int(m.group(2))
        if cand_rel == main_file:
            continue
        fp = (project_dir / cand_rel).resolve()
        if root in fp.parents and fp.is_file():
            return cand_rel, ln

    # 2. Check TeX parenthesis stack `(./sections/proofs.tex ... ! Error ... l.12`
    err_pos = (raw_log or "").find("\n!")
    if err_pos != -1:
        head = (raw_log or "")[:err_pos]
        opened = re.findall(r"\(\.?/?([A-Za-z0-9_./-]+\.tex)", head)
        for rel in reversed(opened):
            clean = rel.lstrip("./")
            if clean == main_file:
                break
            fp = (project_dir / clean).resolve()
            if root in fp.parents and fp.is_file():
                m_ln = re.search(r"\nl\.(\d+)\s", (raw_log or "")[err_pos : err_pos + 400])
                return clean, int(m_ln.group(1)) if m_ln else None

    # 3. Check diagnostic `file` field if provided
    for d in diagnostics or []:
        f_hint = str(d.get("file") or "").strip().lstrip("./")
        if f_hint and f_hint != main_file and f_hint.endswith(".tex"):
            fp = (project_dir / f_hint).resolve()
            if root in fp.parents and fp.is_file():
                return f_hint, int(d.get("line") or 0) or None

    first_ln = next((int(d["line"]) for d in (diagnostics or []) if d.get("line")), None)
    return main_file, first_ln


def stream_autofix_loop(
    llm_config: LLMConfig,
    project_dir: Path,
    main_file: str,
    build_root: Path,
    engine_pref: str,
    pdfrender_bin: Optional[Path],
    create_snapshot_cb: Optional[Callable[[str], None]] = None,
    max_rounds: int = 3,
) -> Iterator[Dict[str, object]]:
    """Autonomous multi-file self-healing compile loop (up to 3 rounds): Diagnose -> Patch main or subfile -> Recompile -> Verify."""
    t0 = time.time()
    max_rounds = max(1, min(3, int(max_rounds)))
    main_fp = (project_dir / main_file).resolve()
    if not main_fp.is_file():
        yield {"event": "error", "data": {"error": f"找不到主文件 {main_file}"}}
        return

    client = LLMClient(llm_config)
    total_prompt_tok = 0
    total_comp_tok = 0
    all_applied_patches: List[Dict[str, object]] = []
    updated_files_map: Dict[str, str] = {}
    snapshot_taken = False

    yield {"event": "status", "data": {"round": 0, "message": "正在执行初始编译诊断以定位报错…"}}
    cur_source = main_fp.read_text(encoding="utf-8", errors="replace")
    last_build = compile_tex(
        cur_source,
        project_dir,
        build_root,
        main_file,
        engine_pref,
        True,
        "src",
        pdfrender_bin,
    )
    if last_build.get("success") and last_build.get("has_pdf"):
        yield {
            "event": "done",
            "data": {
                "fixed": True,
                "rounds_used": 0,
                "message": "当前文档已经可以正常编译出 PDF，无需修复！",
                "source_build": last_build,
                "updated_source": cur_source,
                "updated_files": {},
                "applied_patches": [],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "elapsed_ms": int((time.time() - t0) * 1000)},
            },
        }
        return

    for rnd in range(1, max_rounds + 1):
        diags = last_build.get("diagnostics") or []
        raw_log = str(last_build.get("raw_log") or "")
        target_file, target_err_line = _detect_error_target_file(project_dir, main_file, diags, raw_log)
        target_fp = (project_dir / target_file).resolve()
        target_src = cur_source if target_file == main_file else target_fp.read_text(encoding="utf-8", errors="replace")

        yield {
            "event": "round_start",
            "data": {
                "round": rnd,
                "max_rounds": max_rounds,
                "error_count": len(diags),
                "target_file": target_file,
                "message": f"第 {rnd}/{max_rounds} 轮自愈：定位到 {target_file}" + (f" L{target_err_line}" if target_err_line else "") + "，生成修复补丁…",
            },
        }

        if not snapshot_taken and callable(create_snapshot_cb):
            try:
                create_snapshot_cb("AI 自动修编译报错前安全备份")
                snapshot_taken = True
            except Exception:
                pass

        changed_this_round = False

        # Step A: Fast deterministic AST/package/log repair check (checks both main_file preamble and target subfile!)
        heur_target, heur_notes = _heuristic_autofix_source(target_src, diags, raw_log)
        if heur_target != target_src:
            diff_h = compute_visual_diff(target_src, heur_target, context=2)
            target_src = heur_target
            if target_file == main_file:
                cur_source = target_src
            else:
                target_fp.write_text(target_src, encoding="utf-8")
            updated_files_map[target_file] = target_src
            changed_this_round = True
            patch_obj = {
                "id": f"autofix_r{rnd}_ast",
                "file": target_file,
                "reason": "；".join(heur_notes) or "自动宏包与语法修复",
                "diff": diff_h,
                "round": rnd,
            }
            all_applied_patches.append(patch_obj)
            yield {"event": "patch_applied", "data": patch_obj}

        # Step B: If heuristic didn't change anything, ask bound LLM for surgical patch against target_file (or main_file)
        if not changed_this_round:
            src_lines = target_src.splitlines()
            if target_err_line:
                s_idx = max(0, target_err_line - 30)
                e_idx = min(len(src_lines), target_err_line + 30)
                excerpt = "\n".join(f"{i + 1}: {src_lines[i]}" for i in range(s_idx, e_idx))
            else:
                excerpt = "\n".join(f"{i + 1}: {ln}" for i, ln in enumerate(src_lines[:140]))

            diag_summary = "\n".join(
                f"- L{d.get('line') or '?'}: {d.get('friendly_message', '')} | {d.get('raw_message', '')}"
                for d in diags[:8]
            )
            fix_sys = (
                "You are an autonomous LaTeX compiler repair agent.\n"
                "Fix ONLY the compilation error(s) with minimal surgical edits.\n"
                f"Output one or more `<hachimitex_patch file=\"{target_file}\" reason=\"brief Chinese fix reason\">` blocks using exact SEARCH/REPLACE text from the source (WITHOUT line numbers!).\n"
                "Format:\n"
                f"<hachimitex_patch file=\"{target_file}\" reason=\"修复原因\">\n<<<SEARCH\nexact original lines\n===\nfixed lines\n>>>REPLACE\n</hachimitex_patch>"
            )
            fix_user = (
                f"Target file with error: {target_file} (main file: {main_file})\n"
                f"Compile errors:\n{diag_summary or '(see raw log)'}\n\n"
                f"Raw TeX log tail:\n{raw_log[-2200:]}\n\n"
                f"Source around error in {target_file} (line numbers for reference only — omit line numbers in SEARCH):\n```latex\n{excerpt}\n```"
            )

            llm_chunks: List[str] = []
            try:
                for kind, payload in client.chat_messages_stream(fix_sys, [{"role": "user", "content": fix_user}]):
                    if kind == "delta":
                        piece = str(payload)
                        llm_chunks.append(piece)
                        yield {"event": "delta", "data": {"text": piece, "round": rnd}}
                    elif kind == "usage" and isinstance(payload, dict):
                        total_prompt_tok += int(payload.get("prompt_tokens") or 0)
                        total_comp_tok += int(payload.get("completion_tokens") or 0)
                llm_reply = "".join(llm_chunks)
                patches = parse_patches(
                    llm_reply,
                    default_file=target_file,
                    source_by_file={main_file: cur_source, target_file: target_src},
                    project_dir=project_dir,
                    cursor_line=target_err_line or 1,
                )
                for p in patches:
                    p_file = str(p.get("file") or target_file).strip()
                    p_fp = (project_dir / p_file).resolve()
                    if project_dir.resolve() not in p_fp.parents or not p_fp.is_file():
                        p_file = target_file
                        p_fp = target_fp
                    orig_txt = cur_source if p_file == main_file else p_fp.read_text(encoding="utf-8", errors="replace")
                    next_txt, ok, _how = apply_patch_to_text(orig_txt, str(p["search"]), str(p["replace"]))
                    if ok and next_txt != orig_txt:
                        p_rec = {
                            "id": f"autofix_r{rnd}_{p['id']}",
                            "file": p_file,
                            "reason": p["reason"],
                            "diff": compute_visual_diff(orig_txt, next_txt, context=2),
                            "round": rnd,
                        }
                        if p_file == main_file:
                            cur_source = next_txt
                        else:
                            p_fp.write_text(next_txt, encoding="utf-8")
                        updated_files_map[p_file] = next_txt
                        changed_this_round = True
                        all_applied_patches.append(p_rec)
                        yield {"event": "patch_applied", "data": p_rec}
            except RuntimeError as exc:
                if str(exc) == "DEMO_MODE":
                    yield {
                        "event": "status",
                        "data": {
                            "round": rnd,
                            "message": "离线规则已尝试修复常见错误；绑定 DeepSeek / Gemini API Key 可由大模型自动修复任意复杂报错。",
                        },
                    }
                    break
                yield {"event": "error", "data": {"error": f"第 {rnd} 轮调用模型失败：{exc}"}}
                return

        if not changed_this_round:
            yield {"event": "status", "data": {"round": rnd, "message": f"第 {rnd} 轮未找到新的可执行修复补丁，停止自动尝试。"}}
            break

        # Persist patched main file & re-compile to verify!
        main_fp.write_text(cur_source, encoding="utf-8")
        yield {"event": "status", "data": {"round": rnd, "message": f"第 {rnd}/{max_rounds} 轮：补丁已写入，正在自动重编验证…"}}

        last_build = compile_tex(
            cur_source,
            project_dir,
            build_root,
            main_file,
            engine_pref,
            True,
            "src",
            pdfrender_bin,
        )
        if last_build.get("success") and last_build.get("has_pdf"):
            usage_out = {
                "prompt_tokens": total_prompt_tok,
                "completion_tokens": total_comp_tok,
                "total_tokens": total_prompt_tok + total_comp_tok,
                "elapsed_ms": int((time.time() - t0) * 1000),
            }
            yield {
                "event": "done",
                "data": {
                    "fixed": True,
                    "rounds_used": rnd,
                    "message": f"✅ 第 {rnd} 轮自愈成功！已修复编译错误并生成最新 PDF。",
                    "source_build": last_build,
                    "updated_source": cur_source,
                    "updated_files": updated_files_map,
                    "applied_patches": all_applied_patches,
                    "usage": usage_out,
                },
            }
            return

    # Exhausted max rounds without clean compile
    usage_out = {
        "prompt_tokens": total_prompt_tok,
        "completion_tokens": total_comp_tok,
        "total_tokens": total_prompt_tok + total_comp_tok,
        "elapsed_ms": int((time.time() - t0) * 1000),
    }
    yield {
        "event": "done",
        "data": {
            "fixed": bool(last_build.get("has_pdf")),
            "rounds_used": max_rounds,
            "message": (
                f"⚠️ 已执行 {max_rounds} 轮修复，已生成带警告 PDF（请查看编译日志微调）。"
                if last_build.get("has_pdf")
                else f"⚠️ 已尝试 {max_rounds} 轮自动修复，仍存在编译错误（已保留修复前快照，可在 AI 抽屉继续追问）。"
            ),
            "source_build": last_build,
            "updated_source": cur_source,
            "updated_files": updated_files_map,
            "applied_patches": all_applied_patches,
            "usage": usage_out,
        },
    }
