"""Bidirectional SyncTeX Forward (TeX -> PDF) and Inverse (PDF -> TeX) Engine.

Handles:
1. Exact bidirectional line mapping across auto-injected packages and AST bilingual
   translations so forward/inverse jumps stay line-accurate on BOTH original and
   translated PDFs.
2. Multi-file projects with symlinked sub-files (\\input / \\include).
3. Multi-box wrapping highlights (e.g., two-column IEEEtran wrapped paragraphs)
   converted to zoom-independent percentage coordinates.
"""

from __future__ import annotations

import difflib
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .parser import LineIndex

SYNCMAP_FILENAME = ".hachimitex_syncmap.json"


def _no_window_kwargs() -> Dict[str, object]:
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _tex_env() -> Dict[str, str]:
    env = os.environ.copy()
    parts: List[str] = []
    if sys.platform == "win32":
        for root_drive in ("C:", "D:"):
            tl = Path(f"{root_drive}\\texlive")
            if tl.is_dir():
                try:
                    for yr in sorted(tl.iterdir(), reverse=True):
                        for sub in ("bin\\windows", "bin\\win32"):
                            p = yr / sub
                            if p.is_dir():
                                parts.append(str(p))
                except OSError:
                    pass
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        for cand in (
            os.path.join(local_app, "Programs", "MiKTeX", "miktex", "bin", "x64") if local_app else "",
            os.path.join(prog_files, "MiKTeX", "miktex", "bin", "x64"),
            os.path.join(prog_files, "MiKTeX 2.9", "miktex", "bin", "x64"),
            os.path.join(str(Path.home()), "scoop", "shims"),
        ):
            if cand and os.path.isdir(cand):
                parts.append(cand)
    else:
        for cand in (
            "/Library/TeX/texbin",
            "/usr/local/texlive/2026/bin/universal-darwin",
            "/usr/local/texlive/2025/bin/universal-darwin",
            "/usr/local/texlive/2024/bin/universal-darwin",
            "/usr/local/texlive/2023/bin/universal-darwin",
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/usr/bin",
        ):
            if os.path.isdir(cand):
                parts.append(cand)
    if env.get("PATH"):
        parts.append(env["PATH"])
    env["PATH"] = os.pathsep.join(parts)
    return env


def find_synctex_bin() -> Optional[str]:
    return shutil.which("synctex", path=_tex_env()["PATH"])


def identity_line_map(text: str) -> Tuple[List[int], List[int]]:
    n = max(1, len(text.splitlines()))
    m = list(range(n + 1))
    return m, list(m)


