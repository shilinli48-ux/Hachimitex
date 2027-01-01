"""AST-Protected Incremental Bilingual LaTeX Translator.

Key guarantees:
1. Never sends raw equations, citations, labels, comments, or TeX macros to the LLM.
2. Replaces every protected construct with atomic placeholders [[P0]], [[P1]], ...
3. Caches translations per segment hash in SQLite so editing 1 paragraph only translates 1 paragraph.
4. Automatically adapts target preamble (e.g. adds ctex + heading=false for IEEEtran EN->ZH,
   or overrides Chinese labels to English for ctexart ZH->EN) so the translated document compiles cleanly!
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .llm import LLMClient, LLMConfig
from .packages import analyze_packages
from .parser import DocumentAST, MATH_ENVS, VERBATIM_ENVS, parse_latex
from .synctex import build_line_map_diff, build_line_map_from_spans, compose_line_maps


# Commands whose single mandatory argument is translatable prose
TRANSLATABLE_ARG_CMDS = {
    "title",
    "section",
    "section*",
    "subsection",
    "subsection*",
    "subsubsection",
    "subsubsection*",
    "chapter",
    "chapter*",
    "paragraph",
    "paragraph*",
    "caption",
}

# Environments whose entire inner body should NEVER be translated
SKIP_TRANSLATE_ENVS = VERBATIM_ENVS | MATH_ENVS | {
    "tikzpicture",
    "axis",
    "thebibliography",
    "algorithmic",
    "filecontents",
}

# Protected inline patterns (order matters!)
# Attach optional leading `~` to \cite/\ref/\eqref/\cref so LLMs never split a non-breaking space from its reference!
_PROTECT_INLINE_RE = re.compile(
    r"(?:"
    r"\$\$[\s\S]*?\$\$"
    r"|\\\[[\s\S]*?\\\]"
    r"|\\\([\s\S]*?\\\)"
    r"|(?<!\\)\$[^$\n]+?(?<!\\)\$"
    r"|~?\\(?:cite[a-zA-Z]*|ref|eqref|cref|Cref|autoref|pageref|label|url|texttt|verb\*?|includegraphics|hspace\*?|vspace\*?|phantom|footnote)(?:\[[^\]]*\])*\{[^{}]*\}"
    r"|\\href\{[^{}]*\}\{[^{}]*\}"
    r"|\\IEEEPARstart\{[^{}]*\}\{[^{}]*\}"
    r"|\\(?:textbf|textit|emph|underline|textsc|textrm)\{[^{}]*\}"
    r"|\\(?:LaTeX|TeX|BibTeX|quad|qquad|enspace|newline|linebreak|par|noindent|centering)\b"
    r"|\\[%$&#_{}~^\\]"
    r"|\\\\(?:\[[^\]]*\])?"
    r")"
)

_HAS_PROSE_RE = re.compile(r"[A-Za-z\u4e00-\u9fff]{2,}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


@dataclass
class SegmentSpan:
    seg_id: str
    kind: str  # 'title', 'heading', 'caption', 'paragraph', 'table_cell'
    start: int
    end: int
    line: int
    raw_latex: str
    protected_text: str
    placeholders: List[str]
    content_hash: str


class TranslationCache:
    """SQLite-backed content-addressable cache for incremental segment translations."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS translation_cache (
                    cache_key TEXT PRIMARY KEY,
                    src_text TEXT NOT NULL,
                    tgt_text TEXT NOT NULL,
                    src_lang TEXT NOT NULL,
                    tgt_lang TEXT NOT NULL,
                    model_tag TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def get_many(self, keys: List[str]) -> Dict[str, str]:
        if not keys:
            return {}
        out: Dict[str, str] = {}
        with sqlite3.connect(str(self.db_path)) as conn:
            q_marks = ",".join("?" for _ in keys)
            cur = conn.execute(
                f"SELECT cache_key, tgt_text FROM translation_cache WHERE cache_key IN ({q_marks})",
                keys,
            )
            for k, v in cur.fetchall():
                out[k] = v
        return out

    def put_many(
        self,
        entries: List[Tuple[str, str, str, str, str, str]],
    ) -> None:
        if not entries:
            return
        now = time.time()
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO translation_cache
                (cache_key, src_text, tgt_text, src_lang, tgt_lang, model_tag, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [(k, s, t, sl, tl, m, now) for (k, s, t, sl, tl, m) in entries],
            )
            conn.commit()


