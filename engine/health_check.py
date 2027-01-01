"""Pre-Submission Academic Paper Health Check Engine (zero external dependencies).

Scans an entire multi-file LaTeX project + latest TeX compile log + image figures for:
1. Broken cross-references (\ref / \eqref / \cref / \autoref pointing to missing \label)
2. Broken citations (\cite keys missing from project .bib files)
3. Unreferenced figures/tables (\label{fig:...}, \label{tab:...}) & uncited .bib entries
4. Unused figure files sitting in the project directory
5. Leftover draft markers (TODO / FIXME / XXX / TBD / ??? / \textcolor{red})
6. Severe Overfull \hbox warnings parsed from the latest compile log
7. Low-resolution raster images (PNG / JPEG width < 600 px)
"""

from __future__ import annotations

import re
import struct
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

_LABEL_RE = re.compile(r"\\label\{([^{}]+)\}")
_REF_RE = re.compile(r"\\(?:eq|c|C|auto|page|v|name)?ref\{([^{}]+)\}")
_CITE_RE = re.compile(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^{}]+)\}")
_INCGRAPH_RE = re.compile(r"\\includegraphics(?:\[[^\]]*\])*\{([^{}]+)\}")
_BIB_KEY_RE = re.compile(r"@\w+\s*\{\s*([^,\s]+)\s*,")
_DRAFT_RE = re.compile(
    r"(?:\b(?:TODO|FIXME|TBD|XXX)\b|\?\?\?|\\textcolor\{red\}|\\color\{red\})",
    re.IGNORECASE,
)
_OVERFULL_RE = re.compile(r"Overfull \\hbox \(([0-9.]+)pt too wide\).*?lines? (\d+)(?:--(\d+))?")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg"}
RASTER_EXTS = {".png", ".jpg", ".jpeg"}


def _read_image_size(path: Path) -> Optional[Tuple[int, int]]:
    """Pure-Python PNG & JPEG (SOF0/SOF2) pixel dimension reader."""
    ext = path.suffix.lower()
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if ext == ".png" and len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    if ext in {".jpg", ".jpeg"} and len(data) >= 4 and data[:2] == b"\xff\xd8":
        i = 2
        n = len(data)
        while i + 4 < n:
            if data[i] != 0xFF:
                i += 1
                continue
            while i < n and data[i] == 0xFF:
                i += 1
            if i >= n:
                break
            marker = data[i]
            i += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if i + 2 > n:
                break
            seg_len = struct.unpack(">H", data[i : i + 2])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB) and i + 7 <= n:
                h, w = struct.unpack(">HH", data[i + 3 : i + 7])
                return int(w), int(h)
            i += max(2, seg_len)
    return None


def _strip_line_comment(line: str) -> str:
    """Return portion of a LaTeX line before an unescaped `%`."""
    i = 0
    while i < len(line):
        if line[i] == "\\" and i + 1 < len(line):
            i += 2
            continue
        if line[i] == "%":
            return line[:i]
        i += 1
    return line