def build_line_map_from_spans(
    src_text: str,
    dst_text: str,
    spans: List[Tuple[int, int, str]],
) -> Tuple[List[int], List[int]]:
    """Build exact 1-indexed bidirectional line maps from sorted non-overlapping edits.

    `spans` is a list of (src_start, src_end, replacement_str) applied to `src_text`
    to produce `dst_text`.
    """
    src_idx = LineIndex(src_text)
    dst_idx = LineIndex(dst_text)
    src_lines = src_text.splitlines()
    dst_lines = dst_text.splitlines()
    n_src = max(1, len(src_lines))
    n_dst = max(1, len(dst_lines))

    # Precompute transformed intervals: (src_s, src_e, dst_s, dst_e, delta_before)
    ordered = sorted(spans, key=lambda x: x[0])
    intervals: List[Tuple[int, int, int, int, int]] = []
    delta = 0
    for s, e, rep in ordered:
        ds = s + delta
        de = ds + len(rep)
        intervals.append((s, e, ds, de, delta))
        delta += len(rep) - (e - s)

    def map_offset_src_to_dst(off: int) -> int:
        cum = 0
        for s, e, ds, de, d_before in intervals:
            if off < s:
                return max(0, min(len(dst_text), off + d_before))
            if s <= off < e:
                frac = (off - s) / max(1, e - s)
                return max(0, min(len(dst_text), ds + int(frac * (de - ds))))
            cum = de - e
        return max(0, min(len(dst_text), off + cum))

    def map_offset_dst_to_src(off: int) -> int:
        cum = 0
        for s, e, ds, de, d_before in intervals:
            if off < ds:
                return max(0, min(len(src_text), off - d_before))
            if ds <= off < de:
                frac = (off - ds) / max(1, de - ds)
                return max(0, min(len(src_text), s + int(frac * (e - s))))
            cum = de - e
        return max(0, min(len(src_text), off - cum))

    src_to_dst = [0] * (n_src + 1)
    for ln in range(1, n_src + 1):
        raw_start = src_idx.line_starts[ln - 1] if ln - 1 < len(src_idx.line_starts) else len(src_text)
        line_str = src_lines[ln - 1] if ln - 1 < len(src_lines) else ""
        # Use first non-whitespace char on the line so leading indentation doesn't skew span matching
        lead_ws = len(line_str) - len(line_str.lstrip(" \t"))
        probe = min(len(src_text), raw_start + lead_ws)
        d_off = map_offset_src_to_dst(probe)
        d_ln, _ = dst_idx.offset_to_line_col(d_off)
        src_to_dst[ln] = max(1, min(n_dst, d_ln))

    dst_to_src = [0] * (n_dst + 1)
    for ln in range(1, n_dst + 1):
        raw_start = dst_idx.line_starts[ln - 1] if ln - 1 < len(dst_idx.line_starts) else len(dst_text)
        line_str = dst_lines[ln - 1] if ln - 1 < len(dst_lines) else ""
        lead_ws = len(line_str) - len(line_str.lstrip(" \t"))
        probe = min(len(dst_text), raw_start + lead_ws)
        s_off = map_offset_dst_to_src(probe)
        s_ln, _ = src_idx.offset_to_line_col(s_off)
        dst_to_src[ln] = max(1, min(n_src, s_ln))

    return src_to_dst, dst_to_src


