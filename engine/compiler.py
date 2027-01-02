"""Multi-Engine TeX Compilation Orchestrator, Log Parser & PDF Page Renderer.

Supports real top-conference/journal/university templates (IEEEtran, acmart, ctexart,
thesis .cls/.sty + .bib + figures) via XeLaTeX / pdfLaTeX / LuaLaTeX / Tectonic.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .packages import analyze_packages, inject_missing_packages
from .parser import parse_latex
from .synctex import build_line_map_diff, compose_line_maps, save_syncmap


def _no_window_kwargs() -> Dict[str, object]:
    """Prevent console windows from flashing on Windows when spawning TeX/Git/GS helpers."""
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def discover_bundled_bin_dirs() -> List[str]:
    """Return existing bundled helper binary directories (e.g. bundled tectonic.exe / tectonic)."""
    raw: List[str] = []
    env_bin = os.environ.get("HACHIMITEX_BUNDLED_BIN_DIR", "").strip()
    if env_bin:
        raw.append(env_bin)
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            raw.append(str(Path(meipass) / "bin"))
        raw.append(str(Path(sys.executable).resolve().parent / "bin"))
    repo_root = Path(__file__).resolve().parent.parent
    raw.append(str(repo_root / "bin"))
    raw.append(str(repo_root / "desktop" / "bin"))
    raw.append(str(repo_root.parent / "bin"))

    seen = set()
    existing: List[str] = []
    for p in raw:
        if p and p not in seen and os.path.isdir(p):
            seen.add(p)
            existing.append(p)
    return existing


def discover_tex_paths() -> List[str]:
    """Return existing TeX / Ghostscript / Poppler / bundled bin directories for macOS, Windows, and Linux."""
    candidates: List[str] = []
    if sys.platform == "win32":
        # TeX Live on Windows (newest year first)
        for root_drive in ("C:", "D:"):
            tl_root = Path(f"{root_drive}\\texlive")
            if tl_root.is_dir():
                try:
                    for yr_dir in sorted(tl_root.iterdir(), reverse=True):
                        for sub in ("bin\\windows", "bin\\win32"):
                            p = yr_dir / sub
                            if p.is_dir():
                                candidates.append(str(p))
                except OSError:
                    pass
        # MiKTeX standard user & system locations
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        user_home = str(Path.home())
        candidates.extend(
            [
                os.path.join(local_app, "Programs", "MiKTeX", "miktex", "bin", "x64") if local_app else "",
                os.path.join(prog_files, "MiKTeX", "miktex", "bin", "x64"),
                os.path.join(prog_files, "MiKTeX 2.9", "miktex", "bin", "x64"),
                os.path.join(prog_x86, "MiKTeX 2.9", "miktex", "bin"),
                os.path.join(user_home, "scoop", "shims"),
                os.path.join(user_home, ".cargo", "bin"),
                r"C:\ProgramData\chocolatey\bin",
            ]
        )
        # Standalone Ghostscript on Windows
        gs_base = Path(prog_files) / "gs"
        if gs_base.is_dir():
            try:
                for ver_dir in sorted(gs_base.iterdir(), reverse=True):
                    b = ver_dir / "bin"
                    if b.is_dir():
                        candidates.append(str(b))
            except OSError:
                pass
    else:
        candidates.append("/Library/TeX/texbin")
        tl_unix = Path("/usr/local/texlive")
        if tl_unix.is_dir():
            try:
                for yr_dir in sorted(tl_unix.iterdir(), reverse=True):
                    bin_dir = yr_dir / "bin"
                    if bin_dir.is_dir():
                        for arch_dir in sorted(bin_dir.iterdir()):
                            if arch_dir.is_dir():
                                candidates.append(str(arch_dir))
            except OSError:
                pass
        candidates.extend(["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"])

    # Append bundled helper binaries LAST so full system TeX Live / MiKTeX / MacTeX
    # always take precedence while bundled Tectonic works zero-setup out of the box.
    candidates.extend(discover_bundled_bin_dirs())

    seen = set()
    existing: List[str] = []
    for p in candidates:
        if p and p not in seen and os.path.isdir(p):
            seen.add(p)
            existing.append(p)
    return existing


def _build_env() -> Dict[str, str]:
    env = os.environ.copy()
    cur_path = env.get("PATH", "")
    parts = discover_tex_paths()
    if cur_path:
        parts.append(cur_path)
    env["PATH"] = os.pathsep.join(parts)
    # Prevent TeX from wrapping long error lines at 79 chars so log parsing is clean
    env["max_print_line"] = "1000"
    env["error_line"] = "254"
    env["half_error_line"] = "238"
    return env


def detect_engines() -> Dict[str, Optional[str]]:
    """Find installed TeX engines, citation processors, SyncTeX, Git, bundled Tectonic & PDF rasterizers."""
    env = _build_env()
    path = env["PATH"]
    names = ["tectonic", "xelatex", "pdflatex", "lualatex", "bibtex", "biber", "latexmk", "synctex", "git"]
    out: Dict[str, Optional[str]] = {name: shutil.which(name, path=path) for name in names}

    # Explicitly track whether bundled Tectonic is present inside app resources
    bundled_tectonic: Optional[str] = None
    bundled_dirs = discover_bundled_bin_dirs()
    if bundled_dirs:
        bundled_tectonic = shutil.which("tectonic", path=os.pathsep.join(bundled_dirs))
    out["tectonic_bundled"] = bundled_tectonic
    out["synctex_builtin"] = "python"

    # Check cross-platform PDF page rasterizer availability (Poppler / Ghostscript / MiKTeX mgs / PyMuPDF)
    gs_candidates = ["gswin64c", "gswin32c", "mgs", "rungs", "gs"] if sys.platform == "win32" else ["gs", "rungs"]
    raster = shutil.which("pdftoppm", path=path)
    if not raster:
        for cand in gs_candidates:
            found = shutil.which(cand, path=path)
            if found:
                raster = found
                break
    if not raster and importlib.util.find_spec("fitz") is not None:
        raster = "pymupdf"
    out["pdf_raster"] = raster
    return out


@dataclass
class TeXLogDiagnostic:
    severity: str  # 'error', 'warning'
    line: Optional[int]
    raw_message: str
    friendly_message: str
    suggestion: str


def parse_tex_log(log_text: str) -> List[TeXLogDiagnostic]:
    """Convert cryptic TeX .log output into human-readable Chinese diagnostics."""
    diags: List[TeXLogDiagnostic] = []
    lines = log_text.splitlines()
    n = len(lines)
    i = 0
    seen = set()

    while i < n:
        ln_str = lines[i]
        # Format 1: -file-line-error -> "./main.tex:42: Undefined control sequence."
        m_fle = re.match(r"^(?:\./)?([^:\n]+\.(?:tex|sty|cls)):(\d+):\s*(.+)$", ln_str)
        if m_fle:
            line_num = int(m_fle.group(2))
            raw_msg = m_fle.group(3).strip()
            context_snippet = ""
            for j in range(i + 1, min(i + 6, n)):
                m_line = re.match(r"^l\.(\d+)\s*(.*)$", lines[j])
                if m_line:
                    context_snippet = m_line.group(2).strip()
                    break
            friendly, suggestion = _translate_tex_error(raw_msg, context_snippet)
            key = (line_num, raw_msg)
            if key not in seen:
                seen.add(key)
                diags.append(
                    TeXLogDiagnostic(
                        severity="error",
                        line=line_num,
                        raw_message=f"{raw_msg}" + (f" ({context_snippet})" if context_snippet else ""),
                        friendly_message=friendly,
                        suggestion=suggestion,
                    )
                )
        # Format 2: Standard TeX error starts with "! "
        elif ln_str.startswith("! "):
            raw_msg = ln_str[2:].strip()
            line_num: Optional[int] = None
            context_snippet = ""
            # Scan ahead up to 8 lines for `l.<num>`
            for j in range(i + 1, min(i + 10, n)):
                m_line = re.match(r"^l\.(\d+)\s*(.*)$", lines[j])
                if m_line:
                    line_num = int(m_line.group(1))
                    context_snippet = m_line.group(2).strip()
                    break
            friendly, suggestion = _translate_tex_error(raw_msg, context_snippet)
            key = (line_num, raw_msg)
            if key not in seen:
                seen.add(key)
                diags.append(
                    TeXLogDiagnostic(
                        severity="error",
                        line=line_num,
                        raw_message=f"{raw_msg}" + (f" ({context_snippet})" if context_snippet else ""),
                        friendly_message=friendly,
                        suggestion=suggestion,
                    )
                )
        elif "LaTeX Warning:" in ln_str:
            m_warn = re.search(r"LaTeX Warning:\s*(.+)", ln_str)
            if m_warn:
                w_msg = m_warn.group(1).strip()
                m_l = re.search(r"on input line (\d+)", w_msg)
                lnum = int(m_l.group(1)) if m_l else None
                # Filter noisy benign rerun warnings
                if "Rerun to get" not in w_msg and "Label(s) may have changed" not in w_msg:
                    friendly, suggestion = _translate_tex_warning(w_msg)
                    key = (lnum, w_msg)
                    if key not in seen:
                        seen.add(key)
                        diags.append(
                            TeXLogDiagnostic(
                                severity="warning",
                                line=lnum,
                                raw_message=w_msg,
                                friendly_message=friendly,
                                suggestion=suggestion,
                            )
                        )
        i += 1
    return diags


def _translate_tex_error(raw: str, ctx: str) -> Tuple[str, str]:
    low = raw.lower()
    if "undefined control sequence" in low:
        cmd = ctx.split()[-1] if ctx else ""
        return (
            f"未定义的命令 `{cmd}`" if cmd else "使用了未定义的 LaTeX 命令",
            "通常是缺少对应宏包（如 amsmath / booktabs / graphicx）或命令拼写错误；可开启「自动补全宏包」。",
        )
    if "missing $ inserted" in low:
        return (
            "数学模式缺失（`Missing $ inserted`）",
            "检查该行是否直接在正文中写了 `_`、`^` 或数学符号，或公式环境中多了一个空行。",
        )
    if "extra alignment tab" in low:
        return (
            "表格列数超出定义（`Extra alignment tab`）",
            "该行 `&` 数量超过 tabular 列定义，或上一行末尾漏写了换行符 `\\\\`。",
        )
    m_env = re.search(r"Environment (\S+) undefined", raw)
    if m_env:
        return (
            f"未定义的环境 `\\begin{{{m_env.group(1)}}}`",
            f"缺少提供 `{m_env.group(1)}` 环境的宏包（如 amsmath / tikz / listings），或环境名拼写错误。",
        )
    m_file = re.search(r"File `([^']+)' not found", raw)
    if m_file:
        return (
            f"找不到文件 `{m_file.group(1)}`",
            "如果是 `.sty`/`.cls` 请确认宏包已安装或已拷贝至项目目录；如果是图片请检查路径。",
        )
    if "runaway argument" in low or "file ended while scanning" in low:
        return (
            "括号或环境未闭合导致扫描越界",
            "请检查上文是否遗漏了闭合花括号 `}` 或 `\\end{...}`。",
        )
    if "package inputenc error" in low or "unicode character" in low:
        return (
            "字符编码不兼容（常见于 pdfLaTeX 编译中文）",
            "请将编译引擎切换为 `XeLaTeX` 并加载 `ctex` 宏包。",
        )
    return (
        f"TeX 编译错误：{raw}",
        "点击「AI 深度诊断」获取结合源码上下文的中文解释与修复建议。",
    )


def _translate_tex_warning(w_msg: str) -> Tuple[str, str]:
    m_ref = re.search(r"Reference `([^']+)' on page", w_msg)
    if m_ref:
        return (
            f"交叉引用 `{m_ref.group(1)}` 未定义（PDF 中将显示为 `??`）",
            f"确认文档中存在 `\\label{{{m_ref.group(1)}}}`。",
        )
    m_cite = re.search(r"Citation `([^']+)' on page", w_msg)
    if m_cite:
        return (
            f"文献引用 `{m_cite.group(1)}` 未找到",
            "检查 `.bib` 文件中是否包含该引用键，并确保已配置 `\\bibliography{...}`。",
        )
    if "float too large" in w_msg.lower():
        return ("图表浮动体超出页面高度", "适当缩小图片宽度（如 width=0.8\\linewidth）或调整表格字体大小。")
    return (f"编译警告：{w_msg}", "一般不影响 PDF 输出，可按需调整版面。")


def _prepare_build_dir(project_dir: Path, build_dir: Path, main_filename: str, tex_content: str) -> Path:
    """Create isolated build directory with symlinks to project assets (.cls, .sty, .bib, figures)."""
    build_dir.mkdir(parents=True, exist_ok=True)
    if project_dir.exists():
        for item in project_dir.iterdir():
            if item.name.startswith(".") or item.name in {"_build", "__pycache__", main_filename}:
                continue
            dst = build_dir / item.name
            if dst.exists() or dst.is_symlink():
                if dst.is_symlink() or dst.is_file():
                    dst.unlink()
                else:
                    shutil.rmtree(dst)
            try:
                dst.symlink_to(item.resolve())
            except OSError:
                if item.is_dir():
                    shutil.copytree(item, dst)
                else:
                    shutil.copy2(item, dst)
    main_path = build_dir / main_filename
    main_path.write_text(tex_content, encoding="utf-8")
    return main_path


def _read_png_dimensions(png_path: Path) -> Tuple[int, int]:
    """Read (width, height) in pixels directly from PNG IHDR header without Pillow."""
    try:
        with png_path.open("rb") as fh:
            hdr = fh.read(24)
        if len(hdr) >= 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", hdr[16:24])
            return int(w), int(h)
    except OSError:
        pass
    return 1224, 1584


def _build_pages_meta_from_pngs(png_files: List[Path], scale: float, renderer: str) -> Dict[str, object]:
    pages_meta = []
    for idx, p in enumerate(png_files, 1):
        w, h = _read_png_dimensions(p)
        pages_meta.append(
            {
                "page": idx,
                "file": p.name,
                "width": w,
                "height": h,
                "pt_width": round(w / scale, 2),
                "pt_height": round(h / scale, 2),
                "scale": scale,
            }
        )
    return {
        "page_count": len(pages_meta),
        "pages": pages_meta,
        "renderer": renderer,
    }


def render_pdf_pages(
    pdf_path: Path,
    out_dir: Path,
    pdfrender_bin: Optional[Path] = None,
    scale: float = 2.0,
) -> Dict[str, object]:
    """Cross-platform PDF -> high-DPI PNG renderer with exact PDF point dimensions.

    Tier 1: Native macOS PDFKit (`pdfrender`)
    Tier 2: PyMuPDF (`fitz`) if installed
    Tier 3: Poppler (`pdftoppm`)
    Tier 4: Ghostscript (`gswin64c` / `gswin32c` / `mgs` MiKTeX / `rungs` TeX Live / `gs`)
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    for old_png in out_dir.glob("page_*.png"):
        try:
            old_png.unlink()
        except OSError:
            pass

    nw = _no_window_kwargs()
    errors: List[str] = []

    # 1. Native macOS PDFKit helper
    if pdfrender_bin and pdfrender_bin.exists():
        try:
            proc = subprocess.run(
                [str(pdfrender_bin), str(pdf_path), str(out_dir), str(scale)],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                **nw,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                for line in reversed(proc.stdout.strip().splitlines()):
                    line = line.strip()
                    if line.startswith("{"):
                        try:
                            parsed = json.loads(line)
                            if parsed.get("pages"):
                                return parsed
                        except json.JSONDecodeError:
                            pass
                errors.append("pdfrender 返回为空")
            else:
                err_msg = (proc.stderr or "").strip().splitlines()
                errors.append(f"pdfrender rc={proc.returncode}" + (f": {err_msg[-1]}" if err_msg else ""))
        except subprocess.TimeoutExpired:
            errors.append("pdfrender 渲染超时 (90s)")
        except OSError as exc:
            errors.append(f"pdfrender 启动失败: {exc}")

    # 2. Optional PyMuPDF (fitz) — fast cross-platform wheel on Windows/Mac/Linux
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(pdf_path))
        mat = fitz.Matrix(scale, scale)
        pages_meta = []
        for idx, page in enumerate(doc, 1):
            pix = page.get_pixmap(matrix=mat, alpha=False)
            fname = f"page_{idx}.png"
            pix.save(str(out_dir / fname))
            pages_meta.append(
                {
                    "page": idx,
                    "file": fname,
                    "width": pix.width,
                    "height": pix.height,
                    "pt_width": round(float(page.rect.width), 2),
                    "pt_height": round(float(page.rect.height), 2),
                    "scale": scale,
                }
            )
        doc.close()
        if pages_meta:
            return {"page_count": len(pages_meta), "pages": pages_meta, "renderer": "pymupdf"}
    except Exception:
        pass

    env = _build_env()
    dpi = int(round(72 * scale))  # 144 dpi for exact scale=2.0 vs 72 dpi Big Points

    # 3. Poppler pdftoppm (widely available on Windows/Linux/macOS)
    pdftoppm = shutil.which("pdftoppm", path=env["PATH"])
    if pdftoppm:
        prefix = str(out_dir / "ppm")
        try:
            proc = subprocess.run(
                [pdftoppm, "-png", "-r", str(dpi), str(pdf_path), prefix],
                env=env,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                **nw,
            )
            if proc.returncode == 0:
                raw_pngs = sorted(
                    out_dir.glob("ppm-*.png"),
                    key=lambda p: int(re.search(r"(\d+)$", p.stem).group(1)),
                )
                renamed: List[Path] = []
                for idx, src_p in enumerate(raw_pngs, 1):
                    dst_p = out_dir / f"page_{idx}.png"
                    src_p.replace(dst_p)
                    renamed.append(dst_p)
                if renamed:
                    return _build_pages_meta_from_pngs(renamed, scale, "pdftoppm")
            else:
                errors.append(f"pdftoppm rc={proc.returncode}")
        except (subprocess.TimeoutExpired, OSError) as exc:
            errors.append(f"pdftoppm 失败: {exc}")

    # 4. Ghostscript (including MiKTeX's bundled `mgs` and TeX Live's bundled `rungs` on Windows!)
    gs_names = ["gswin64c", "gswin32c", "mgs", "rungs", "gs"] if sys.platform == "win32" else ["gs", "rungs"]
    gs_bin = None
    for name in gs_names:
        found = shutil.which(name, path=env["PATH"])
        if found:
            gs_bin = found
            break
    if gs_bin:
        pattern = str(out_dir / "page_%d.png")
        try:
            proc = subprocess.run(
                [
                    gs_bin,
                    "-dNOPAUSE",
                    "-dBATCH",
                    "-dSAFER",
                    "-sDEVICE=png16m",
                    f"-r{dpi}",
                    "-dTextAlphaBits=4",
                    "-dGraphicsAlphaBits=4",
                    f"-sOutputFile={pattern}",
                    str(pdf_path),
                ],
                env=env,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                **nw,
            )
            if proc.returncode == 0:
                pages = sorted(
                    out_dir.glob("page_*.png"),
                    key=lambda p: int(re.search(r"(\d+)", p.stem).group(1)),
                )
                if pages:
                    return _build_pages_meta_from_pngs(pages, scale, f"ghostscript:{Path(gs_bin).stem}")
            else:
                errors.append(f"gs rc={proc.returncode}")
        except (subprocess.TimeoutExpired, OSError) as exc:
            errors.append(f"gs 失败: {exc}")

    return {
        "page_count": 0,
        "pages": [],
        "renderer": "native-pdf-only",
        "error": "; ".join(errors) if errors else "未检测到可用的 PDF 分页渲染后端",
    }