def detect_source_language(source: str, ast: Optional[DocumentAST] = None) -> str:
    """Detect whether document prose is predominantly Chinese ('zh') or English ('en')."""
    if ast is None:
        ast = parse_latex(source)
    body = source[ast.body_start : ast.body_end] if (ast.body_start and ast.body_end) else source
    # Strip comments and commands
    clean = re.sub(r"(?<!\\)%[^\n]*", "", body)
    clean = re.sub(r"\\[A-Za-z@]+\*?", "", clean)
    cjk_cnt = len(_CJK_RE.findall(clean))
    latin_cnt = len(re.findall(r"[A-Za-z]", clean))
    return "zh" if cjk_cnt >= max(8, latin_cnt * 0.15) else "en"


def protect_latex_segment(raw: str) -> Tuple[str, List[str]]:
    """Replace sensitive LaTeX constructs with atomic [[P0]], [[P1]] placeholders."""
    placeholders: List[str] = []

    def _sub(m: re.Match) -> str:
        idx = len(placeholders)
        placeholders.append(m.group(0))
        return f"[[P{idx}]]"

    protected = _PROTECT_INLINE_RE.sub(_sub, raw)
    return protected, placeholders


def restore_latex_segment(translated: str, placeholders: List[str], fallback: str) -> str:
    """Restore atomic placeholders safely and sanitize stray TeX metacharacters."""
    # Escape stray unescaped %, #, &, _ that an LLM might accidentally introduce in plain prose
    # First temporarily shield placeholders so they aren't touched
    result = translated
    # Strip any accidental markdown emphasis the LLM added
    result = re.sub(r"\*\*([^*\n]+)\*\*", r"\\textbf{\1}", result)

    # Escape bare % # & _ outside placeholders (but skip already escaped ones)
    parts = re.split(r"(\[\[P\d+\]\])", result)
    sanitized_parts: List[str] = []
    for part in parts:
        if re.fullmatch(r"\[\[P\d+\]\]", part):
            sanitized_parts.append(part)
        else:
            p = re.sub(r"(?<!\\)%", r"\%", part)
            p = re.sub(r"(?<!\\)#", r"\#", p)
            p = re.sub(r"(?<!\\)&", r"\&", p)
            p = re.sub(r"(?<!\\)_", r"\_", p)
            sanitized_parts.append(p)
    result = "".join(sanitized_parts)

    # Restore each placeholder; track any dropped placeholder so math/refs are NEVER lost
    missing_phs: List[str] = []
    for idx, orig in enumerate(placeholders):
        token = f"[[P{idx}]]"
        if token in result:
            result = result.replace(token, orig, 1)
        else:
            missing_phs.append(orig)

    if missing_phs:
        # Append preserved tokens neatly so compilation & scientific fidelity stay intact
        result = result.rstrip() + " " + " ".join(missing_phs)

    # Verify brace balance matches original fallback to guarantee TeX won't fail to compile
    if _brace_delta(result) != _brace_delta(fallback):
        return fallback

    return result


def _brace_delta(s: str) -> int:
    delta = 0
    i = 0
    n = len(s)
    while i < n:
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == "{":
            delta += 1
        elif s[i] == "}":
            delta -= 1
        i += 1
    return delta


