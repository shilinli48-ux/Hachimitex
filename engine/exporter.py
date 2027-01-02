"""Clean Submission / arXiv Source Archive Exporter for Hachimitex.

Builds a clean `.zip` package ready for arXiv, IEEE, ACM, or journal submission:
1. Strips build clutter (.aux, .log, .synctex.gz, .git, _build, .DS_Store, output main PDF).
2. Preserves all .tex, .cls, .sty, .bst, .bib, and figure assets (.png/.jpg/.pdf/.eps/.svg).
3. Optionally strips `%` comments safely from all .tex files (preserving `\\%` and verbatim
   environments like verbatim / lstlisting / minted) so private notes never leak on arXiv.
4. Optionally bundles the pre-compiled `<stem>.bbl` from the latest build (required by arXiv).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape

SKIP_DIRS = {".git", ".hachimitex", "_build", "__pycache__", ".vscode", ".idea", "node_modules"}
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


def detect_pandoc_bin() -> Optional[str]:
    """Locate pandoc executable on macOS / Windows / Linux."""
    found = shutil.which("pandoc")
    if found:
        return found
    if sys.platform == "darwin":
        for cand in ("/opt/homebrew/bin/pandoc", "/usr/local/bin/pandoc"):
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    elif sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        prog = os.environ.get("ProgramFiles", r"C:\Program Files")
        for cand in (
            os.path.join(local, "Pandoc", "pandoc.exe"),
            os.path.join(prog, "Pandoc", "pandoc.exe"),
            os.path.join(str(Path.home()), "scoop", "shims", "pandoc.exe"),
        ):
            if cand and os.path.isfile(cand):
                return cand
    return None


def _latex_to_docx_blocks(tex: str) -> List[Dict[str, str]]:
    """Lightweight structured LaTeX -> paragraphs/headings/equations extractor for pure-Python DOCX fallback."""
    cleaned = strip_latex_comments(tex)
    m_doc = re.search(r"\\begin\{document\}([\s\S]*?)\\end\{document\}", cleaned)
    preamble = cleaned[: m_doc.start()] if m_doc else ""
    body = m_doc.group(1) if m_doc else cleaned

    blocks: List[Dict[str, str]] = []
    m_title = re.search(r"\\title(?:\[[^\]]*\])?\{([\s\S]*?)\}", preamble)
    if m_title:
        t_clean = re.sub(r"\\[a-zA-Z]+\*?|\{|\}|\\\\", " ", m_title.group(1))
        t_clean = re.sub(r"\s+", " ", t_clean).strip()
        if t_clean:
            blocks.append({"kind": "title", "text": t_clean})

    m_auth = re.search(r"\\author(?:\[[^\]]*\])?\{([\s\S]*?)\}", preamble)
    if m_auth:
        a_clean = re.sub(r"\\thanks\{[^{}]*\}|\\[a-zA-Z]+\*?|\{|\}|\\\\", " ", m_auth.group(1))
        a_clean = re.sub(r"\s+", " ", a_clean).strip()
        if a_clean:
            blocks.append({"kind": "subtitle", "text": a_clean})

    chunks = re.split(r"\n\s*\n+", body.strip())
    for ch in chunks:
        s = ch.strip()
        if not s or s.startswith(("\\maketitle", "\\bibliographystyle", "\\bibliography", "\\tableofcontents")):
            continue
        m_sec = re.match(r"\\(section|subsection|subsubsection)\*?\{([^{}]+)\}([\s\S]*)", s)
        if m_sec:
            lvl = {"section": "h1", "subsection": "h2", "subsubsection": "h3"}[m_sec.group(1)]
            blocks.append({"kind": lvl, "text": m_sec.group(2).strip()})
            rest = m_sec.group(3).strip()
            if rest:
                s = rest
            else:
                continue
        readable = re.sub(r"\\label\{[^{}]*\}", "", s)
        readable = re.sub(r"\\eqref\{([^{}]*)\}", r"(\1)", readable)
        readable = re.sub(r"\\ref\{([^{}]*)\}", r"[\1]", readable)
        readable = re.sub(r"\\cite[a-zA-Z]*(?:\[[^\]]*\])*\{([^{}]*)\}", r"[\1]", readable)
        readable = re.sub(r"\\(?:textbf|textit|emph|texttt|textrm)\{([^{}]*)\}", r"\1", readable)
        readable = re.sub(
            r"\\begin\{(theorem|lemma|proposition|corollary|definition|assumption|remark|proof)\}(?:\[([^\]]*)\])?",
            lambda m: "[" + m.group(1).capitalize() + (f" ({m.group(2)})" if m.group(2) else "") + "] ",
            readable,
        )
        readable = re.sub(r"\\end\{(theorem|lemma|proposition|corollary|definition|assumption|remark|proof|abstract)\}", "", readable)
        readable = re.sub(r"\\begin\{abstract\}", "Abstract: ", readable)
        readable = re.sub(r"\s+", " ", readable).strip()
        if readable:
            is_eq = s.startswith(("\\begin{equation", "\\begin{align", "\\[", "$$"))
            blocks.append({"kind": "equation" if is_eq else "para", "text": readable})
    return blocks


def _write_minimal_docx(docx_path: Path, blocks: List[Dict[str, str]]) -> None:
    """Write a standards-compliant OOXML `.docx` archive with zero external dependencies."""
    p_xml: List[str] = []
    for blk in blocks:
        kind = blk.get("kind", "para")
        txt = xml_escape(blk.get("text", ""))
        if kind == "title":
            p_xml.append(
                f'<w:p><w:pPr><w:jc w:val="center"/><w:spacing w:after="160"/></w:pPr>'
                f'<w:r><w:rPr><w:b/><w:sz w:val="34"/></w:rPr><w:t>{txt}</w:t></w:r></w:p>'
            )
        elif kind == "subtitle":
            p_xml.append(
                f'<w:p><w:pPr><w:jc w:val="center"/><w:spacing w:after="240"/></w:pPr>'
                f'<w:r><w:rPr><w:color w:val="555555"/><w:sz w:val="21"/></w:rPr><w:t>{txt}</w:t></w:r></w:p>'
            )
        elif kind in {"h1", "h2", "h3"}:
            sz = {"h1": "28", "h2": "24", "h3": "22"}[kind]
            p_xml.append(
                f'<w:p><w:pPr><w:spacing w:before="220" w:after="100"/></w:pPr>'
                f'<w:r><w:rPr><w:b/><w:sz w:val="{sz}"/></w:rPr><w:t>{txt}</w:t></w:r></w:p>'
            )
        elif kind == "equation":
            p_xml.append(
                f'<w:p><w:pPr><w:jc w:val="center"/><w:spacing w:before="100" w:after="100"/></w:pPr>'
                f'<w:r><w:rPr><w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/><w:sz w:val="21"/></w:rPr>'
                f'<w:t xml:space="preserve">{txt}</w:t></w:r></w:p>'
            )
        else:
            p_xml.append(
                f'<w:p><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr>'
                f'<w:r><w:rPr><w:sz w:val="22"/></w:rPr><w:t xml:space="preserve">{txt}</w:t></w:r></w:p>'
            )

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        + "".join(p_xml)
        + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>'
        "</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(docx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types.encode("utf-8"))
        zf.writestr("_rels/.rels", root_rels.encode("utf-8"))
        zf.writestr("word/document.xml", document_xml.encode("utf-8"))


def export_word_docx(
    project_dir: Path,
    export_dir: Path,
    project_name: str,
    main_file: str = "main.tex",
) -> Dict[str, object]:
    """Export LaTeX project to Word `.docx` (uses Pandoc for native editable OMML math & bibliography,
    falling back gracefully to built-in pure-Python DOCX generator when Pandoc is not installed).
    """
    if not project_dir.is_dir():
        raise ValueError(f"项目目录不存在: {project_dir}")
    main_path = (project_dir / main_file).resolve()
    if not main_path.is_file():
        raise ValueError(f"主文件不存在: {main_file}")

    export_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", (project_name or "paper")).strip("_") or "paper"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    docx_name = f"{slug}_{stamp}.docx"
    docx_path = export_dir / docx_name

    pandoc = detect_pandoc_bin()
    if pandoc:
        cmd = [
            pandoc,
            str(main_path.name),
            "-o",
            str(docx_path),
            "--from=latex",
            "--to=docx",
            f"--resource-path={project_dir}",
        ]
        bibs = sorted(project_dir.glob("*.bib"))
        if bibs:
            cmd.extend(["--citeproc", f"--bibliography={bibs[0].name}"])

        extra_kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if sys.platform == "win32" else {}
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(project_dir),
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                **extra_kw,
            )
            if proc.returncode == 0 and docx_path.is_file() and docx_path.stat().st_size > 0:
                return {
                    "ok": True,
                    "backend": "pandoc",
                    "native_math": True,
                    "docx_path": str(docx_path),
                    "filename": docx_name,
                    "download_url": f"/api/exports/{docx_name}",
                    "size_bytes": docx_path.stat().st_size,
                    "message": "已通过 Pandoc 导出 Word（.docx），数学公式已转为 Word 原生可编辑公式（OMML）。",
                }
        except (subprocess.TimeoutExpired, OSError):
            pass

    raw_tex = main_path.read_text(encoding="utf-8", errors="replace")
    blocks = _latex_to_docx_blocks(raw_tex)
    _write_minimal_docx(docx_path, blocks)
    install_hint = "brew install pandoc" if sys.platform == "darwin" else "winget install JohnMacFarlane.Pandoc"
    return {
        "ok": True,
        "backend": "builtin-fallback",
        "native_math": False,
        "docx_path": str(docx_path),
        "filename": docx_name,
        "download_url": f"/api/exports/{docx_name}",
        "size_bytes": docx_path.stat().st_size if docx_path.exists() else 0,
        "message": f"已使用内置兼容模式导出 Word（.docx）。如需将所有公式转为 Word 原生可编辑公式，请安装 Pandoc（{install_hint}）后重导即可自动升级。",
    }