def compile_tex(
    source: str,
    project_dir: Path,
    build_root: Path,
    main_filename: str = "main.tex",
    engine_pref: str = "auto",  # 'auto', 'xelatex', 'pdflatex', 'lualatex', 'tectonic'
    auto_inject_packages: bool = True,
    variant: str = "source",
    pdfrender_bin: Optional[Path] = None,
    upstream_line_map: Optional[Tuple[List[int], List[int]]] = None,
    progress_cb: Optional[Callable[[Dict[str, object]], None]] = None,
) -> Dict[str, object]:
    """Compile a LaTeX document with automatic package injection, multi-pass bib/ref convergence,
    friendly log parsing, live Tectonic package-download progress, and native PDFKit page rendering.
    """
    t0 = time.time()
    downloaded_pkgs: List[str] = []

    def emit_progress(stage: str, detail: str, engine_name: str = "") -> None:
        if progress_cb is None:
            return
        try:
            progress_cb(
                {
                    "active": True,
                    "stage": stage,
                    "detail": detail,
                    "engine": engine_name,
                    "packages": downloaded_pkgs[-12:],
                    "package_count": len(downloaded_pkgs),
                    "elapsed_ms": int((time.time() - t0) * 1000),
                }
            )
        except Exception:
            pass

    engines = detect_engines()
    ast = parse_latex(source)
    pkg_info = analyze_packages(ast)

    injected_packages: List[str] = []
    effective_source = source
    if auto_inject_packages and pkg_info.missing:
        effective_source, injected_packages = inject_missing_packages(source, ast, pkg_info.missing)
        # Re-analyze engine need after injection
        ast = parse_latex(effective_source)
        pkg_info = analyze_packages(ast)

    # Select engine
    chosen = engine_pref if engine_pref != "auto" else pkg_info.recommended_engine
    if not engines.get(chosen):
        for fallback in ("xelatex", "pdflatex", "lualatex", "tectonic"):
            if engines.get(fallback):
                chosen = fallback
                break
    engine_bin = engines.get(chosen)
    if not engine_bin:
        return {
            "success": False,
            "engine": chosen,
            "missing_tex": True,
            "error": "本机未检测到任何 TeX 编译器（请安装 MiKTeX / MacTeX，或使用内置 Tectonic 版安装包）。",
            "diagnostics": [],
            "injected_packages": injected_packages,
            "elapsed_ms": int((time.time() - t0) * 1000),
        }

    # Build hash for clean artifact folder
    src_hash = hashlib.sha256(f"{chosen}:{effective_source}".encode("utf-8")).hexdigest()[:12]
    build_dir = build_root / f"{variant}_{src_hash}"
    main_path = _prepare_build_dir(project_dir, build_dir, main_filename, effective_source)
    stem = main_path.stem
    pdf_path = build_dir / f"{stem}.pdf"
    log_path = build_dir / f"{stem}.log"
    env = _build_env()

    passes = 0
    bib_ran = False
    stdout_all: List[str] = []
    tectonic_stderr = ""
    dl_re = re.compile(r"(?:downloading|fetching)\s+([A-Za-z0-9_.\-]+)", re.IGNORECASE)

    def run_pass() -> subprocess.CompletedProcess:
        nonlocal passes, tectonic_stderr
        passes += 1
        if chosen == "tectonic":
            cmd = [engine_bin, "--synctex", "--keep-logs", "--keep-intermediates", main_path.name]
            pass_timeout = 240
            emit_progress("compiling", "正在启动 Tectonic 编译引擎…", chosen)
            timed_out = False
            lines_buf: List[str] = []
            proc_p = subprocess.Popen(
                cmd,
                cwd=str(build_dir),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding="utf-8",
                errors="replace",
                **_no_window_kwargs(),
            )

            def _kill_on_timeout() -> None:
                nonlocal timed_out
                timed_out = True
                try:
                    proc_p.kill()
                except OSError:
                    pass

            timer = threading.Timer(pass_timeout, _kill_on_timeout)
            timer.daemon = True
            timer.start()
            try:
                assert proc_p.stdout is not None
                for raw_ln in proc_p.stdout:
                    ln = raw_ln.rstrip("\r\n")
                    lines_buf.append(ln)
                    low = ln.lower()
                    m_dl = dl_re.search(ln)
                    if m_dl:
                        pkg_name = m_dl.group(1)
                        if pkg_name not in downloaded_pkgs:
                            downloaded_pkgs.append(pkg_name)
                        emit_progress(
                            "downloading",
                            f"Tectonic 首次按需下载宏包 {pkg_name}（已缓存 {len(downloaded_pkgs)} 项）…",
                            chosen,
                        )
                    elif "running tex" in low:
                        emit_progress("compiling", "Tectonic 正在编译 TeX 源码…", chosen)
                    elif "running bibtex" in low or "running biber" in low:
                        emit_progress("bibtex", "Tectonic 正在处理参考文献…", chosen)
                    elif "rerunning tex" in low:
                        emit_progress("compiling", "Tectonic 正在二次收敛交叉引用…", chosen)
                    elif "writing " in low and ".pdf" in low:
                        emit_progress("writing", "正在写入 PDF 与 SyncTeX 索引…", chosen)
                rc = proc_p.wait()
            finally:
                timer.cancel()

            combined = "\n".join(lines_buf)
            tectonic_stderr = combined
            if timed_out:
                raise subprocess.TimeoutExpired(cmd, pass_timeout, output=combined)
            stdout_all.append(f"=== Pass {passes} ({chosen}) ===\n" + combined[-4000:])
            return subprocess.CompletedProcess(cmd, rc, stdout=combined, stderr=combined)

        emit_progress(
            "compiling",
            f"正在进行第 {passes} 趟 {chosen} 编译…",
            chosen,
        )
        cmd = [
            engine_bin,
            "-synctex=1",
            "-interaction=nonstopmode",
            "-file-line-error",
            main_path.name,
        ]
        pass_timeout = 60
        proc = subprocess.run(
            cmd,
            cwd=str(build_dir),
            env=env,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=pass_timeout,
            **_no_window_kwargs(),
        )
        combined = proc.stdout or ""
        if proc.stderr:
            combined = (combined + "\n" + proc.stderr).strip()
        stdout_all.append(f"=== Pass {passes} ({chosen}) ===\n" + combined[-4000:])
        return proc

    try:
        proc1 = run_pass()
        fallback_out = ((proc1.stdout or "") + "\n" + (proc1.stderr or "")).strip()
        log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else fallback_out

        # Auto-run bibtex or biber if needed (when not using tectonic which handles it natively)
        if chosen != "tectonic":
            aux_path = build_dir / f"{stem}.aux"
            bcf_path = build_dir / f"{stem}.bcf"
            if bcf_path.exists() and engines.get("biber"):
                emit_progress("bibtex", "正在运行 Biber 处理参考文献…", chosen)
                b_proc = subprocess.run(
                    [engines["biber"], stem],
                    cwd=str(build_dir),
                    env=env,
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                    **_no_window_kwargs(),
                )
                stdout_all.append("=== Biber ===\n" + (b_proc.stdout or "")[-2000:])
                bib_ran = True
            elif aux_path.exists() and engines.get("bibtex"):
                aux_text = aux_path.read_text(encoding="utf-8", errors="replace")
                if "\\bibdata{" in aux_text and "\\citation{" in aux_text:
                    emit_progress("bibtex", "正在运行 BibTeX 生成参考文献…", chosen)
                    b_proc = subprocess.run(
                        [engines["bibtex"], stem],
                        cwd=str(build_dir),
                        env=env,
                        capture_output=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=30,
                        **_no_window_kwargs(),
                    )
                    stdout_all.append("=== BibTeX ===\n" + (b_proc.stdout or "")[-2000:])
                    bib_ran = True

            # Determine if a 2nd/3rd pass is needed for references/TOC/citations
            needs_rerun = (
                bib_ran
                or "Rerun to get cross-references right" in log_text
                or "Label(s) may have changed" in log_text
                or "There were undefined references" in log_text
            )
            if needs_rerun and pdf_path.exists():
                proc2 = run_pass()
                log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else (proc2.stdout or "")
                if bib_ran or "Rerun to get cross-references right" in log_text:
                    proc3 = run_pass()
                    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else (proc3.stdout or "")

    except subprocess.TimeoutExpired:
        timeout_hint = (
            "内置 Tectonic 首次下载宏包超时（240s），请检查网络或安装本机 MiKTeX / MacTeX。"
            if chosen == "tectonic"
            else "编译超时（60s），可能存在宏展开死循环。"
        )
        return {
            "success": False,
            "engine": chosen,
            "error": timeout_hint,
            "diagnostics": [],
            "injected_packages": injected_packages,
            "elapsed_ms": int((time.time() - t0) * 1000),
        }

    log_diags = parse_tex_log(log_text)
    has_pdf = pdf_path.exists() and pdf_path.stat().st_size > 0
    if not has_pdf and chosen == "tectonic" and not log_diags and tectonic_stderr.strip():
        low_err = tectonic_stderr.lower()
        if any(k in low_err for k in ("network", "dns", "connect", "timed out", "ssl", "certificate", "download", "bundle")):
            log_diags.append(
                TeXLogDiagnostic(
                    severity="error",
                    line=None,
                    raw_message=tectonic_stderr.strip().splitlines()[-1][:220],
                    friendly_message="内置 Tectonic 首次编译需联网按需下载 TeX 宏包，当前网络访问受限。",
                    suggestion="请保持联网后重试，或在「帮助 → TeX 引擎」中安装本地完整版 MiKTeX / MacTeX。",
                )
            )
        else:
            log_diags.append(
                TeXLogDiagnostic(
                    severity="error",
                    line=None,
                    raw_message=tectonic_stderr.strip().splitlines()[-1][:220],
                    friendly_message="内置 Tectonic 编译未通过，请展开下方编译日志查看详情。",
                    suggestion="若使用了特殊中文/高校学位模板，建议安装本机 MiKTeX 或 TeX Live 以获得完整宏包支持。",
                )
            )
    has_fatal_error = any(d.severity == "error" for d in log_diags)
    success = has_pdf and not has_fatal_error

    pages_info: Dict[str, object] = {"page_count": 0, "pages": [], "renderer": "none"}
    if has_pdf:
        emit_progress("rendering", "正在渲染高清分页预览…", chosen)
        pages_dir = build_dir / "pages"
        pages_info = render_pdf_pages(pdf_path, pages_dir, pdfrender_bin=pdfrender_bin)

    has_synctex = (
        (build_dir / f"{stem}.synctex.gz").exists()
        or (build_dir / f"{stem}.synctex").exists()
    )

    # Persist SyncTeX line map & exact PDF page dimensions for forward/inverse jumps
    pkg_line_map = build_line_map_diff(source, effective_source)
    if upstream_line_map is not None:
        orig_to_compiled, compiled_to_orig = compose_line_maps(upstream_line_map, pkg_line_map)
    else:
        orig_to_compiled, compiled_to_orig = pkg_line_map

    page_sizes: Dict[str, Dict[str, float]] = {}
    for p_meta in pages_info.get("pages", []) or []:
        if isinstance(p_meta, dict) and "page" in p_meta:
            pnum = str(p_meta["page"])
            scale_val = float(p_meta.get("scale") or 2.0)
            pt_w = float(p_meta.get("pt_width") or (float(p_meta.get("width", 1224)) / scale_val))
            pt_h = float(p_meta.get("pt_height") or (float(p_meta.get("height", 1584)) / scale_val))
            page_sizes[pnum] = {"pt_width": pt_w, "pt_height": pt_h}

    save_syncmap(
        build_dir,
        {
            "project_dir": str(project_dir.resolve()),
            "main_file": main_filename,
            "variant": variant,
            "orig_to_compiled": orig_to_compiled,
            "compiled_to_orig": compiled_to_orig,
            "page_sizes": page_sizes,
        },
    )

    return {
        "success": success,
        "has_pdf": has_pdf,
        "has_synctex": has_synctex,
        "engine": chosen,
        "passes": passes,
        "bib_ran": bib_ran,
        "build_id": build_dir.name,
        "pdf_path": str(pdf_path) if has_pdf else None,
        "pages": pages_info,
        "injected_packages": injected_packages,
        "diagnostics": [asdict(d) for d in log_diags],
        "raw_log": "\n".join(stdout_all)[-8000:],
        "elapsed_ms": int((time.time() - t0) * 1000),
    }