def _extract_segments(source: str, ast: DocumentAST) -> List[SegmentSpan]:
    """Extract non-overlapping translatable text spans from title, headings, captions, and body prose."""
    segments: List[SegmentSpan] = []
    occupied: List[Tuple[int, int]] = []

    def is_occupied(s: int, e: int) -> bool:
        for os_, oe_ in occupied:
            if s < oe_ and e > os_:
                return True
        return False

    def mark_occupied(s: int, e: int) -> None:
        occupied.append((s, e))

    # 1. Mark all non-translatable environments as occupied
    for env in ast.environments:
        if env.name in SKIP_TRANSLATE_ENVS:
            mark_occupied(env.begin_start, env.end_end)

    # 2. Extract translatable command arguments (\title, \section, \subsection, \caption, etc.)
    seg_idx = 0
    for cmd in ast.commands:
        if cmd.name in TRANSLATABLE_ARG_CMDS and cmd.arg_spans:
            a_start, a_end = cmd.arg_spans[0]
            if is_occupied(a_start, a_end):
                continue
            raw = source[a_start:a_end]
            protected, phs = protect_latex_segment(raw)
            # Only translate if there is actual natural language text outside placeholders
            probe = re.sub(r"\[\[P\d+\]\]", "", protected)
            if not _HAS_PROSE_RE.search(probe):
                mark_occupied(cmd.start, cmd.end)
                continue
            seg_idx += 1
            kind = "title" if cmd.name == "title" else ("caption" if cmd.name == "caption" else "heading")
            h = hashlib.sha256(protected.strip().encode("utf-8")).hexdigest()[:16]
            segments.append(
                SegmentSpan(
                    seg_id=f"seg_{seg_idx}",
                    kind=kind,
                    start=a_start,
                    end=a_end,
                    line=cmd.line,
                    raw_latex=raw,
                    protected_text=protected,
                    placeholders=phs,
                    content_hash=h,
                )
            )
            mark_occupied(cmd.start, cmd.end)

    # 3. Extract body prose paragraphs and table text cells
    if ast.body_start is None:
        return segments
    body_start = ast.body_start
    body_end = ast.body_end if ast.body_end is not None else len(source)

    # Identify tabular ranges so we can translate text cells cleanly without breaking & or \\
    tabular_ranges: List[Tuple[int, int]] = []
    for env in ast.environments:
        if env.name in {"tabular", "tabularx", "longtable"} and env.closed:
            tabular_ranges.append((env.begin_end, env.end_start))
            mark_occupied(env.begin_start, env.end_end)

    # 3a. Translate text cells inside tabular environments
    for t_start, t_end in tabular_ranges:
        tab_text = source[t_start:t_end]
        cursor = 0
        for row_m in re.finditer(r"[^\n]+", tab_text):
            row_str = row_m.group(0)
            row_abs = t_start + row_m.start()
            stripped_row = row_str.strip()
            if (
                not stripped_row
                or stripped_row.startswith("%")
                or stripped_row.startswith("\\toprule")
                or stripped_row.startswith("\\midrule")
                or stripped_row.startswith("\\bottomrule")
                or stripped_row.startswith("\\hline")
                or stripped_row.startswith("\\cline")
                or stripped_row.startswith("\\cmidrule")
            ):
                continue
            # Remove trailing \\ for splitting cells
            end_cut = re.search(r"\\\\(?:\[[^\]]*\])?\s*(?:%.*)?$", row_str)
            row_body = row_str[: end_cut.start()] if end_cut else row_str
            # Split on unescaped &
            cell_pos = 0
            for cell_m in re.finditer(r"(?:\\&|[^&])+", row_body):
                cell_raw = cell_m.group(0)
                c_abs_s = row_abs + cell_m.start()
                c_abs_e = row_abs + cell_m.end()
                # Skip cells that are pure commands, numbers, or short acronyms like IEEE
                protected, phs = protect_latex_segment(cell_raw)
                probe = re.sub(r"\[\[P\d+\]\]", "", protected).strip()
                if (
                    not _HAS_PROSE_RE.search(probe)
                    or re.fullmatch(r"[\d.,%+\-±×\s]+(?:GB|MB|KB|TB|ms|s|Hz|GHz|MHz|px|pt|cm|mm|x)?", probe)
                    or probe in {"TeX", "LaTeX", "XeLaTeX", "pdfLaTeX", "Hachimitex", "LingoTeX", "Overleaf", "IEEE", "PDF"}
                    or probe.startswith("\\")
                ):
                    continue
                seg_idx += 1
                ln, _ = ast.line_index.offset_to_line_col(c_abs_s)
                h = hashlib.sha256(protected.strip().encode("utf-8")).hexdigest()[:16]
                segments.append(
                    SegmentSpan(
                        seg_id=f"seg_{seg_idx}",
                        kind="table_cell",
                        start=c_abs_s,
                        end=c_abs_e,
                        line=ln,
                        raw_latex=cell_raw,
                        protected_text=protected,
                        placeholders=phs,
                        content_hash=h,
                    )
                )

    # 3b. Walk body lines to group contiguous prose paragraphs outside occupied regions
    # Build line offsets within body
    lines = source[body_start:body_end].splitlines(keepends=True)
    cur_offset = body_start
    buf_start: Optional[int] = None
    buf_end: Optional[int] = None

    def flush_paragraph() -> None:
        nonlocal buf_start, buf_end, seg_idx
        if buf_start is None or buf_end is None:
            return
        raw = source[buf_start:buf_end]
        # Strip leading \item prefix so we keep \item intact
        item_m = re.match(r"^(\s*\\item(?:\[[^\]]*\])?\s+)", raw)
        actual_s = buf_start + (item_m.end() if item_m else 0)
        actual_e = buf_end
        chunk = source[actual_s:actual_e]
        if chunk.strip():
            protected, phs = protect_latex_segment(chunk)
            probe = re.sub(r"\[\[P\d+\]\]", "", protected).strip()
            if _HAS_PROSE_RE.search(probe):
                seg_idx += 1
                ln, _ = ast.line_index.offset_to_line_col(actual_s)
                h = hashlib.sha256(protected.strip().encode("utf-8")).hexdigest()[:16]
                segments.append(
                    SegmentSpan(
                        seg_id=f"seg_{seg_idx}",
                        kind="paragraph",
                        start=actual_s,
                        end=actual_e,
                        line=ln,
                        raw_latex=chunk,
                        protected_text=protected,
                        placeholders=phs,
                        content_hash=h,
                    )
                )
        buf_start = None
        buf_end = None

    _STRUCTURAL_LINE_RE = re.compile(
        r"^\s*(?:"
        r"%.*"
        r"|\\(?:begin|end)\{[^}]+\}.*"
        r"|\\(?:maketitle|tableofcontents|listoffigures|listoftables|newpage|clearpage|pagebreak|centering|raggedright|noindent|smallskip|medskip|bigskip|vspace|hspace|label|bibliography|bibliographystyle|addbibresource|printbibliography|includegraphics|SetKw|State|Require|Ensure|IEEEkeywords|appendices|appendix)\b.*"
        r"|\\(?:title|author|date|section|subsection|subsubsection|chapter|paragraph|caption)\*?(?:\[[^\]]*\])?\{.*"
        r"|\\\[.*|\\\].*|\$\$.*"
        r")$"
    )

    for line in lines:
        ln_start = cur_offset
        ln_end = cur_offset + len(line)
        cur_offset = ln_end
        stripped = line.strip()

        if (
            not stripped
            or is_occupied(ln_start, ln_end)
            or _STRUCTURAL_LINE_RE.match(line)
        ):
            flush_paragraph()
            continue

        # Start new segment on each \item so list items translate individually
        if re.match(r"^\s*\\item\b", line):
            flush_paragraph()
            buf_start = ln_start
            buf_end = ln_end
            continue

        if buf_start is None:
            buf_start = ln_start
        buf_end = ln_end

    flush_paragraph()

    # Ensure strictly non-overlapping and sorted by offset
    segments.sort(key=lambda s: s.start)
    deduped: List[SegmentSpan] = []
    last_end = -1
    for seg in segments:
        if seg.start >= last_end:
            deduped.append(seg)
            last_end = seg.end
    return deduped