def build_line_map_diff(src_text: str, dst_text: str) -> Tuple[List[int], List[int]]:
    """Build exact 1-indexed bidirectional line maps using line-level diff opcodes.

    Ideal for preamble insertions such as auto-package injection or CJK adapters.
    """
    if src_text == dst_text:
        return identity_line_map(src_text)

    src_lines = src_text.splitlines()
    dst_lines = dst_text.splitlines()
    n_src = max(1, len(src_lines))
    n_dst = max(1, len(dst_lines))

    src_to_dst = [1] * (n_src + 1)
    dst_to_src = [1] * (n_dst + 1)
    src_to_dst[0] = 0
    dst_to_src[0] = 0

    sm = difflib.SequenceMatcher(None, src_lines, dst_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                src_to_dst[i1 + k + 1] = j1 + k + 1
                dst_to_src[j1 + k + 1] = i1 + k + 1
        elif tag == "insert":
            anchor_src = min(n_src, max(1, i1 + 1))
            for j in range(j1, j2):
                dst_to_src[j + 1] = anchor_src
        elif tag == "delete":
            anchor_dst = min(n_dst, max(1, j1 + 1))
            for i in range(i1, i2):
                src_to_dst[i + 1] = anchor_dst
        elif tag == "replace":
            len_i = max(1, i2 - i1)
            len_j = max(1, j2 - j1)
            for i in range(i1, i2):
                frac = (i - i1) / len_i
                src_to_dst[i + 1] = min(n_dst, max(1, j1 + int(frac * len_j) + 1))
            for j in range(j1, j2):
                frac = (j - j1) / len_j
                dst_to_src[j + 1] = min(n_src, max(1, i1 + int(frac * len_i) + 1))

    return src_to_dst, dst_to_src


def compose_line_maps(
    map_ab: Tuple[List[int], List[int]],
    map_bc: Tuple[List[int], List[int]],
) -> Tuple[List[int], List[int]]:
    """Compose (a->b, b->a) and (b->c, c->b) into (a->c, c->a)."""
    a2b, b2a = map_ab
    b2c, c2b = map_bc

    def lookup(arr: List[int], idx: int) -> int:
        if len(arr) <= 1:
            return max(1, idx)
        clamped = max(1, min(idx, len(arr) - 1))
        return arr[clamped]

    a2c = [0] + [lookup(b2c, a2b[i]) for i in range(1, len(a2b))]
    c2a = [0] + [lookup(b2a, c2b[j]) for j in range(1, len(c2b))]
    return a2c, c2a


def _map_line(arr: Optional[List[int]], line: int) -> int:
    if not arr or len(arr) <= 1:
        return max(1, line)
    if line <= 0:
        return 1
    if line >= len(arr):
        # Extrapolate using last line delta
        return max(1, arr[-1] + (line - (len(arr) - 1)))
    return max(1, int(arr[line]))


def save_syncmap(build_dir: Path, meta: Dict[str, object]) -> None:
    try:
        (build_dir / SYNCMAP_FILENAME).write_text(
            json.dumps(meta, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def load_syncmap(build_dir: Path) -> Optional[Dict[str, object]]:
    fp = build_dir / SYNCMAP_FILENAME
    if not fp.exists():
        return None
    try:
        return json.loads(fp.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return None


def _find_pdf_in_build(build_dir: Path, main_file: Optional[str] = None) -> Optional[Path]:
    if main_file:
        candidate = build_dir / f"{Path(main_file).stem}.pdf"
        if candidate.exists():
            return candidate
    pdfs = sorted(build_dir.glob("*.pdf"))
    return pdfs[0] if pdfs else None


def _has_synctex_file(build_dir: Path, pdf_path: Path) -> bool:
    stem = pdf_path.stem
    return (build_dir / f"{stem}.synctex.gz").exists() or (build_dir / f"{stem}.synctex").exists()


def _parse_synctex_view_output(stdout: str) -> List[Dict[str, float]]:
    """Parse all box records emitted by `synctex view`."""
    records: List[Dict[str, float]] = []
    in_block = False
    cur: Dict[str, float] = {}

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if line == "SyncTeX result begin":
            in_block = True
            cur = {}
            continue
        if line == "SyncTeX result end":
            if cur and "page" in cur:
                records.append(cur)
            in_block = False
            cur = {}
            continue
        if not in_block:
            continue
        if line.startswith("Output:"):
            if cur and "page" in cur:
                records.append(cur)
            cur = {}
            continue
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        key = key.strip()
        val = val.strip()
        if key == "Page":
            try:
                cur["page"] = int(val)
            except ValueError:
                pass
        elif key in {"x", "y", "h", "v", "W", "H"}:
            try:
                cur[key] = float(val)
            except ValueError:
                pass

    if cur and "page" in cur:
        records.append(cur)
    return records


def _parse_synctex_edit_output(stdout: str) -> Optional[Dict[str, object]]:
    """Parse the first match emitted by `synctex edit`."""
    in_block = False
    inp: Optional[str] = None
    line_num: Optional[int] = None
    col_num: int = -1

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if line == "SyncTeX result begin":
            in_block = True
            continue
        if line == "SyncTeX result end":
            break
        if not in_block or ":" not in line:
            continue
        key, val = line.split(":", 1)
        key = key.strip()
        val = val.strip()
        if key == "Input" and inp is None:
            inp = val
        elif key == "Line" and line_num is None:
            try:
                line_num = int(val)
            except ValueError:
                pass
        elif key == "Column":
            try:
                col_num = int(val)
            except ValueError:
                pass

    if inp is None or line_num is None:
        return None
    return {"input": inp, "line": line_num, "column": col_num}


def _resolve_input_to_project_rel(
    raw_input: str,
    build_dir: Path,
    project_dir: Optional[Path],
) -> Tuple[Optional[str], bool]:
    """Map SyncTeX's reported Input path back to a project-relative path (macOS, Windows, Linux).

    Returns (rel_path or None, is_external).
    """
    norm_str = os.path.normpath(raw_input)
    norm_cmp = os.path.normcase(norm_str)

    # 1. Lexical check inside build_dir (preserves symlink names like sections/intro.tex)
    bdir_real = str(build_dir.resolve())
    bdir_norm = os.path.normpath(str(build_dir))
    for prefix in (bdir_real, bdir_norm):
        pref_cmp = os.path.normcase(prefix)
        if norm_cmp == pref_cmp or norm_cmp.startswith(pref_cmp + os.sep):
            rel = os.path.relpath(norm_str, prefix)
            if not rel.startswith(".."):
                return rel.replace("\\", "/"), False

    # 2. Resolved path check inside project_dir (handles symlinks & Windows drive casing)
    if project_dir is not None:
        try:
            resolved_inp = Path(norm_str).resolve()
            pdir_real = project_dir.resolve()
            if os.path.normcase(str(resolved_inp)).startswith(os.path.normcase(str(pdir_real)) + os.sep):
                rel = os.path.relpath(str(resolved_inp), str(pdir_real))
                if not rel.startswith(".."):
                    return rel.replace("\\", "/"), False
        except OSError:
            pass

    # 3. Relative path fallback (e.g. "./main.tex" or "main.tex")
    if not os.path.isabs(norm_str):
        cleaned = norm_str.replace("\\", "/").lstrip("./")
        if (build_dir / cleaned).exists() or (project_dir and (project_dir / cleaned).exists()):
            return cleaned, False

    return None, True


def _find_synctex_file(build_dir: Path, pdf_path: Path) -> Optional[Path]:
    for cand in (
        build_dir / f"{pdf_path.stem}.synctex.gz",
        build_dir / f"{pdf_path.stem}.synctex",
    ):
        if cand.is_file():
            return cand
    return None


def _parse_synctex_python(synctex_path: Path) -> Optional[Dict[str, object]]:
    """Pure-Python `.synctex.gz` / `.synctex` parser (zero external binary needed).

    Enables full bidirectional SyncTeX forward & inverse jump when running with
    bundled Tectonic on Windows/macOS machines without TeX Live / MiKTeX CLI tools.
    """
    try:
        if synctex_path.suffix == ".gz":
            raw_text = gzip.open(synctex_path, "rt", encoding="utf-8", errors="replace").read()
        else:
            raw_text = synctex_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    inputs: Dict[int, str] = {}
    unit = 1.0
    mag = 1000.0
    x_off = 0.0
    y_off = 0.0
    cur_page = 0
    hbox_stack: List[Tuple[int, int, float, float, float, float]] = []
    # Each entry: (page, tag, line, h, v, W, H, x, y, is_leaf)
    nodes: List[Tuple[int, int, int, float, float, float, float, float, float, bool]] = []
    scale = 1.0 / 65781.76

    for ln in raw_text.splitlines():
        if not ln:
            continue
        ch = ln[0]
        if cur_page == 0:
            if ln.startswith("Input:"):
                parts = ln.split(":", 2)
                if len(parts) == 3 and parts[1].isdigit():
                    inputs[int(parts[1])] = parts[2].strip()
                continue
            if ln.startswith("Unit:"):
                try:
                    unit = float(ln.split(":", 1)[1].strip())
                except ValueError:
                    pass
                continue
            if ln.startswith("Magnification:"):
                try:
                    mag = float(ln.split(":", 1)[1].strip())
                except ValueError:
                    pass
                continue
            if ln.startswith("X Offset:"):
                try:
                    x_off = float(ln.split(":", 1)[1].strip())
                except ValueError:
                    pass
                continue
            if ln.startswith("Y Offset:"):
                try:
                    y_off = float(ln.split(":", 1)[1].strip())
                except ValueError:
                    pass
                continue
            if ch == "{":
                scale = (unit * (mag / 1000.0)) / 65781.76
                try:
                    cur_page = int(ln[1:].strip())
                except ValueError:
                    cur_page = 1
                hbox_stack.clear()
            continue

        if ch == "{":
            try:
                cur_page = int(ln[1:].strip())
            except ValueError:
                pass
            hbox_stack.clear()
            continue
        if ch == "}":
            cur_page = 0
            hbox_stack.clear()
            continue
        if ch == ")":
            if hbox_stack:
                hbox_stack.pop()
            continue
        if ch in ("(", "h", "v", "x", "g", "k", "$"):
            # Parse tag,line[,col]:h,v[:W,H,D]
            body = ln[1:]
            colon_parts = body.split(":")
            if len(colon_parts) < 2:
                continue
            tl = colon_parts[0].split(",")
            hv = colon_parts[1].split(",")
            if len(tl) < 2 or len(hv) < 2:
                continue
            try:
                tag = int(tl[0])
                line_num = int(tl[1])
                h_pt = (float(hv[0]) + x_off) * scale
                v_pt = (float(hv[1]) + y_off) * scale
            except ValueError:
                continue

            if ch == "(":
                w_pt = h_box = 0.0
                if len(colon_parts) >= 3:
                    whd = colon_parts[2].split(",")
                    try:
                        w_pt = float(whd[0]) * scale if len(whd) > 0 else 0.0
                        h_box = float(whd[1]) * scale if len(whd) > 1 else 0.0
                    except ValueError:
                        pass
                hbox_stack.append((tag, line_num, h_pt, v_pt, w_pt, h_box))
                nodes.append((cur_page, tag, line_num, h_pt, v_pt, w_pt, h_box, h_pt, v_pt, False))
            elif ch in ("h", "v"):
                w_pt = h_box = 0.0
                if len(colon_parts) >= 3:
                    whd = colon_parts[2].split(",")
                    try:
                        w_pt = float(whd[0]) * scale if len(whd) > 0 else 0.0
                        h_box = float(whd[1]) * scale if len(whd) > 1 else 0.0
                    except ValueError:
                        pass
                if hbox_stack:
                    _, _, bh, bv, bw, bH = hbox_stack[-1]
                    nodes.append((cur_page, tag, line_num, bh, bv, bw, bH, h_pt, v_pt, True))
                else:
                    nodes.append((cur_page, tag, line_num, h_pt, v_pt, w_pt, h_box, h_pt, v_pt, True))
            else:
                if hbox_stack:
                    _, _, bh, bv, bw, bH = hbox_stack[-1]
                    nodes.append((cur_page, tag, line_num, bh, bv, bw, bH, h_pt, v_pt, True))
                else:
                    nodes.append((cur_page, tag, line_num, h_pt, v_pt, 0.0, 0.0, h_pt, v_pt, True))

    return {"inputs": inputs, "nodes": nodes}


def _match_input_tags(
    inputs: Dict[int, str],
    clean_rel: str,
    build_dir: Path,
    project_dir: Optional[Path],
) -> List[int]:
    matched: List[int] = []
    target_norm = clean_rel.replace("\\", "/").lstrip("./").lower()
    for tag, raw in inputs.items():
        rel, is_ext = _resolve_input_to_project_rel(raw, build_dir, project_dir)
        if not is_ext and rel and rel.replace("\\", "/").lstrip("./").lower() == target_norm:
            matched.append(tag)
            continue
        raw_norm = raw.replace("\\", "/").lower()
        if raw_norm.endswith("/" + target_norm) or raw_norm == target_norm:
            matched.append(tag)
    return matched


def _python_forward_query(
    parsed: Dict[str, object],
    tags: List[int],
    target_line: int,
) -> List[Dict[str, float]]:
    tag_set = set(tags)
    nodes = parsed["nodes"]
    assert isinstance(nodes, list)
    leaf_hits: List[Dict[str, float]] = []
    box_hits: List[Dict[str, float]] = []
    for page, tag, ln, h, v, w, hb, x, y, is_leaf in nodes:
        if tag in tag_set and ln == target_line:
            rec = {"page": float(page), "h": h, "v": v, "W": w, "H": hb, "x": x, "y": y}
            if is_leaf:
                leaf_hits.append(rec)
            else:
                box_hits.append(rec)
    return leaf_hits or box_hits


def _python_inverse_query(
    parsed: Dict[str, object],
    page: int,
    x: float,
    y: float,
    build_dir: Path,
    project_dir: Optional[Path],
) -> Optional[Dict[str, object]]:
    inputs = parsed["inputs"]
    nodes = parsed["nodes"]
    assert isinstance(inputs, dict) and isinstance(nodes, list)

    # Pre-resolve project tags so clicks prefer real project source files over style/class internals
    proj_tags: Dict[int, str] = {}
    for tag, raw in inputs.items():
        rel, is_ext = _resolve_input_to_project_rel(raw, build_dir, project_dir)
        if not is_ext and rel:
            proj_tags[tag] = raw

    best_score = float("inf")
    best_hit: Optional[Tuple[int, int]] = None

    for allow_external in (False, True):
        for p, tag, ln, h, v, w, hb, nx, ny, is_leaf in nodes:
            if p != page or ln <= 0:
                continue
            if not allow_external and tag not in proj_tags:
                continue
            box_h = max(hb, 10.0)
            box_w = max(w, 12.0)
            top = v - box_h - 2.0
            bot = v + 3.0
            left = h - 2.0
            right = h + box_w + 2.0

            dy = 0.0 if top <= y <= bot else min(abs(y - top), abs(y - bot))
            dx = 0.0 if left <= x <= right else min(abs(x - left), abs(x - right))
            # Prefer exact box containment, vertical proximity (line accuracy), and leaf nodes
            leaf_dx = abs(x - nx) * 0.05 if is_leaf else 4.0
            score = dy * 6.0 + dx * 1.5 + leaf_dx
            if score < best_score:
                best_score = score
                best_hit = (tag, ln)
        if best_hit is not None and best_score < 60.0:
            break

    if not best_hit:
        return None
    raw_input = inputs.get(best_hit[0], "")
    return {"input": raw_input, "line": best_hit[1], "column": -1}


def forward_sync(
    build_dir: Path,
    rel_file: str,
    line: int,
    col: int = 1,
    page_hint: int = 0,
) -> Dict[str, object]:
    """Forward sync: TeX (file, line, col) -> PDF page & normalized highlight boxes."""
    synctex_bin = find_synctex_bin()

    syncmap = load_syncmap(build_dir) or {}
    main_file = str(syncmap.get("main_file") or "main.tex")
    variant = str(syncmap.get("variant") or "src")
    project_dir = Path(str(syncmap["project_dir"])) if syncmap.get("project_dir") else None
    pdf_path = _find_pdf_in_build(build_dir, main_file)
    if not pdf_path:
        return {"ok": False, "error": "当前构建目录未找到 PDF，请先编译"}
    synctex_file = _find_synctex_file(build_dir, pdf_path)
    if not synctex_file:
        return {"ok": False, "error": "未找到 SyncTeX 索引文件，请重新编译 (⌘B)"}

    clean_rel = rel_file.replace("\\", "/").lstrip("./")
    is_main = clean_rel == main_file.replace("\\", "/").lstrip("./")
    compiled_line = (
        _map_line(syncmap.get("orig_to_compiled"), line) if is_main else max(1, line)
    )

    env = _tex_env()
    # Try relative name first, then ./ prefix, then absolute path inside build_dir
    candidates = [clean_rel, f"./{clean_rel}", str(build_dir.resolve() / clean_rel)]
    py_cache: Dict[str, object] = {}

    def _query_synctex_line(target_ln: int, target_col: int) -> List[Dict[str, float]]:
        if synctex_bin:
            for cand in candidates:
                spec = f"{target_ln}:{max(0, target_col)}:{cand}"
                try:
                    proc = subprocess.run(
                        [synctex_bin, "view", "-i", spec, "-o", pdf_path.name],
                        cwd=str(build_dir),
                        env=env,
                        capture_output=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=10,
                        **_no_window_kwargs(),
                    )
                except (subprocess.TimeoutExpired, OSError):
                    continue
                recs = _parse_synctex_view_output(proc.stdout or "")
                if recs:
                    return recs
        # Pure-Python `.synctex.gz` fallback (works without external synctex CLI, e.g. bundled Tectonic)
        if "parsed" not in py_cache:
            parsed = _parse_synctex_python(synctex_file)
            py_cache["parsed"] = parsed
            py_cache["tags"] = (
                _match_input_tags(parsed["inputs"], clean_rel, build_dir, project_dir)  # type: ignore[arg-type]
                if parsed
                else []
            )
        parsed = py_cache.get("parsed")
        tags = py_cache.get("tags") or []
        if parsed and tags:
            return _python_forward_query(parsed, tags, target_ln)  # type: ignore[arg-type]
        return []

    matched_line = compiled_line
    records = _query_synctex_line(compiled_line, col)

    # Fallback: if cursor sits on a blank line, comment, \label, \begin/\end, or preamble,
    # probe nearby lines (or the first body line after \begin{document}) so jump stays responsive.
    if not records:
        probe_lines: List[int] = []
        tex_fp = build_dir / clean_rel
        max_ln = compiled_line + 12
        if tex_fp.is_file():
            try:
                tex_lines = tex_fp.read_text(encoding="utf-8", errors="ignore").splitlines()
                max_ln = max(1, len(tex_lines))
                if is_main:
                    doc_start = next((idx for idx, s in enumerate(tex_lines, 1) if "\\begin{document}" in s), None)
                    if doc_start and compiled_line <= doc_start:
                        for off in range(1, 15):
                            if doc_start + off <= max_ln:
                                probe_lines.append(doc_start + off)
            except OSError:
                pass
        for delta in (1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6):
            cand_ln = compiled_line + delta
            if 1 <= cand_ln <= max_ln and cand_ln not in probe_lines:
                probe_lines.append(cand_ln)
        for cand_ln in probe_lines:
            recs = _query_synctex_line(cand_ln, 0)
            if recs:
                records = recs
                matched_line = cand_ln
                break

    if not records:
        return {
            "ok": False,
            "variant": variant,
            "mapped_line": compiled_line,
            "error": "该行（可能是注释、空行或导言区设置）在 PDF 中无对应排版内容",
        }

    # Pick the primary page from the first record
    primary_page = int(records[0]["page"])
    same_page = [r for r in records if int(r.get("page", -1)) == primary_page]

    # Look up exact PDF page dimensions in big points (72 dpi)
    page_sizes = syncmap.get("page_sizes") or {}
    psize = page_sizes.get(str(primary_page)) or {}
    pt_w = float(psize.get("pt_width") or 612.0)
    pt_h = float(psize.get("pt_height") or 792.0)

    boxes: List[Dict[str, float]] = []
    for r in same_page:
        h = float(r.get("h", r.get("x", 0.0)))
        v = float(r.get("v", r.get("y", 0.0)))
        w = float(r.get("W", 0.0))
        hb = float(r.get("H", 0.0))
        if w <= 0.5 or hb <= 0.5:
            continue
        # Add subtle vertical padding (1.5pt above, 2.5pt descender below) for crisp highlight
        top_pt = max(0.0, v - hb - 1.5)
        height_pt = max(10.0, hb + 4.0)
        left_pt = max(0.0, h - 2.0)
        width_pt = min(pt_w - left_pt, w + 4.0)
        boxes.append(
            {
                "left_pct": round((left_pt / pt_w) * 100.0, 4),
                "top_pct": round((top_pt / pt_h) * 100.0, 4),
                "width_pct": round((width_pt / pt_w) * 100.0, 4),
                "height_pct": round((height_pt / pt_h) * 100.0, 4),
                "h": h,
                "v": v,
                "W": w,
                "H": hb,
            }
        )

    # Fallback when all SyncTeX boxes had zero width/height (e.g., anchor/vertical glue)
    if not boxes:
        r0 = same_page[0]
        x = float(r0.get("x", r0.get("h", 72.0)))
        y = float(r0.get("y", r0.get("v", 72.0)))
        top_pt = max(0.0, y - 10.0)
        left_pt = max(0.0, x - 6.0)
        boxes.append(
            {
                "left_pct": round((left_pt / pt_w) * 100.0, 4),
                "top_pct": round((top_pt / pt_h) * 100.0, 4),
                "width_pct": round((min(pt_w - left_pt, 180.0) / pt_w) * 100.0, 4),
                "height_pct": round((16.0 / pt_h) * 100.0, 4),
                "h": x,
                "v": y,
                "W": 180.0,
                "H": 14.0,
            }
        )

    # Deduplicate nearly-identical overlapping boxes
    deduped: List[Dict[str, float]] = []
    for b in boxes:
        dup = False
        for ex in deduped:
            if (
                abs(b["top_pct"] - ex["top_pct"]) < 0.25
                and abs(b["left_pct"] - ex["left_pct"]) < 0.5
                and abs(b["width_pct"] - ex["width_pct"]) < 1.0
            ):
                dup = True
                break
        if not dup:
            deduped.append(b)

    return {
        "ok": True,
        "variant": variant,
        "page": primary_page,
        "mapped_line": compiled_line,
        "matched_line": matched_line,
        "exact": matched_line == compiled_line,
        "pt_width": pt_w,
        "pt_height": pt_h,
        "boxes": deduped[:24],
    }


def inverse_sync(
    build_dir: Path,
    page: int,
    x: float,
    y: float,
) -> Dict[str, object]:
    """Inverse sync: PDF (page, x_pt, y_pt) -> project TeX (file, line, col)."""
    synctex_bin = find_synctex_bin()

    syncmap = load_syncmap(build_dir) or {}
    main_file = str(syncmap.get("main_file") or "main.tex")
    variant = str(syncmap.get("variant") or "src")
    project_dir = Path(str(syncmap["project_dir"])) if syncmap.get("project_dir") else None

    pdf_path = _find_pdf_in_build(build_dir, main_file)
    if not pdf_path:
        return {"ok": False, "error": "当前构建目录未找到 PDF，请先编译"}
    synctex_file = _find_synctex_file(build_dir, pdf_path)
    if not synctex_file:
        return {"ok": False, "error": "未找到 SyncTeX 索引文件，请重新编译 (⌘B)"}

    parsed: Optional[Dict[str, object]] = None
    if synctex_bin:
        spec = f"{max(1, int(page))}:{x:.2f}:{y:.2f}:{pdf_path.name}"
        try:
            proc = subprocess.run(
                [synctex_bin, "edit", "-o", spec],
                cwd=str(build_dir),
                env=_tex_env(),
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                **_no_window_kwargs(),
            )
            parsed = _parse_synctex_edit_output(proc.stdout or "")
        except (subprocess.TimeoutExpired, OSError):
            parsed = None

    if not parsed:
        py_data = _parse_synctex_python(synctex_file)
        if py_data:
            parsed = _python_inverse_query(py_data, max(1, int(page)), x, y, build_dir, project_dir)

    if not parsed:
        return {"ok": False, "error": "未找到该 PDF 位置对应的 TeX 源码行"}

    raw_input = str(parsed["input"])
    compiled_line = max(1, int(parsed["line"]))
    col = int(parsed.get("column", -1))

    rel_file, is_external = _resolve_input_to_project_rel(raw_input, build_dir, project_dir)
    if is_external or not rel_file:
        return {
            "ok": False,
            "external": True,
            "raw_file": raw_input,
            "error": "该点击区域属于宏包或模板自动生成的页眉/页脚/编号，无对应项目源码行",
        }

    is_main = rel_file == main_file.replace("\\", "/").lstrip("./")
    orig_line = (
        _map_line(syncmap.get("compiled_to_orig"), compiled_line) if is_main else compiled_line
    )

    return {
        "ok": True,
        "variant": variant,
        "file": rel_file,
        "line": orig_line,
        "compiled_line": compiled_line,
        "column": col,
    }
