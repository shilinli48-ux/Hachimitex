"""Cross-Platform PDF Full-Text & Bounding-Box Search for Hachimitex.

Backends (in priority order):
1. macOS native PDFKit helper (`pdfrender --search <pdf> <query>`) -> exact highlight boxes.
2. PyMuPDF (`fitz`, bundled on Windows) -> exact highlight boxes.
3. `pdftotext` CLI fallback -> page-level matches & snippets.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional


def _no_window_kwargs() -> Dict[str, object]:
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def search_pdf_text(
    pdf_path: Path,
    query: str,
    pdfrender_bin: Optional[Path] = None,
    max_matches: int = 120,
) -> Dict[str, object]:
    q = (query or "").strip()
    if not q:
        return {"ok": True, "query": "", "count": 0, "matches": [], "backend": "none"}
    if not pdf_path.is_file():
        return {"ok": False, "error": "PDF 文件不存在，请先编译文档", "matches": []}

    # 1. macOS native PDFKit helper (`pdfrender --search`)
    if pdfrender_bin and pdfrender_bin.is_file():
        try:
            proc = subprocess.run(
                [str(pdfrender_bin), "--search", str(pdf_path), q],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                **_no_window_kwargs(),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout.strip())
                if isinstance(data, dict) and data.get("ok"):
                    return data
        except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError):
            pass

    # 2. PyMuPDF (fitz) — exact bounding boxes on Windows / Linux / macOS
    try:
        import fitz  # type: ignore[import-not-found]

        doc = fitz.open(str(pdf_path))
        matches: List[Dict[str, object]] = []
        try:
            for p_idx in range(len(doc)):
                page = doc[p_idx]
                rect = page.rect
                pw = max(1.0, float(rect.width))
                ph = max(1.0, float(rect.height))
                hits = page.search_for(q)
                if not hits:
                    continue
                page_text = (page.get_text("text") or "").replace("\n", " ")
                low_text = page_text.lower()
                low_q = q.lower()
                search_pos = 0
                for h in hits:
                    if len(matches) >= max_matches:
                        break
                    pos = low_text.find(low_q, search_pos)
                    if pos != -1:
                        s0 = max(0, pos - 28)
                        e0 = min(len(page_text), pos + len(q) + 42)
                        snippet = page_text[s0:e0].strip()
                        search_pos = pos + len(q)
                    else:
                        snippet = q
                    left_pct = max(0.0, min(100.0, (float(h.x0) / pw) * 100.0))
                    top_pct = max(0.0, min(100.0, (float(h.y0) / ph) * 100.0))
                    w_pct = max(0.8, min(100.0 - left_pct, (float(h.width) / pw) * 100.0))
                    h_pct = max(0.8, min(100.0 - top_pct, (float(h.height) / ph) * 100.0))
                    matches.append(
                        {
                            "page": p_idx + 1,
                            "snippet": snippet,
                            "left_pct": round(left_pct, 2),
                            "top_pct": round(top_pct, 2),
                            "width_pct": round(w_pct, 2),
                            "height_pct": round(h_pct, 2),
                        }
                    )
                if len(matches) >= max_matches:
                    break
        finally:
            doc.close()
        return {
            "ok": True,
            "query": q,
            "count": len(matches),
            "matches": matches,
            "backend": "pymupdf",
        }
    except Exception:
        pass

    # 3. `pdftotext` CLI fallback (page-level hits without bounding boxes)
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        try:
            proc = subprocess.run(
                [pdftotext, str(pdf_path), "-"],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                **_no_window_kwargs(),
            )
            if proc.returncode == 0:
                pages = proc.stdout.split("\f")
                matches = []
                pat = re.compile(re.escape(q), re.IGNORECASE)
                for p_idx, ptxt in enumerate(pages, start=1):
                    flat = re.sub(r"\s+", " ", ptxt)
                    for m in pat.finditer(flat):
                        s0 = max(0, m.start() - 28)
                        e0 = min(len(flat), m.end() + 42)
                        matches.append(
                            {
                                "page": p_idx,
                                "snippet": flat[s0:e0].strip(),
                                "left_pct": 6.0,
                                "top_pct": 10.0,
                                "width_pct": 88.0,
                                "height_pct": 3.0,
                            }
                        )
                        if len(matches) >= max_matches:
                            break
                    if len(matches) >= max_matches:
                        break
                return {
                    "ok": True,
                    "query": q,
                    "count": len(matches),
                    "matches": matches,
                    "backend": "pdftotext",
                }
        except (subprocess.TimeoutExpired, OSError):
            pass

    return {
        "ok": False,
        "error": "当前环境暂未找到可用的 PDF 文字检索后端（macOS 请确保已编译 pdfrender，Windows 请确认内置 PyMuPDF）。",
        "matches": [],
    }