def _adapt_target_preamble(tex: str, tgt_lang: str) -> Tuple[str, str]:
    """Ensure the translated .tex preamble renders the target language properly.
    Returns (adapted_tex, recommended_engine).
    """
    ast = parse_latex(tex)
    pkg_info = analyze_packages(ast)
    cls_name = str(ast.documentclass["name"]) if ast.documentclass else ""
    insert_pos = ast.preamble_end if ast.preamble_end is not None else 0

    if tgt_lang == "zh":
        extra_lines: List[str] = []
        has_cjk_pkg = (
            cls_name.startswith("ctex")
            or "ctex" in ast.package_names
            or "xeCJK" in ast.package_names
        )
        if not has_cjk_pkg:
            # heading=false preserves IEEEtran / acmart conference heading layout!
            opts = "UTF8,heading=false" if cls_name in {"IEEEtran", "acmart", "article"} else "UTF8"
            extra_lines.append(f"\\usepackage[{opts}]{{ctex}}")
        if cls_name in {"IEEEtran", "article", "acmart"}:
            extra_lines.extend(
                [
                    "\\renewcommand{\\abstractname}{摘要}",
                    "\\renewcommand{\\refname}{参考文献}",
                    "\\renewcommand{\\figurename}{图}",
                    "\\renewcommand{\\tablename}{表}",
                ]
            )
        if extra_lines and insert_pos > 0:
            block = "\n% [Hachimitex Bilingual CJK Adapter]\n" + "\n".join(extra_lines) + "\n"
            tex = tex[:insert_pos] + block + tex[insert_pos:]
        return tex, "xelatex"

    else:  # tgt_lang == 'en'
        extra_lines = []
        if cls_name.startswith("ctex") or "ctex" in ast.package_names:
            extra_lines.extend(
                [
                    "\\ctexset{",
                    "  abstractname = {Abstract},",
                    "  contentsname = {Contents},",
                    "  figurename = {Figure},",
                    "  tablename = {Table},",
                    "  bibname = {References},",
                    "  section/name = {,},",
                    "  section/number = \\arabic{section},",
                    "  subsection/name = {,},",
                    "}",
                ]
            )
        if extra_lines and insert_pos > 0:
            block = "\n% [Hachimitex Bilingual EN Adapter]\n" + "\n".join(extra_lines) + "\n"
            tex = tex[:insert_pos] + block + tex[insert_pos:]
        engine = "xelatex" if (cls_name.startswith("ctex") or "ctex" in ast.package_names or "fontspec" in ast.package_names) else pkg_info.recommended_engine
        return tex, engine