def run_paper_health_check(
    project_dir: Path,
    main_file: str = "main.tex",
    compile_log: str = "",
) -> Dict[str, object]:
    """Audit the entire project and return structured issues + 0..100 submission health score."""
    tex_files: List[Path] = []
    bib_files: List[Path] = []
    img_files: List[Path] = []

    if project_dir.exists():
        for p in sorted(project_dir.rglob("*")):
            if not p.is_file():
                continue
            rel_parts = p.relative_to(project_dir).parts
            if any(part.startswith(".") or part == "_build" for part in rel_parts):
                continue
            ext = p.suffix.lower()
            if ext == ".tex":
                tex_files.append(p)
            elif ext == ".bib":
                bib_files.append(p)
            elif ext in IMAGE_EXTS:
                img_files.append(p)

    # Collect defined labels, used refs, used cites, included graphics, draft markers
    labels: Dict[str, Tuple[str, int]] = {}
    used_refs: List[Tuple[str, str, int]] = []  # (key, rel_file, line)
    used_cites: List[Tuple[str, str, int]] = []
    used_graphics: Set[str] = set()
    issues: List[Dict[str, object]] = []

    def add_issue(
        severity: str,
        category: str,
        title: str,
        detail: str,
        file: str = "",
        line: int = 0,
    ) -> None:
        issues.append(
            {
                "severity": severity,  # 'error' | 'warning' | 'info'
                "category": category,
                "title": title,
                "detail": detail,
                "file": file,
                "line": line,
            }
        )

    for tf in tex_files:
        rel = str(tf.relative_to(project_dir)).replace("\\", "/")
        try:
            text = tf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, raw_line in enumerate(text.splitlines(), 1):
            code = _strip_line_comment(raw_line)
            for m in _LABEL_RE.finditer(code):
                lbl = m.group(1).strip()
                if lbl and lbl not in labels:
                    labels[lbl] = (rel, lineno)
            for m in _REF_RE.finditer(code):
                for key in m.group(1).split(","):
                    k = key.strip()
                    if k:
                        used_refs.append((k, rel, lineno))
            for m in _CITE_RE.finditer(code):
                for key in m.group(1).split(","):
                    k = key.strip()
                    if k:
                        used_cites.append((k, rel, lineno))
            for m in _INCGRAPH_RE.finditer(code):
                g = m.group(1).strip().strip('"')
                if g:
                    used_graphics.add(g.replace("\\", "/"))
                    used_graphics.add(Path(g).name)
                    used_graphics.add(Path(g).stem)

            # Check leftover draft markers (check full line for TODO/FIXME/???; code-only for red text)
            if _DRAFT_RE.search(raw_line):
                snippet = raw_line.strip()[:80]
                add_issue(
                    "warning",
                    "draft",
                    "残留草稿/待办标记",
                    f"第 {lineno} 行包含待处理内容：{snippet}",
                    file=rel,
                    line=lineno,
                )

    # Collect BibTeX keys
    bib_keys: Dict[str, Tuple[str, int]] = {}
    for bf in bib_files:
        rel = str(bf.relative_to(project_dir)).replace("\\", "/")
        try:
            text = bf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, raw_line in enumerate(text.splitlines(), 1):
            m = _BIB_KEY_RE.search(raw_line)
            if m:
                k = m.group(1).strip()
                if k and k not in bib_keys:
                    bib_keys[k] = (rel, lineno)

    # 1. Broken \ref{}
    ref_set: Set[str] = set()
    for key, rel, lineno in used_refs:
        ref_set.add(key)
        if key not in labels:
            add_issue(
                "error",
                "broken_ref",
                f"断掉的交叉引用 \\ref{{{key}}}",
                f"全项目未找到对应的 \\label{{{key}}}，编译 PDF 将显示为 ??",
                file=rel,
                line=lineno,
            )

    # 2. Broken \cite{}
    cite_set: Set[str] = set()
    for key, rel, lineno in used_cites:
        cite_set.add(key)
        if bib_keys and key not in bib_keys:
            add_issue(
                "error",
                "broken_cite",
                f"缺失参考文献 \\cite{{{key}}}",
                f"项目 .bib 文件中未找到条目 `{key}`，请通过 ⌘K 搜索补全",
                file=rel,
                line=lineno,
            )

    # 3. Unreferenced fig/tab labels
    for lbl, (rel, lineno) in labels.items():
        low = lbl.lower()
        if (low.startswith("fig:") or low.startswith("tab:") or low.startswith("alg:")) and lbl not in ref_set:
            add_issue(
                "warning",
                "unused_label",
                f"图表标签未在正文引用：{lbl}",
                "投稿规范通常要求每个图/表都在正文通过 \\ref{} 提及",
                file=rel,
                line=lineno,
            )

    # 4. Uncited .bib entries
    for k, (rel, lineno) in bib_keys.items():
        if k not in cite_set:
            add_issue(
                "info",
                "unused_bib",
                f"文献库中未引用的条目：{k}",
                f"存在于 {rel} 但正文未使用 \\cite{{{k}}}（不影响编译，可按需清理）",
                file=rel,
                line=lineno,
            )

    # 5. Unused images + low-resolution raster images
    for img in img_files:
        rel = str(img.relative_to(project_dir)).replace("\\", "/")
        rel_no_ext = str(img.relative_to(project_dir).with_suffix("")).replace("\\", "/")
        is_used = (
            rel in used_graphics
            or rel_no_ext in used_graphics
            or img.name in used_graphics
            or img.stem in used_graphics
        )
        if not is_used:
            add_issue(
                "info",
                "unused_figure",
                f"未使用的图片文件：{rel}",
                "项目目录中的该文件未在任何 .tex 中通过 \\includegraphics 引用",
                file=rel,
                line=0,
            )
        if img.suffix.lower() in RASTER_EXTS:
            dims = _read_image_size(img)
            if dims:
                w, h = dims
                if w < 600:
                    add_issue(
                        "warning",
                        "low_res_image",
                        f"图片分辨率偏低：{rel} ({w}×{h}px)",
                        "期刊/顶会投稿建议位图宽度 ≥ 900px（或优先导出 PDF/SVG 矢量图以免打印模糊）",
                        file=rel,
                        line=0,
                    )

    # 6. Severe Overfull \hbox from latest compile log (>= 8pt overflow)
    if compile_log:
        seen_overfull: Set[Tuple[int, str]] = set()
        for m in _OVERFULL_RE.finditer(compile_log):
            pts = float(m.group(1))
            ln = int(m.group(2))
            if pts >= 8.0 and (ln, m.group(1)) not in seen_overfull:
                seen_overfull.add((ln, m.group(1)))
                add_issue(
                    "warning",
                    "overfull",
                    f"严重排版超宽：Overfull \\hbox ({pts:.1f}pt)",
                    f"第 {ln} 行附近公式、表格或长单词超出页边距 {pts:.1f}pt，建议换行或调小表格列宽",
                    file=main_file,
                    line=ln,
                )

    # Sort errors first, then warnings, then info
    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda it: (order.get(str(it["severity"]), 9), str(it["file"]), int(it["line"])))

    err_cnt = sum(1 for it in issues if it["severity"] == "error")
    warn_cnt = sum(1 for it in issues if it["severity"] == "warning")
    info_cnt = sum(1 for it in issues if it["severity"] == "info")
    score = max(0, min(100, 100 - err_cnt * 18 - warn_cnt * 6 - info_cnt * 1))

    return {
        "ok": True,
        "score": score,
        "counts": {
            "errors": err_cnt,
            "warnings": warn_cnt,
            "info": info_cnt,
            "tex_files": len(tex_files),
            "bib_entries": len(bib_keys),
            "figures": len(img_files),
            "labels": len(labels),
        },
        "issues": issues,
    }
