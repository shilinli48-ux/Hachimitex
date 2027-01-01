"""Clean Submission / arXiv Source Archive Exporter for Hachimitex.

Builds a clean `.zip` package ready for arXiv, IEEE, ACM, or journal submission:
1. Strips build clutter (.aux, .log, .synctex.gz, .git, _build, .DS_Store, output main PDF).
2. Preserves all .tex, .cls, .sty, .bst, .bib, and figure assets (.png/.jpg/.pdf/.eps/.svg).
3. Optionally strips `%` comments safely from all .tex files (preserving `\\%` and verbatim
   environments like verbatim / lstlisting / minted) so private notes never leak on arXiv.
4. Optionally bundles the pre-compiled `<stem>.bbl` from the latest build (required by arXiv).
"""

from __future__ import annotations

import re
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional

SKIP_DIRS = {".git", "_build", "__pycache__", ".vscode", ".idea", "node_modules"}
SKIP_EXTS = {
    ".aux",
    ".log",
    ".out",
    ".toc",
    ".lof",
    ".lot",
    ".fls",
    ".fdb_latexmk",
    ".synctex",
    ".gz",
    ".nav",
    ".snm",
    ".vrb",
    ".xdv",
    ".blg",
    ".bcf",
    ".xml",
    ".idx",
    ".ilg",
    ".ind",
    ".bak",
    ".tmp",
}
VERBATIM_ENVS = {"verbatim", "verbatim*", "lstlisting", "minted", "comment"}
BEGIN_ENV_RE = re.compile(r"\\begin\{([a-zA-Z0-9*]+)\}")
END_ENV_RE = re.compile(r"\\end\{([a-zA-Z0-9*]+)\}")


def _find_unescaped_percent(line: str) -> int:
    """Return index of first unescaped `%` in `line`, or -1 if none."""
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\":
            i += 2  # skip escaped character (including \% and \\)
            continue
        if ch == "%":
            return i
        i += 1
    return -1


def strip_latex_comments(tex: str) -> str:
    """Safely remove `%` comments from LaTeX source while preserving `\\%` and verbatim blocks."""
    out_lines: List[str] = []
    in_verbatim: Optional[str] = None
    in_comment_env = False

    for raw_line in tex.splitlines(keepends=True):
        eol = ""
        body = raw_line
        if body.endswith("\r\n"):
            eol = "\r\n"
            body = body[:-2]
        elif body.endswith("\n"):
            eol = "\n"
            body = body[:-1]

        if in_comment_env:
            if re.search(r"\\end\{comment\}", body):
                in_comment_env = False
            continue

        if in_verbatim is not None:
            out_lines.append(raw_line)
            m_end = END_ENV_RE.search(body)
            if m_end and m_end.group(1) == in_verbatim:
                in_verbatim = None
            continue

        # Check for \begin{verbatim} / \begin{lstlisting} / \begin{comment} before %
        pct = _find_unescaped_percent(body)
        code_part = body if pct == -1 else body[:pct]

        m_beg = BEGIN_ENV_RE.search(code_part)
        if m_beg and m_beg.group(1) in VERBATIM_ENVS:
            env_name = m_beg.group(1)
            if env_name == "comment":
                if not re.search(r"\\end\{comment\}", code_part):
                    in_comment_env = True
                continue
            out_lines.append(raw_line)
            if not re.search(rf"\\end\{{{re.escape(env_name)}\}}", code_part):
                in_verbatim = env_name
            continue

        if pct == -1:
            out_lines.append(raw_line)
            continue

        # Pure comment line (only whitespace before %) -> drop whole line cleanly
        if code_part.strip() == "":
            continue

        # Inline comment after code: preserve trailing code without extra spaces.
        # If the comment immediately followed a token without whitespace (e.g. `foo%`),
        # keep a bare `%` only when needed to avoid introducing a stray space before newline?
        # Standard LaTeX treats newline as space; trimming trailing whitespace is clean and safe.
        out_lines.append(code_part.rstrip(" \t") + eol)

    return "".join(out_lines)


def _should_skip_file(rel: Path, main_pdf_name: str) -> bool:
    for part in rel.parts[:-1]:
        if part in SKIP_DIRS or part.startswith("."):
            return True
    name = rel.name
    if name.startswith(".") or name == ".DS_Store":
        return True
    if name.lower().endswith(".synctex.gz"):
        return True
    # Skip compiled output PDF at project root matching main_file stem,
    # while keeping figure PDFs (e.g. figures/arch.pdf or fig1.pdf)!
    if len(rel.parts) == 1 and name == main_pdf_name:
        return True
    if rel.suffix.lower() in SKIP_EXTS:
        return True
    return False


def export_submission_zip(
    project_dir: Path,
    export_dir: Path,
    project_name: str,
    main_file: str = "main.tex",
    build_dir: Optional[Path] = None,
    strip_comments: bool = True,
    include_bbl: bool = True,
) -> Dict[str, object]:
    """Create a clean submission `.zip` archive ready for arXiv or journal upload."""
    if not project_dir.is_dir():
        raise ValueError(f"项目目录不存在: {project_dir}")

    export_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", (project_name or "paper")).strip("_") or "paper"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    zip_name = f"{slug}_submission_{stamp}.zip"
    zip_path = export_dir / zip_name

    main_stem = Path(main_file).stem
    main_pdf_name = f"{main_stem}.pdf"
    included_files: List[str] = []
    stripped_tex_count = 0
    included_bbl = False

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fp in sorted(project_dir.rglob("*")):
            if not fp.is_file():
                continue
            rel = fp.relative_to(project_dir)
            if _should_skip_file(rel, main_pdf_name):
                continue
            arcname = str(rel).replace("\\", "/")

            if strip_comments and fp.suffix.lower() == ".tex":
                raw_text = fp.read_text(encoding="utf-8", errors="replace")
                cleaned = strip_latex_comments(raw_text)
                zf.writestr(arcname, cleaned.encode("utf-8"))
                stripped_tex_count += 1
            else:
                zf.write(fp, arcname=arcname)
            included_files.append(arcname)

        # Include pre-compiled <stem>.bbl from latest build if requested & not already in project root
        bbl_arcname = f"{main_stem}.bbl"
        if include_bbl and bbl_arcname not in included_files and build_dir and build_dir.is_dir():
            bbl_fp = build_dir / bbl_arcname
            if bbl_fp.is_file() and bbl_fp.stat().st_size > 0:
                zf.write(bbl_fp, arcname=bbl_arcname)
                included_files.append(bbl_arcname)
                included_bbl = True

    return {
        "ok": True,
        "zip_path": str(zip_path),
        "filename": zip_name,
        "download_url": f"/api/exports/{zip_name}",
        "file_count": len(included_files),
        "stripped_tex_count": stripped_tex_count,
        "included_bbl": included_bbl,
        "size_bytes": zip_path.stat().st_size,
        "files": included_files,
    }