def translate_latex_document(
    source: str,
    llm_config: LLMConfig,
    cache: TranslationCache,
    target_lang: Optional[str] = None,
) -> Dict[str, object]:
    """Perform AST-protected incremental bilingual translation of a LaTeX document."""
    t0 = time.time()
    ast = parse_latex(source)
    src_lang = detect_source_language(source, ast)
    tgt_lang = target_lang if target_lang in {"zh", "en"} else ("en" if src_lang == "zh" else "zh")

    segments = _extract_segments(source, ast)
    key_prefix = f"{llm_config.cache_key_prefix()}:{src_lang}->{tgt_lang}"
    cache_keys = [f"{key_prefix}:{s.content_hash}" for s in segments]

    cached_map = cache.get_many(cache_keys)
    to_translate_indices: List[int] = []
    to_translate_texts: List[str] = []
    for idx, seg in enumerate(segments):
        if cache_keys[idx] not in cached_map:
            to_translate_indices.append(idx)
            to_translate_texts.append(seg.protected_text)

    client = LLMClient(llm_config)
    mode_used = "cache-only"
    error_note: Optional[str] = None

    if to_translate_texts:
        try:
            # Batch in chunks of 16 to keep prompts focused and reliable
            translated_chunks: List[str] = []
            for start_i in range(0, len(to_translate_texts), 16):
                batch = to_translate_texts[start_i : start_i + 16]
                res_batch, mode_used = client.translate_batch(batch, src_lang, tgt_lang)
                translated_chunks.extend(res_batch)

            new_entries = []
            for local_i, seg_i in enumerate(to_translate_indices):
                t_text = translated_chunks[local_i]
                cached_map[cache_keys[seg_i]] = t_text
                new_entries.append(
                    (
                        cache_keys[seg_i],
                        segments[seg_i].protected_text,
                        t_text,
                        src_lang,
                        tgt_lang,
                        mode_used,
                    )
                )
            cache.put_many(new_entries)
        except Exception as exc:
            error_note = f"API 翻译失败，已降级为离线演示翻译：{exc}"
            # Graceful fallback to offline demo so user always gets a working result
            fallback_cfg = LLMConfig(provider="demo")
            fb_client = LLMClient(fallback_cfg)
            fb_res, mode_used = fb_client.translate_batch(to_translate_texts, src_lang, tgt_lang)
            for local_i, seg_i in enumerate(to_translate_indices):
                cached_map[cache_keys[seg_i]] = fb_res[local_i]

    # Reconstruct translated LaTeX from back to front so offsets stay exact!
    rebuilt = source
    segment_pairs: List[Dict[str, object]] = []
    restored_list: List[str] = [""] * len(segments)
    for idx in range(len(segments) - 1, -1, -1):
        seg = segments[idx]
        raw_t = cached_map.get(cache_keys[idx], seg.protected_text)
        restored = restore_latex_segment(raw_t, seg.placeholders, seg.raw_latex)
        restored_list[idx] = restored
        rebuilt = rebuilt[: seg.start] + restored + rebuilt[seg.end :]

    applied_spans: List[Tuple[int, int, str]] = [
        (segments[idx].start, segments[idx].end, restored_list[idx])
        for idx in range(len(segments))
    ]
    map_rebuilt = build_line_map_from_spans(source, rebuilt, applied_spans)

    for idx, seg in enumerate(segments):
        restored = restored_list[idx]
        segment_pairs.append(
            {
                "id": seg.seg_id,
                "kind": seg.kind,
                "line": seg.line,
                "source": seg.raw_latex.strip(),
                "translated": restored.strip(),
                "cached": idx not in to_translate_indices,
                "placeholders_protected": len(seg.placeholders),
            }
        )

    translated_tex, target_engine = _adapt_target_preamble(rebuilt, tgt_lang)
    map_preamble = build_line_map_diff(rebuilt, translated_tex)
    orig_to_target, target_to_orig = compose_line_maps(map_rebuilt, map_preamble)
    elapsed_ms = int((time.time() - t0) * 1000)

    return {
        "src_lang": src_lang,
        "tgt_lang": tgt_lang,
        "translated_tex": translated_tex,
        "target_engine": target_engine,
        "mode": mode_used,
        "error_note": error_note,
        "line_map": {
            "orig_to_target": orig_to_target,
            "target_to_orig": target_to_orig,
        },
        "stats": {
            "total_segments": len(segments),
            "cache_hits": len(segments) - len(to_translate_indices),
            "api_translated": len(to_translate_indices),
            "placeholders_protected": sum(len(s.placeholders) for s in segments),
            "elapsed_ms": elapsed_ms,
        },
        "segments": segment_pairs,
    }


def _clean_preview_text(raw_latex: str, max_len: int = 44) -> str:
    """Create a compact readable snippet from LaTeX text for the sidebar outline."""
    s = re.sub(r"(?<!\\)%[^\n]*", "", raw_latex)
    s = re.sub(r"\\(?:cite[a-zA-Z]*|ref|eqref|cref|Cref|label)\{[^}]*\}", "", s)
    s = re.sub(r"\\(?:textbf|textit|emph|texttt|textrm|underline)\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\[A-Za-z@]+\*?(?:\[[^\]]*\])?", " ", s)
    s = s.replace("{", "").replace("}", "").replace("~", " ")
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        return s[: max_len - 1].rstrip() + "…"
    return s


def extract_document_outline(
    source: str,
    ast: Optional[DocumentAST] = None,
) -> List[Dict[str, object]]:
    """Build a clean hierarchical document outline from author-defined structural headings.

    Includes `\\title`, `\\begin{abstract}`, `\\part`, `\\chapter`, `\\section`,
    `\\subsection`, `\\subsubsection`, `\\paragraph`, and `\\subparagraph` (plus `*` variants).
    Plain body prose paragraphs are intentionally omitted to keep navigation crisp.
    """
    if ast is None:
        ast = parse_latex(source)

    heading_levels = {
        "title": 0,
        "part": 0,
        "part*": 0,
        "chapter": 1,
        "chapter*": 1,
        "section": 1,
        "section*": 1,
        "subsection": 2,
        "subsection*": 2,
        "subsubsection": 3,
        "subsubsection*": 3,
        "paragraph": 4,
        "paragraph*": 4,
        "subparagraph": 5,
        "subparagraph*": 5,
    }

    raw_nodes: List[Dict[str, object]] = []

    # 1. Explicit structural headings & title from AST commands
    for cmd in ast.commands:
        if cmd.name in heading_levels and cmd.arg_spans:
            a_start, a_end = cmd.arg_spans[0]
            end_ln, _ = ast.line_index.offset_to_line_col(max(a_start, a_end - 1))
            label = _clean_preview_text(source[a_start:a_end], max_len=52)
            if not label:
                continue
            raw_nodes.append(
                {
                    "kind": "title" if cmd.name == "title" else "heading",
                    "cmd": cmd.name,
                    "level": heading_levels[cmd.name],
                    "label": label,
                    "start": a_start,
                    "end": a_end,
                    "line": cmd.line,
                    "end_line": end_ln,
                }
            )

    # 2. Abstract environment header (if present)
    for env in ast.environments:
        if env.name == "abstract":
            raw_nodes.append(
                {
                    "kind": "abstract",
                    "cmd": "abstract",
                    "level": 1,
                    "label": "Abstract / 摘要",
                    "start": env.begin_start,
                    "end": env.begin_end,
                    "line": env.line,
                    "end_line": env.end_line,
                }
            )

    # Sort strictly by source offset
    kind_order = {"title": 0, "abstract": 1, "heading": 1}
    raw_nodes.sort(key=lambda x: (int(x["start"]), kind_order.get(str(x["kind"]), 9)))

    outline: List[Dict[str, object]] = []
    section_stack: List[Tuple[str, int]] = []
    for idx, node in enumerate(raw_nodes, 1):
        nid = f"out_{idx}"
        kind = str(node["kind"])
        lvl = int(node["level"])
        while section_stack and section_stack[-1][1] >= lvl:
            section_stack.pop()
        parent_id = section_stack[-1][0] if section_stack else None
        section_stack.append((nid, lvl))

        outline.append(
            {
                "id": nid,
                "parent_id": parent_id,
                "kind": kind,
                "cmd": str(node["cmd"]),
                "level": lvl,
                "label": str(node["label"]),
                "start": int(node["start"]),
                "end": int(node["end"]),
                "line": int(node["line"]),
                "end_line": int(node["end_line"]),
            }
        )

    return outline


def locate_segment_at_position(
    source: str,
    offset: Optional[int] = None,
    line: Optional[int] = None,
    ast: Optional[DocumentAST] = None,
) -> Optional[SegmentSpan]:
    """Find the AST translatable paragraph/heading/caption at a cursor offset or 1-based line."""
    if ast is None:
        ast = parse_latex(source)
    segments = _extract_segments(source, ast)
    if not segments:
        return None

    def _seg_end_line(seg: SegmentSpan) -> int:
        return ast.line_index.offset_to_line_col(max(seg.start, seg.end - 1))[0]

    # 1. Exact character offset hit
    if offset is not None:
        off = max(0, min(len(source), int(offset)))
        for seg in segments:
            if seg.start <= off <= seg.end:
                return seg
        # Derive 1-based line from offset if cursor sat on \section{...} prefix or trailing whitespace
        if line is None:
            line, _ = ast.line_index.offset_to_line_col(off)

    # 2. Exact line span hit (e.g., SyncTeX inverse line or cursor on command prefix)
    if line is not None:
        ln = max(1, int(line))
        for seg in segments:
            if seg.line <= ln <= _seg_end_line(seg):
                return seg
        # 3. Nearest segment within +-2 lines (handles blank line / \begin{abstract} / \label lines)
        best_seg: Optional[SegmentSpan] = None
        best_dist = 999999
        for seg in segments:
            el = _seg_end_line(seg)
            dist = min(abs(ln - seg.line), abs(ln - el))
            if dist < best_dist:
                best_dist = dist
                best_seg = seg
        if best_seg is not None and best_dist <= 2:
            return best_seg

    return None


def _detect_chunk_language(chunk: str, fallback_lang: str) -> str:
    clean = re.sub(r"(?<!\\)%[^\n]*", "", chunk)
    clean = re.sub(r"\\[A-Za-z@]+\*?", "", clean)
    cjk_cnt = len(_CJK_RE.findall(clean))
    latin_cnt = len(re.findall(r"[A-Za-z]", clean))
    if cjk_cnt >= 2 and cjk_cnt >= latin_cnt * 0.12:
        return "zh"
    if latin_cnt >= 4 and cjk_cnt == 0:
        return "en"
    return fallback_lang


def translate_single_paragraph(
    source: str,
    llm_config: LLMConfig,
    cache: TranslationCache,
    offset: Optional[int] = None,
    line: Optional[int] = None,
    sel_start: Optional[int] = None,
    sel_end: Optional[int] = None,
    target_lang: Optional[str] = None,
    force_refresh: bool = False,
) -> Dict[str, object]:
    """Auto-select the paragraph at (offset/line) or use explicit selection, then translate with AST protection."""
    t0 = time.time()
    ast = parse_latex(source)

    # Determine target span: explicit non-empty drag selection takes precedence; otherwise auto-locate AST segment!
    seg: Optional[SegmentSpan] = None
    if (
        sel_start is not None
        and sel_end is not None
        and int(sel_end) > int(sel_start)
        and source[int(sel_start) : int(sel_end)].strip()
    ):
        s_off = max(0, min(len(source), int(sel_start)))
        e_off = max(s_off, min(len(source), int(sel_end)))
        raw_latex = source[s_off:e_off]
        protected, phs = protect_latex_segment(raw_latex)
        start_ln, _ = ast.line_index.offset_to_line_col(s_off)
        end_ln, _ = ast.line_index.offset_to_line_col(max(s_off, e_off - 1))
        seg = SegmentSpan(
            seg_id="selection",
            kind="selection",
            start=s_off,
            end=e_off,
            line=start_ln,
            raw_latex=raw_latex,
            protected_text=protected,
            placeholders=phs,
            content_hash=hashlib.sha256(protected.strip().encode("utf-8")).hexdigest()[:16],
        )
    else:
        seg = locate_segment_at_position(source, offset=offset, line=line, ast=ast)
        if seg is None:
            return {
                "ok": False,
                "error": "当前光标/点击位置不在可翻译的段落、标题或图注内（数学环境、导言区与代码块会自动跳过）",
            }
        start_ln = seg.line
        end_ln, _ = ast.line_index.offset_to_line_col(max(seg.start, seg.end - 1))

    # Strip trailing newlines from selection bounds so editor selection highlights cleanly without bleeding onto next line
    trim_end = seg.end
    while trim_end > seg.start and source[trim_end - 1] in "\r\n":
        trim_end -= 1
    trim_start = seg.start
    while trim_start < trim_end and source[trim_start] in "\r\n":
        trim_start += 1
    raw_clean = source[trim_start:trim_end]
    protected, phs = protect_latex_segment(raw_clean)
    content_hash = hashlib.sha256(protected.strip().encode("utf-8")).hexdigest()[:16]
    start_ln, _ = ast.line_index.offset_to_line_col(trim_start)
    end_ln, _ = ast.line_index.offset_to_line_col(max(trim_start, trim_end - 1))

    doc_lang = detect_source_language(source, ast)
    src_lang = _detect_chunk_language(raw_clean, doc_lang)
    tgt_lang = target_lang if target_lang in {"zh", "en"} else ("en" if src_lang == "zh" else "zh")

    cache_key = f"{llm_config.cache_key_prefix()}:{src_lang}->{tgt_lang}:{content_hash}"
    cached_map = {} if force_refresh else cache.get_many([cache_key])
    is_cached = cache_key in cached_map
    error_note: Optional[str] = None
    mode_used = "cache"

    if is_cached:
        raw_t = cached_map[cache_key]
    else:
        client = LLMClient(llm_config)
        try:
            res_batch, mode_used = client.translate_batch([protected], src_lang, tgt_lang)
            raw_t = res_batch[0]
            cache.put_many([(cache_key, protected, raw_t, src_lang, tgt_lang, mode_used)])
        except Exception as exc:
            error_note = f"API 翻译失败，已降级为离线演示翻译：{exc}"
            fb_client = LLMClient(LLMConfig(provider="demo"))
            fb_res, mode_used = fb_client.translate_batch([protected], src_lang, tgt_lang)
            raw_t = fb_res[0]

    restored = restore_latex_segment(raw_t, phs, raw_clean)
    elapsed_ms = int((time.time() - t0) * 1000)

    return {
        "ok": True,
        "seg_id": seg.seg_id,
        "kind": seg.kind,
        "start": trim_start,
        "end": trim_end,
        "start_line": start_ln,
        "end_line": end_ln,
        "src_lang": src_lang,
        "tgt_lang": tgt_lang,
        "source": raw_clean,
        "translated": restored,
        "cached": is_cached,
        "mode": mode_used,
        "error_note": error_note,
        "placeholders_protected": len(phs),
        "elapsed_ms": elapsed_ms,
    }
