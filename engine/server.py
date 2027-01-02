"""Local Multi-Threaded HTTP API Server for Hachimitex Desktop App."""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import html
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from .agent import (
    apply_patch_to_text,
    extract_project_custom_macros,
    run_inline_edit,
    stream_agent_turn,
    stream_autofix_loop,
    stream_inline_edit,
)
from .beamer_tools import extract_beamer_frame_at_line, is_beamer_document
from .bibtex import (
    add_bibtex_entry_to_project,
    list_project_bib_entries,
    search_papers,
    wire_bibliography_in_tex,
)
from .bilingual import (
    TranslationCache,
    translate_latex_document,
    translate_single_paragraph,
)
from .collab import (
    abort_merge,
    accept_invitation_and_open,
    check_remote_updates,
    collab_pull_smart,
    get_merge_conflicts,
    get_project_collab_info,
    resolve_merge_conflicts,
    share_project_as_collab_repo,
)
from .compiler import compile_tex, detect_engines
from .diff_tools import compute_visual_diff, generate_latexdiff_tex
from .exporter import detect_pandoc_bin, export_submission_zip, export_word_docx
from .github_sync import (
    GITHUB_API_BASE,
    GITHUB_OAUTH_BASE,
    GitHubClient,
    build_web_oauth_authorize_url,
    exchange_web_oauth_code,
    poll_device_flow,
    read_gh_cli_token,
    start_device_flow,
)
from .health_check import run_paper_health_check
from .journal_convert import JOURNAL_TARGETS, convert_journal_format
from .linter import lint_latex
from .llm import LLMClient, LLMConfig
from .math_tools import (
    build_theorem_dependency_graph,
    run_project_math_rename,
    scan_project_math_index,
)
from .packages import analyze_packages, inject_missing_packages
from .parser import parse_latex
from .pdf_search import search_pdf_text
from .sync import WorkspaceStore
from .synctex import forward_sync, inverse_sync
from .templates import LEGACY_DEMO_TEMPLATE_IDS, STARTER_TEMPLATE_IDS, TEMPLATES
from .updater import check_for_updates, download_and_apply_hot_update
from .version import APP_VERSION
from .zotero import detect_zotero_sources, read_external_bib_file, read_zotero_sqlite


class AppContext:
    def __init__(
        self,
        app_root: Path,
        data_dir: Path,
        pdfrender_bin: Optional[Path] = None,
        seed_demos: bool = False,
    ) -> None:
        self.app_root = app_root
        self.ui_dir = app_root / "ui"
        self.data_dir = data_dir
        self.build_root = data_dir / "builds"
        self.build_root.mkdir(parents=True, exist_ok=True)
        self.export_root = data_dir / "exports"
        self.export_root.mkdir(parents=True, exist_ok=True)
        self.pdfrender_bin = pdfrender_bin
        self.store = WorkspaceStore(data_dir)
        self.trans_cache = TranslationCache(data_dir / "hachimitex.db")
        self.server_port: int = 0
        self.last_activity: float = time.time()
        self.has_client_connected: bool = False
        self.window_closed_at: Optional[float] = None
        self.relaunch_callback: Optional[object] = None
        self._oauth_lock = threading.Lock()
        self.pending_web_oauth: Dict[str, Dict[str, object]] = {}
        self._compile_lock = threading.Lock()
        self.compile_progress: Dict[str, Dict[str, object]] = {}
        if seed_demos:
            self._bootstrap_templates(LEGACY_DEMO_TEMPLATE_IDS)
        else:
            if STARTER_TEMPLATE_IDS:
                self._bootstrap_templates(STARTER_TEMPLATE_IDS)
            self._cleanup_untouched_legacy_demos()

    def _bootstrap_templates(self, template_ids: Tuple[str, ...]) -> None:
        """Optionally seed starter demo projects (used only when explicitly requested)."""
        existing = {p["id"] for p in self.store.list_projects()}
        for tpl_id in reversed(template_ids):
            if tpl_id in existing or tpl_id not in TEMPLATES:
                continue
            tpl = TEMPLATES[tpl_id]
            pdir = self.store.projects_dir / tpl_id
            pdir.mkdir(parents=True, exist_ok=True)
            for fname, content in tpl["files"].items():
                fp = pdir / fname
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(str(content), encoding="utf-8")
            self.store.register_project(
                project_id=tpl_id,
                name=str(tpl["name"]),
                path=pdir,
                main_file=str(tpl["main_file"]),
                template_id=tpl_id,
            )

    def _cleanup_untouched_legacy_demos(self) -> None:
        """One-time migration: remove unmodified auto-seeded legacy demo projects so upgraded users
        get the same clean Overleaf-style workspace while preserving any project the user edited or synced.
        """
        if self.store.get_setting("cleaned_legacy_demos_v1"):
            return
        managed_root = self.store.projects_dir.resolve()
        for pid in LEGACY_DEMO_TEMPLATE_IDS:
            proj = self.store.get_project(pid)
            if not proj:
                continue
            pdir = Path(str(proj["path"])).resolve()
            if managed_root not in pdir.parents:
                continue
            if (pdir / ".git").exists():
                continue
            if self.store.list_snapshots(pid) or self.store.list_comments(pid):
                continue
            tpl = TEMPLATES.get(pid)
            if not tpl:
                continue
            expected_files = tpl.get("files") or {}
            # Check that the user never edited or added custom files to this demo project
            untouched = True
            if pdir.exists():
                actual_files = {
                    str(p.relative_to(pdir)).replace("\\", "/"): p
                    for p in pdir.rglob("*")
                    if p.is_file() and not any(part.startswith(".") or part == "_build" for part in p.relative_to(pdir).parts)
                }
                if set(actual_files.keys()) != set(expected_files.keys()):
                    untouched = False
                else:
                    for rel, fp in actual_files.items():
                        try:
                            if fp.read_text(encoding="utf-8") != str(expected_files[rel]):
                                untouched = False
                                break
                        except OSError:
                            untouched = False
                            break
            if untouched:
                try:
                    self.store.delete_project(pid, delete_files=True)
                except Exception:
                    pass
        self.store.set_setting("cleaned_legacy_demos_v1", True)

    def list_all_templates(self) -> list:
        """Return built-in templates followed by user-imported custom templates."""
        items = [
            {
                "id": t["id"],
                "name": t["name"],
                "category": t.get("category", "论文模板"),
                "badge": t.get("badge", ""),
                "preview_kind": t.get("preview_kind", "single_col"),
                "description": t["description"],
                "is_custom": False,
            }
            for t in TEMPLATES.values()
        ]
        for ct in self.store.list_custom_templates():
            items.append(
                {
                    "id": ct["id"],
                    "name": ct["name"],
                    "category": ct.get("category", "我的模板"),
                    "badge": ct.get("badge", "自定义模板"),
                    "preview_kind": ct.get("preview_kind", "single_col"),
                    "description": ct.get("description", ""),
                    "is_custom": True,
                }
            )
        return items

    def llm_config(self) -> LLMConfig:
        s = self.store.resolve_llm_secret()
        return LLMConfig(
            provider=str(s.get("provider", "demo")),
            api_key=str(s.get("api_key", "")),
            base_url=str(s.get("base_url", "")),
            model=str(s.get("model", "")),
            temperature=float(s.get("temperature", 0.2)),
        )


def _read_text_smart(fp: Path) -> str:
    """Read LaTeX/BibTeX text supporting UTF-8, GB18030 (legacy Chinese templates), and Latin-1."""
    raw = fp.read_bytes()
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _safe_project_file(project_dir: Path, rel_path: str) -> Path:
    resolved = (project_dir / rel_path).resolve()
    root = project_dir.resolve()
    if root not in resolved.parents and resolved != root:
        raise ValueError("非法文件路径")
    return resolved


def _list_project_files(project_dir: Path) -> list:
    out = []
    if not project_dir.exists():
        return out
    for p in sorted(project_dir.rglob("*")):
        if any(part.startswith(".") or part == "_build" for part in p.relative_to(project_dir).parts):
            continue
        if p.is_file():
            rel = str(p.relative_to(project_dir))
            out.append(
                {
                    "path": rel,
                    "name": p.name,
                    "ext": p.suffix.lower(),
                    "size": p.stat().st_size,
                    "editable": p.suffix.lower() in {".tex", ".bib", ".cls", ".sty", ".txt", ".md", ".bst"},
                }
            )
    return out


def _pick_local_folder_native(prompt: str) -> Optional[str]:
    """Open native macOS / Windows / Linux folder chooser dialog. Returns path or None if cancelled."""
    if sys.platform == "darwin":
        safe_prompt = prompt.replace('"', '\\"')
        proc = subprocess.run(
            ["osascript", "-e", f'POSIX path of (choose folder with prompt "{safe_prompt}")'],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().rstrip("/")
        return None

    if sys.platform == "win32":
        # Prefer native Windows Forms FolderBrowserDialog via PowerShell (works even without tkinter)
        safe_prompt = prompt.replace("'", "''")
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; "
            f"$dlg.Description = '{safe_prompt}'; "
            "$dlg.UseDescriptionForTitle = $true; "
            "if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { "
            "  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "  Write-Output $dlg.SelectedPath "
            "}"
        )
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except OSError:
            pass

    # Fallback: Python stdlib tkinter (Windows / Linux)
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        chosen = filedialog.askdirectory(title=prompt)
        root.destroy()
        return chosen or None
    except Exception:
        return None


def _reveal_file_in_os(file_path: Path) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(file_path)])
    elif sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(file_path.resolve())])
    else:
        opener = shutil.which("xdg-open")
        if opener:
            subprocess.Popen([opener, str(file_path.parent)])


def _safe_github_base(raw: str, default_url: str) -> str:
    """Only allow official GitHub hosts or loopback test servers to receive GitHub tokens."""
    u = (raw or "").strip().rstrip("/")
    if not u:
        return default_url
    low = u.lower()
    if low in {"https://api.github.com", "https://github.com"} or low.startswith("http://127.0.0.1:") or low.startswith("http://localhost:"):
        return u
    return default_url


def _render_oauth_callback_html(ok: bool, title: str, detail: str) -> bytes:
    """Crisp Apple-minimalist browser page shown right after GitHub OAuth redirects back to localhost."""
    safe_title = html.escape(title)
    safe_detail = html.escape(detail)
    badge_bg = "rgba(52, 199, 89, 0.14)" if ok else "rgba(255, 59, 48, 0.12)"
    badge_fg = "#248a3d" if ok else "#d70015"
    badge_txt = "授权成功" if ok else "授权未完成"
    auto_close = "<script>setTimeout(() => { try { window.close(); } catch(e) {} }, 1800);</script>" if ok else ""
    page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Hachimitex · {safe_title}</title>
<link rel="icon" type="image/png" href="/static/assets/icon.png" />
<style>
  body {{
    margin: 0; height: 100vh; display: grid; place-items: center;
    background: #f5f5f7; color: #1d1d1f;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", sans-serif;
    -webkit-font-smoothing: antialiased;
  }}
  .card {{
    width: 390px; max-width: 90vw; padding: 30px 28px; text-align: center;
    background: #ffffff; border-radius: 18px; border: 1px solid rgba(0,0,0,0.08);
    box-shadow: 0 20px 56px rgba(0,0,0,0.10);
  }}
  .logo {{
    width: 60px; height: 60px; border-radius: 15px; display: block; margin: 0 auto 14px;
    border: 1px solid rgba(0,0,0,0.08); box-shadow: 0 6px 18px rgba(0,0,0,0.08);
  }}
  .pill {{
    display: inline-block; padding: 3px 10px; border-radius: 99px; font-size: 12px; font-weight: 600;
    background: {badge_bg}; color: {badge_fg}; margin-bottom: 10px;
  }}
  h1 {{ margin: 0 0 8px; font-size: 18px; font-weight: 600; letter-spacing: -0.02em; }}
  p {{ margin: 0 0 18px; font-size: 13px; color: #515154; line-height: 1.55; }}
  button {{
    border: none; border-radius: 9px; padding: 8px 18px; font-size: 13px; font-weight: 500;
    background: #1d1d1f; color: #fff; cursor: pointer;
  }}
  button:hover {{ opacity: 0.88; }}
</style>
</head>
<body>
  <div class="card">
    <img class="logo" src="/static/assets/icon.png" alt="Hachimitex" />
    <div class="pill">{badge_txt}</div>
    <h1>{safe_title}</h1>
    <p>{safe_detail}</p>
    <button onclick="window.close()">关闭此标签页</button>
  </div>
  {auto_close}
</body>
</html>"""
    return page.encode("utf-8")


def _open_external_url(url: str) -> bool:
    u = (url or "").strip()
    if not (u.startswith("https://") or u.startswith("http://")):
        return False
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", u])
            return True
        if sys.platform == "win32":
            os.startfile(u)  # type: ignore[attr-defined]
            return True
        return bool(webbrowser.open(u))
    except OSError:
        return False


def make_handler(ctx: AppContext):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args) -> None:
            # Keep stdout quiet except errors
            pass

        def _send_json(self, status: int, data: object) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            cache: str = "no-store",
            extra_headers: Optional[Dict[str, str]] = None,
            send_body: bool = True,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            if extra_headers:
                for hk, hv in extra_headers.items():
                    self.send_header(hk, hv)
            self.end_headers()
            if send_body:
                self.wfile.write(body)

        def _send_file_range(self, data: bytes, content_type: str, send_body: bool = True) -> None:
            total = len(data)
            range_hdr = self.headers.get("Range")
            if range_hdr and range_hdr.startswith("bytes="):
                m_rng = re.match(r"bytes=(\d*)-(\d*)", range_hdr.strip())
                if m_rng:
                    start_s, end_s = m_rng.group(1), m_rng.group(2)
                    if start_s == "" and end_s:
                        suffix = int(end_s)
                        start = max(0, total - suffix)
                        end = total - 1
                    else:
                        start = int(start_s) if start_s else 0
                        end = int(end_s) if end_s else total - 1
                    if 0 <= start <= end < total:
                        chunk = data[start : end + 1]
                        self._send_bytes(
                            206,
                            chunk,
                            content_type,
                            cache="no-store",
                            extra_headers={
                                "Accept-Ranges": "bytes",
                                "Content-Range": f"bytes {start}-{end}/{total}",
                            },
                            send_body=send_body,
                        )
                        return
            self._send_bytes(
                200,
                data,
                content_type,
                cache="no-store",
                extra_headers={"Accept-Ranges": "bytes"},
                send_body=send_body,
            )

        def _read_json(self) -> Dict[str, object]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8", errors="replace"))

        def _send_sse_headers(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        def _write_sse(self, event: str, data: object) -> None:
            payload = json.dumps(data, ensure_ascii=False)
            frame = f"event: {event}\ndata: {payload}\n\n".encode("utf-8")
            self.wfile.write(frame)
            self.wfile.flush()

        def _safe_error_reply(self, exc: Exception) -> None:
            try:
                if sys.stderr is not None:
                    traceback.print_exc()
            except Exception:
                pass
            try:
                self._send_json(500, {"error": str(exc)})
            except OSError:
                self.close_connection = True

        def do_HEAD(self) -> None:
            try:
                self._handle_get(send_body=False)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True
            except Exception as exc:
                self._safe_error_reply(exc)

        def do_GET(self) -> None:
            try:
                self._handle_get(send_body=True)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True
            except Exception as exc:
                self._safe_error_reply(exc)

        def do_POST(self) -> None:
            try:
                self._handle_post()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True
            except Exception as exc:
                self._safe_error_reply(exc)

        def do_PUT(self) -> None:
            try:
                self._handle_put()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True
            except Exception as exc:
                self._safe_error_reply(exc)

        def _handle_get(self, send_body: bool = True) -> None:
            ctx.last_activity = time.time()
            ctx.has_client_connected = True
            ctx.window_closed_at = None
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            qs = parse_qs(parsed.query)

            if path == "/api/ping":
                self._send_json(200, {"ok": True})
                return

            # Static UI
            if path in {"/", "/index.html"}:
                fp = ctx.ui_dir / "index.html"
                self._send_bytes(200, fp.read_bytes(), "text/html; charset=utf-8")
                return
            if path == "/pdf-viewer.html":
                fp = ctx.ui_dir / "pdf-viewer.html"
                if fp.is_file():
                    self._send_bytes(200, fp.read_bytes(), "text/html; charset=utf-8")
                    return
                self._send_json(404, {"error": "Not found"})
                return
            if path.startswith("/static/"):
                rel = path[len("/static/") :]
                fp = (ctx.ui_dir / rel).resolve()
                if ctx.ui_dir.resolve() in fp.parents and fp.is_file():
                    ctype, _ = mimetypes.guess_type(str(fp))
                    self._send_bytes(200, fp.read_bytes(), ctype or "application/octet-stream")
                    return
                self._send_json(404, {"error": "Not found"})
                return

            if path == "/api/status":
                engines = detect_engines()
                has_raster = bool(
                    (ctx.pdfrender_bin and ctx.pdfrender_bin.exists())
                    or engines.get("pdf_raster")
                )
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "version": APP_VERSION,
                        "platform": sys.platform,
                        "engines": engines,
                        "pdfrender": has_raster,
                        "pandoc": bool(detect_pandoc_bin()),
                        "settings": ctx.store.get_all_settings(),
                        "templates": ctx.list_all_templates(),
                    },
                )
                return

            if path == "/api/compile-status":
                pid = (qs.get("project_id") or ["_default"])[0]
                with ctx._compile_lock:
                    st = dict(ctx.compile_progress.get(pid) or {"active": False})
                self._send_json(200, st)
                return

            if path == "/api/templates":
                self._send_json(200, {"templates": ctx.list_all_templates()})
                return

            if path == "/api/journal/targets":
                self._send_json(200, {"ok": True, "targets": JOURNAL_TARGETS})
                return

            if path == "/api/update/check":
                settings_now = ctx.store.get_all_settings()
                tel_cfg = settings_now.get("telemetry") if isinstance(settings_now.get("telemetry"), dict) else {}
                tel_enabled = bool(tel_cfg.get("enabled", True))
                anon_cid = ctx.store.get_or_create_anon_client_id() if tel_enabled else None
                self._send_json(
                    200,
                    check_for_updates(
                        ctx.data_dir,
                        current_version=APP_VERSION,
                        client_id=anon_cid,
                        telemetry_enabled=tel_enabled,
                    ),
                )
                return

            if path == "/api/projects":
                self._send_json(200, {"projects": ctx.store.list_projects()})
                return

            m_files = re.fullmatch(r"/api/projects/([^/]+)/files", path)
            if m_files:
                proj = ctx.store.get_project(m_files.group(1))
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                self._send_json(200, {"project": proj, "files": _list_project_files(Path(str(proj["path"])))})
                return

            m_file = re.fullmatch(r"/api/projects/([^/]+)/file", path)
            if m_file:
                proj = ctx.store.get_project(m_file.group(1))
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                rel = (qs.get("path") or [str(proj["main_file"])])[0]
                fp = _safe_project_file(Path(str(proj["path"])), rel)
                if not fp.exists():
                    self._send_json(404, {"error": f"文件不存在: {rel}"})
                    return
                self._send_json(200, {"path": rel, "content": _read_text_smart(fp)})
                return

            m_raw = re.fullmatch(r"/api/projects/([^/]+)/raw", path)
            if m_raw:
                proj = ctx.store.get_project(m_raw.group(1))
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                rel = (qs.get("path") or [""])[0]
                fp = _safe_project_file(Path(str(proj["path"])), rel)
                if not fp.is_file():
                    self._send_json(404, {"error": f"文件不存在: {rel}"})
                    return
                ctype, _ = mimetypes.guess_type(str(fp))
                self._send_bytes(200, fp.read_bytes(), ctype or "application/octet-stream", send_body=send_body)
                return

            m_cmts = re.fullmatch(r"/api/projects/([^/]+)/comments", path)
            if m_cmts:
                pid = m_cmts.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                saved_cmts = ctx.store.list_comments(pid)
                # Also scan inline % TODO / % FIXME / ??? markers in .tex files
                inline_todos = []
                pdir = Path(str(proj["path"]))
                todo_re = re.compile(r"(?:%\s*(?:TODO|FIXME|NOTE)\b[:：\s]*(.*)|\?\?\?)", re.IGNORECASE)
                if pdir.is_dir():
                    for tf in sorted(pdir.rglob("*.tex")):
                        rel_parts = tf.relative_to(pdir).parts
                        if any(part.startswith(".") or part == "_build" for part in rel_parts):
                            continue
                        rel_p = str(tf.relative_to(pdir)).replace("\\", "/")
                        try:
                            for ln, txt in enumerate(tf.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                                if todo_re.search(txt):
                                    inline_todos.append({"file_path": rel_p, "line": ln, "text": txt.strip()[:120]})
                        except OSError:
                            pass
                self._send_json(200, {"ok": True, "comments": saved_cmts, "inline_todos": inline_todos[:60]})
                return

            m_hist = re.fullmatch(r"/api/projects/([^/]+)/history", path)
            if m_hist:
                pid = m_hist.group(1)
                if not ctx.store.get_project(pid):
                    self._send_json(404, {"error": "项目不存在"})
                    return
                snaps = ctx.store.list_snapshots(pid)
                commits = ctx.store.git_list_commits(pid, limit=20)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "snapshots": snaps,
                        "commits": commits,
                        "has_latexdiff_cli": bool(shutil.which("latexdiff")),
                    },
                )
                return

            if path == "/api/zotero/detect":
                self._send_json(200, detect_zotero_sources())
                return

            m_snaps = re.fullmatch(r"/api/projects/([^/]+)/snapshots", path)
            if m_snaps:
                self._send_json(200, {"snapshots": ctx.store.list_snapshots(m_snaps.group(1))})
                return

            m_git_st = re.fullmatch(r"/api/projects/([^/]+)/git/status", path)
            if m_git_st:
                self._send_json(200, ctx.store.git_status(m_git_st.group(1)))
                return

            m_bib = re.fullmatch(r"/api/projects/([^/]+)/bib", path)
            if m_bib:
                proj = ctx.store.get_project(m_bib.group(1))
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                info = list_project_bib_entries(Path(str(proj["path"])), str(proj["main_file"]))
                self._send_json(200, info)
                return

            m_imp_src = re.fullmatch(r"/api/projects/([^/]+)/import-sources", path)
            if m_imp_src:
                pid = m_imp_src.group(1)
                if not ctx.store.get_project(pid):
                    self._send_json(404, {"error": "项目不存在"})
                    return
                include_cloud = ((qs.get("cloud") or ["1"])[0]).lower() not in {"0", "false", "no"}
                api_base = _safe_github_base((qs.get("api_base") or [""])[0], GITHUB_API_BASE)
                self._send_json(
                    200,
                    ctx.store.list_import_sources(
                        exclude_project_id=pid,
                        include_cloud=include_cloud,
                        api_base=api_base,
                    ),
                )
                return

            m_ai_chat = re.fullmatch(r"/api/projects/([^/]+)/ai-chat", path)
            if m_ai_chat:
                pid = m_ai_chat.group(1)
                self._send_json(200, ctx.store.get_ai_chat(pid))
                return

            m_ai_rules_get = re.fullmatch(r"/api/projects/([^/]+)/ai-rules", path)
            if m_ai_rules_get:
                self._send_json(200, ctx.store.get_ai_rules(m_ai_rules_get.group(1)))
                return

            if path == "/api/settings":
                self._send_json(200, ctx.store.get_all_settings())
                return

            if path == "/api/github/status":
                self._send_json(200, ctx.store.get_github_status(include_gh_cli=True))
                return

            if path == "/api/github/repos":
                api_base = _safe_github_base((qs.get("api_base") or [""])[0], GITHUB_API_BASE)
                self._send_json(200, ctx.store.github_list_repos(api_base=api_base))
                return

            if path == "/api/github/workspace":
                api_base = _safe_github_base((qs.get("api_base") or [""])[0], GITHUB_API_BASE)
                sync_local = ((qs.get("sync") or ["0"])[0]).lower() in {"1", "true", "yes"}
                self._send_json(200, ctx.store.github_get_workspace(sync_local=sync_local, api_base=api_base))
                return

            # --- GitHub Paper Collaboration GET Endpoints (Zero /user/repos Scan!) ---
            if path == "/api/collab/invitations":
                token, _ = ctx.store.resolve_github_token()
                if not token:
                    self._send_json(200, {"ok": True, "logged_in": False, "invitations": []})
                    return
                api_base = _safe_github_base((qs.get("api_base") or [""])[0], GITHUB_API_BASE)
                client = GitHubClient(token, api_base=api_base)
                invs = client.list_my_invitations()
                self._send_json(200, {"ok": True, "logged_in": True, "invitations": invs, "count": len(invs)})
                return

            m_collab_info = re.fullmatch(r"/api/projects/([^/]+)/collab/info", path)
            if m_collab_info:
                api_base = _safe_github_base((qs.get("api_base") or [""])[0], GITHUB_API_BASE)
                do_fetch = ((qs.get("fetch") or ["0"])[0]).lower() in {"1", "true", "yes"}
                self._send_json(
                    200,
                    get_project_collab_info(ctx.store, m_collab_info.group(1), fetch_remote=do_fetch, api_base=api_base),
                )
                return

            m_collab_upd = re.fullmatch(r"/api/projects/([^/]+)/collab/check-updates", path)
            if m_collab_upd:
                do_fetch = ((qs.get("fetch") or ["1"])[0]).lower() not in {"0", "false", "no"}
                self._send_json(200, check_remote_updates(ctx.store, m_collab_upd.group(1), do_fetch=do_fetch))
                return

            m_collab_conf = re.fullmatch(r"/api/projects/([^/]+)/collab/conflicts", path)
            if m_collab_conf:
                self._send_json(200, get_merge_conflicts(ctx.store, m_collab_conf.group(1)))
                return

            if path == "/api/github/oauth/web/status":
                st_key = (qs.get("state") or [""])[0].strip()
                if not st_key:
                    self._send_json(400, {"status": "error", "error": "缺少 state 参数"})
                    return
                with ctx._oauth_lock:
                    entry = ctx.pending_web_oauth.get(st_key)
                    if not entry:
                        self._send_json(200, {"status": "expired", "error": "本次授权会话已过期，请重新点击登录"})
                        return
                    age = time.time() - float(entry.get("created_at", 0))
                    if entry.get("status") == "pending" and age > 600:
                        ctx.pending_web_oauth.pop(st_key, None)
                        self._send_json(200, {"status": "expired", "error": "浏览器授权超时，请重新点击登录"})
                        return
                    payload = {
                        "status": entry.get("status", "pending"),
                        "github": entry.get("github"),
                        "error": entry.get("error"),
                    }
                    if entry.get("status") in {"authorized", "error"}:
                        ctx.pending_web_oauth.pop(st_key, None)
                self._send_json(200, payload)
                return

            if path == "/api/github/oauth/callback":
                st_key = (qs.get("state") or [""])[0].strip()
                code = (qs.get("code") or [""])[0].strip()
                err = (qs.get("error") or [""])[0].strip()
                err_desc = (qs.get("error_description") or [""])[0].strip()

                with ctx._oauth_lock:
                    entry = ctx.pending_web_oauth.get(st_key) if st_key else None

                if not entry:
                    self._send_bytes(
                        400,
                        _render_oauth_callback_html(False, "授权会话已失效", "未找到对应的本地登录请求，请返回 Hachimitex 重新点击「GitHub 一键登录」。"),
                        "text/html; charset=utf-8",
                        send_body=send_body,
                    )
                    return

                if err:
                    msg = f"你已取消授权（{err_desc or err}）" if err == "access_denied" else f"GitHub 返回错误：{err_desc or err}"
                    with ctx._oauth_lock:
                        entry["status"] = "error"
                        entry["error"] = msg
                    self._send_bytes(
                        200,
                        _render_oauth_callback_html(False, "未能完成 GitHub 登录", msg),
                        "text/html; charset=utf-8",
                        send_body=send_body,
                    )
                    return

                try:
                    tok_res = exchange_web_oauth_code(
                        oauth_proxy_url=str(entry["oauth_proxy_url"]),
                        code=code,
                        code_verifier=str(entry["code_verifier"]),
                        redirect_uri=str(entry["redirect_uri"]),
                        client_id=str(entry.get("client_id") or ""),
                    )
                    tok = str(tok_res["access_token"])
                    api_base = str(entry.get("api_base") or GITHUB_API_BASE)
                    user_info = GitHubClient(tok, api_base=api_base).get_user()
                    gh_status = ctx.store.save_github_session(
                        tok,
                        user_info,
                        auth_method="oauth_web",
                        client_id=str(entry.get("client_id") or ""),
                        oauth_proxy_url=str(entry["oauth_proxy_url"]),
                    )
                    with ctx._oauth_lock:
                        entry["status"] = "authorized"
                        entry["github"] = gh_status
                    login_name = str(gh_status.get("login") or "")
                    self._send_bytes(
                        200,
                        _render_oauth_callback_html(
                            True,
                            f"已登录 @{login_name}",
                            "GitHub 登录凭据已安全存入本机钥匙串，现在可以关闭此标签页并返回 Hachimitex。",
                        ),
                        "text/html; charset=utf-8",
                        send_body=send_body,
                    )
                except Exception as exc:
                    with ctx._oauth_lock:
                        entry["status"] = "error"
                        entry["error"] = str(exc)
                    self._send_bytes(
                        200,
                        _render_oauth_callback_html(False, "GitHub 凭据换取失败", str(exc)),
                        "text/html; charset=utf-8",
                        send_body=send_body,
                    )
                return

            # Serve built PDF or rendered PNG page
            m_pdf = re.fullmatch(r"/api/build/([^/]+)/pdf", path)
            if m_pdf:
                bdir = (ctx.build_root / m_pdf.group(1)).resolve()
                if ctx.build_root.resolve() not in bdir.parents:
                    self._send_json(403, {"error": "Forbidden"})
                    return
                pdfs = list(bdir.glob("*.pdf"))
                if not pdfs:
                    self._send_json(404, {"error": "PDF 不存在"})
                    return
                self._send_file_range(pdfs[0].read_bytes(), "application/pdf", send_body=send_body)
                return

            m_page = re.fullmatch(r"/api/build/([^/]+)/page/(\d+)\.png", path)
            if m_page:
                bdir = (ctx.build_root / m_page.group(1)).resolve()
                if ctx.build_root.resolve() not in bdir.parents:
                    self._send_json(403, {"error": "Forbidden"})
                    return
                img = bdir / "pages" / f"page_{int(m_page.group(2))}.png"
                if not img.exists():
                    self._send_json(404, {"error": "页面图像不存在"})
                    return
                self._send_bytes(200, img.read_bytes(), "image/png", cache="no-store", send_body=send_body)
                return

            m_export = re.fullmatch(r"/api/exports/([^/]+\.(?:zip|docx))", path)
            if m_export:
                efp = (ctx.export_root / m_export.group(1)).resolve()
                if ctx.export_root.resolve() not in efp.parents or not efp.is_file():
                    self._send_json(404, {"error": "导出文件不存在"})
                    return
                ctype = (
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                    if efp.suffix.lower() == ".docx"
                    else "application/zip"
                )
                self._send_bytes(
                    200,
                    efp.read_bytes(),
                    ctype,
                    cache="no-store",
                    extra_headers={"Content-Disposition": f'attachment; filename="{efp.name}"'},
                    send_body=send_body,
                )
                return

            self._send_json(404, {"error": f"Unknown endpoint: {path}"})

        def _handle_put(self) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            body = self._read_json()

            if path == "/api/settings":
                updated = ctx.store.update_settings(body)
                self._send_json(200, updated)
                return

            m_file = re.fullmatch(r"/api/projects/([^/]+)/file", path)
            if m_file:
                proj = ctx.store.get_project(m_file.group(1))
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                rel = str(body.get("path") or proj["main_file"])
                content = str(body.get("content", ""))
                fp = _safe_project_file(Path(str(proj["path"])), rel)
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(content, encoding="utf-8")
                ctx.store.touch_project(m_file.group(1))
                self._send_json(200, {"ok": True, "path": rel})
                return

            m_ai_chat_put = re.fullmatch(r"/api/projects/([^/]+)/ai-chat", path)
            if m_ai_chat_put:
                pid = m_ai_chat_put.group(1)
                msgs = body.get("messages") if isinstance(body.get("messages"), list) else []
                hist = body.get("history") if isinstance(body.get("history"), list) else []
                usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
                self._send_json(200, ctx.store.save_ai_chat(pid, msgs, hist, usage))
                return

            m_ai_rules_put = re.fullmatch(r"/api/projects/([^/]+)/ai-rules", path)
            if m_ai_rules_put:
                pid = m_ai_rules_put.group(1)
                rules_txt = str(body.get("rules") or "")
                self._send_json(200, ctx.store.save_ai_rules(pid, rules_txt))
                return

            self._send_json(404, {"error": f"Unknown PUT endpoint: {path}"})

        def _handle_post(self) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            if path == "/api/window-closed":
                length = int(self.headers.get("Content-Length", "0"))
                if length > 0:
                    self.rfile.read(length)
                ctx.window_closed_at = time.time()
                self._send_json(200, {"ok": True})
                return
            ctx.last_activity = time.time()
            ctx.has_client_connected = True
            ctx.window_closed_at = None
            body = self._read_json()

            # 1. Real-time AST lint + Auto-package analysis
            if path == "/api/analyze":
                source = str(body.get("source", ""))
                proj_id = body.get("project_id")
                proj_dir = None
                if proj_id:
                    p = ctx.store.get_project(str(proj_id))
                    if p:
                        proj_dir = Path(str(p["path"]))
                result = lint_latex(source, project_dir=proj_dir)
                self._send_json(200, result)
                return

            # 2. One-click inject all missing packages into source
            if path == "/api/auto-packages":
                source = str(body.get("source", ""))
                ast = parse_latex(source)
                pkg = analyze_packages(ast)
                updated, added = inject_missing_packages(source, ast, pkg.missing)
                self._send_json(200, {"source": updated, "added": added})
                return

            # 3. Compile (Source + optional Parallel Bilingual Translation & PDF Compilation!)
            if path == "/api/compile":
                proj_id = str(body.get("project_id", ""))
                proj = ctx.store.get_project(proj_id) if proj_id else None
                proj_dir = Path(str(proj["path"])) if proj else (ctx.data_dir / "scratch_proj")
                proj_dir.mkdir(parents=True, exist_ok=True)
                main_file = str(body.get("main_file") or (proj["main_file"] if proj else "main.tex"))
                source = str(body.get("source", ""))

                # Save latest file to project disk before compiling
                if proj and body.get("save", True):
                    fp = _safe_project_file(proj_dir, main_file)
                    fp.write_text(source, encoding="utf-8")
                    ctx.store.touch_project(proj_id)

                settings = ctx.store.get_all_settings()["compiler"]
                engine_pref = str(body.get("engine") or settings.get("engine", "auto"))
                auto_pkgs = bool(body.get("auto_packages", settings.get("auto_packages", True)))
                bilingual = bool(body.get("bilingual", False))
                target_lang_raw = str(body.get("target_lang") or settings.get("target_lang", "auto"))
                target_lang = None if target_lang_raw == "auto" else target_lang_raw

                # Compile source & translate+compile target in parallel for snappy UX!
                if bilingual:
                    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                        f_src = pool.submit(
                            compile_tex,
                            source,
                            proj_dir,
                            ctx.build_root,
                            main_file,
                            engine_pref,
                            auto_pkgs,
                            "src",
                            ctx.pdfrender_bin,
                        )
                        f_trans = pool.submit(
                            translate_latex_document,
                            source,
                            ctx.llm_config(),
                            ctx.trans_cache,
                            target_lang,
                        )
                        src_res = f_src.result()
                        trans_res = f_trans.result()

                    t_lmap = trans_res.get("line_map")
                    upstream_map = (
                        (t_lmap["orig_to_target"], t_lmap["target_to_orig"])
                        if isinstance(t_lmap, dict)
                        else None
                    )
                    tgt_res = compile_tex(
                        str(trans_res["translated_tex"]),
                        proj_dir,
                        ctx.build_root,
                        main_file,
                        str(trans_res["target_engine"]),
                        auto_pkgs,
                        "tgt",
                        ctx.pdfrender_bin,
                        upstream_line_map=upstream_map,
                    )
                    self._send_json(
                        200,
                        {
                            "source_build": src_res,
                            "target_build": tgt_res,
                            "translation": {
                                "src_lang": trans_res["src_lang"],
                                "tgt_lang": trans_res["tgt_lang"],
                                "mode": trans_res["mode"],
                                "error_note": trans_res["error_note"],
                                "stats": trans_res["stats"],
                                "segments": trans_res["segments"],
                                "translated_tex": trans_res["translated_tex"],
                            },
                        },
                    )
                else:
                    prog_key = str(proj_id or "_default")

                    def _on_progress(info: Dict[str, object]) -> None:
                        with ctx._compile_lock:
                            ctx.compile_progress[prog_key] = info

                    _on_progress({"active": True, "stage": "starting", "detail": "正在准备编译环境…", "engine": engine_pref, "packages": [], "package_count": 0, "elapsed_ms": 0})
                    try:
                        src_res = compile_tex(
                            source,
                            proj_dir,
                            ctx.build_root,
                            main_file,
                            engine_pref,
                            auto_pkgs,
                            "src",
                            ctx.pdfrender_bin,
                            progress_cb=_on_progress,
                        )
                    finally:
                        with ctx._compile_lock:
                            ctx.compile_progress[prog_key] = {"active": False, "stage": "done", "detail": ""}
                    self._send_json(200, {"source_build": src_res, "target_build": None, "translation": None})
                return

            # 3a-bis. PDF Full-Text & Bounding-Box Search
            if path == "/api/pdf/search":
                bid = str(body.get("build_id") or "").strip()
                query = str(body.get("query") or "").strip()
                if not bid:
                    self._send_json(400, {"error": "缺少 build_id，请先编译 PDF"})
                    return
                bdir = (ctx.build_root / bid).resolve()
                if ctx.build_root.resolve() not in bdir.parents or not bdir.is_dir():
                    self._send_json(404, {"error": "编译产物不存在，请重新编译"})
                    return
                pdfs = sorted(bdir.glob("*.pdf"))
                if not pdfs:
                    self._send_json(404, {"error": "未找到已编译的 PDF"})
                    return
                res = search_pdf_text(pdfs[0], query, pdfrender_bin=ctx.pdfrender_bin)
                self._send_json(200, res)
                return

            # 3a-ter. Project-Wide Math Symbol / Label / Theorem Index & Conflict Scanner
            m_math_idx = re.fullmatch(r"/api/projects/([^/]+)/math-index", path)
            if m_math_idx:
                pid = m_math_idx.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                active_file = str(body.get("active_file") or "") or None
                active_source = body.get("active_source")
                res = scan_project_math_index(
                    Path(str(proj["path"])),
                    main_file=str(proj.get("main_file") or "main.tex"),
                    active_file=active_file,
                    active_source=str(active_source) if active_source is not None else None,
                )
                self._send_json(200, res)
                return

            # 3a-quater. Math-Mode-Aware Safe Symbol Rename (Preview or Apply with Safety Snapshot)
            m_math_ren = re.fullmatch(r"/api/projects/([^/]+)/math-rename", path)
            if m_math_ren:
                pid = m_math_ren.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                apply_changes = bool(body.get("apply", False))
                old_sym = str(body.get("old_symbol") or "").strip()
                new_sym = str(body.get("new_symbol") or "").strip()
                scope = str(body.get("scope") or "file").strip().lower()
                cur_file = str(body.get("current_file") or proj.get("main_file") or "main.tex")
                cur_src = body.get("current_source")
                cursor_line = int(body.get("cursor_line") or 1)
                if apply_changes:
                    try:
                        ctx.store.create_snapshot(pid, message=f"符号重命名前自动备份：{old_sym} -> {new_sym}")
                    except Exception:
                        pass
                try:
                    res = run_project_math_rename(
                        project_dir=Path(str(proj["path"])),
                        main_file=str(proj.get("main_file") or "main.tex"),
                        old_sym=old_sym,
                        new_sym=new_sym,
                        scope=scope,
                        current_file=cur_file,
                        current_source=str(cur_src) if cur_src is not None else None,
                        cursor_line=cursor_line,
                        apply_changes=apply_changes,
                    )
                    if apply_changes and res.get("total_replacements"):
                        ctx.store.touch_project(pid)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            # 3a-quinquies. Cross-File Theorem/Lemma Dependency Graph (Zero-Token Local DAG)
            m_thm_graph = re.fullmatch(r"/api/projects/([^/]+)/theorem-graph", path)
            if m_thm_graph:
                pid = m_thm_graph.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                active_file = str(body.get("active_file") or "") or None
                active_source = body.get("active_source")
                res = build_theorem_dependency_graph(
                    Path(str(proj["path"])),
                    main_file=str(proj.get("main_file") or "main.tex"),
                    active_file=active_file,
                    active_source=str(active_source) if active_source is not None else None,
                )
                self._send_json(200, res)
                return

            # 3a-sexies. Beamer Single-Frame Fast Preview
            m_beamer_fp = re.fullmatch(r"/api/projects/([^/]+)/beamer/frame-preview", path)
            if m_beamer_fp:
                pid = m_beamer_fp.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                proj_dir = Path(str(proj["path"]))
                rel_file = str(body.get("file") or proj.get("main_file") or "main.tex")
                cursor_line = int(body.get("cursor_line") or 1)
                if body.get("source") is not None:
                    src_tex = str(body["source"])
                else:
                    fp = _safe_project_file(proj_dir, rel_file)
                    src_tex = _read_text_smart(fp) if fp.is_file() else ""

                extracted = extract_beamer_frame_at_line(src_tex, cursor_line=cursor_line)
                if not extracted.get("ok"):
                    self._send_json(400, extracted)
                    return

                settings = ctx.store.get_all_settings()["compiler"]
                engine_pref = str(body.get("engine") or settings.get("engine", "auto"))
                auto_pkgs = bool(settings.get("auto_packages", True))
                build_res = compile_tex(
                    str(extracted["single_frame_tex"]),
                    proj_dir,
                    ctx.build_root,
                    rel_file,
                    engine_pref,
                    auto_pkgs,
                    "frame",
                    ctx.pdfrender_bin,
                )
                self._send_json(
                    200,
                    {
                        "ok": bool(build_res.get("has_pdf")),
                        "frame_index": extracted["frame_index"],
                        "total_frames": extracted["total_frames"],
                        "frame_title": extracted["frame_title"],
                        "start_line": extracted["start_line"],
                        "end_line": extracted["end_line"],
                        "frames": extracted["frames"],
                        "build": build_res,
                        "error": build_res.get("error") if not build_res.get("has_pdf") else None,
                    },
                )
                return

            # 3a-septies. Lossless Journal Template Re-Formatter (Preview Diff or Apply with Snapshot)
            m_jconv = re.fullmatch(r"/api/projects/([^/]+)/journal/convert", path)
            if m_jconv:
                pid = m_jconv.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                proj_dir = Path(str(proj["path"]))
                rel_file = str(body.get("file") or proj.get("main_file") or "main.tex")
                fp = _safe_project_file(proj_dir, rel_file)
                src_tex = str(body["source"]) if body.get("source") is not None else (_read_text_smart(fp) if fp.is_file() else "")
                target_fmt = str(body.get("target_format") or "amsart").strip()
                prefer_compilable = bool(body.get("prefer_compilable", True))
                apply_changes = bool(body.get("apply", False))
                try:
                    res = convert_journal_format(
                        src_tex,
                        target_format=target_fmt,
                        project_dir=proj_dir,
                        prefer_compilable=prefer_compilable,
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return

                res["file"] = rel_file
                res["applied"] = False
                if apply_changes:
                    try:
                        ctx.store.create_snapshot(pid, message=f"期刊无损改投前备份 -> {target_fmt}")
                    except Exception:
                        pass
                    fp.parent.mkdir(parents=True, exist_ok=True)
                    fp.write_text(str(res["converted_tex"]), encoding="utf-8")
                    ctx.store.touch_project(pid)
                    res["applied"] = True
                self._send_json(200, res)
                return

            # 3a-octies. Cross-Project & Cloud Workspace File Import (e.g. .bib / .sty / .tex / figures)
            m_imp_files = re.fullmatch(r"/api/projects/([^/]+)/import-sources/files", path)
            if m_imp_files:
                pid = m_imp_files.group(1)
                if not ctx.store.get_project(pid):
                    self._send_json(404, {"error": "项目不存在"})
                    return
                api_base = _safe_github_base((body.get("api_base") or ""), GITHUB_API_BASE)
                try:
                    res = ctx.store.list_import_source_files(
                        source_kind=str(body.get("source_kind") or "local"),
                        source_id=str(body.get("source_id") or ""),
                        api_base=api_base,
                    )
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            m_imp_run = re.fullmatch(r"/api/projects/([^/]+)/import-from-source", path)
            if m_imp_run:
                pid = m_imp_run.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                api_base = _safe_github_base((body.get("api_base") or ""), GITHUB_API_BASE)
                raw_paths = body.get("file_paths") if isinstance(body.get("file_paths"), list) else []
                try:
                    res = ctx.store.import_files_from_source(
                        target_project_id=pid,
                        source_kind=str(body.get("source_kind") or "local"),
                        source_id=str(body.get("source_id") or ""),
                        file_paths=[str(p) for p in raw_paths],
                        bib_mode=str(body.get("bib_mode") or "merge").strip().lower(),
                        target_bib=str(body.get("target_bib") or "").strip(),
                        overwrite=bool(body.get("overwrite", False)),
                        api_base=api_base,
                    )
                    pdir = Path(str(proj["path"]))
                    res["files"] = _list_project_files(pdir)
                    res["bib_info"] = list_project_bib_entries(pdir, str(proj.get("main_file") or "main.tex"))
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            # 3b. SyncTeX Forward (TeX -> PDF) and Inverse (PDF -> TeX)
            if path == "/api/synctex/forward":
                src_bid = str(body.get("src_build_id") or "").strip()
                tgt_bid = str(body.get("tgt_build_id") or "").strip()
                rel_file = str(body.get("file") or "main.tex").strip()
                line = int(body.get("line") or 1)
                col = int(body.get("col") or 1)
                page_hint = int(body.get("page_hint") or 0)

                def _resolve_build(bid: str) -> Optional[Path]:
                    if not bid:
                        return None
                    cand = (ctx.build_root / bid).resolve()
                    if ctx.build_root.resolve() not in cand.parents or not cand.is_dir():
                        return None
                    return cand

                src_dir = _resolve_build(src_bid)
                tgt_dir = _resolve_build(tgt_bid)
                src_sync = forward_sync(src_dir, rel_file, line, col, page_hint) if src_dir else None
                tgt_sync = forward_sync(tgt_dir, rel_file, line, col, page_hint) if tgt_dir else None
                ok = bool((src_sync and src_sync.get("ok")) or (tgt_sync and tgt_sync.get("ok")))
                self._send_json(
                    200,
                    {
                        "ok": ok,
                        "source": src_sync,
                        "target": tgt_sync,
                        "error": None if ok else (
                            (src_sync or {}).get("error")
                            or (tgt_sync or {}).get("error")
                            or "未找到可跳转的 PDF 位置"
                        ),
                    },
                )
                return

            if path == "/api/synctex/inverse":
                bid = str(body.get("build_id") or "").strip()
                page = int(body.get("page") or 1)
                x = float(body.get("x") or 0.0)
                y = float(body.get("y") or 0.0)
                bdir = (ctx.build_root / bid).resolve() if bid else None
                if not bdir or ctx.build_root.resolve() not in bdir.parents or not bdir.is_dir():
                    self._send_json(400, {"ok": False, "error": "无效的构建目录，请先编译"})
                    return
                res = inverse_sync(bdir, page, x, y)
                self._send_json(200, res)
                return

            # 3c. Academic Paper Search & Auto-BibTeX Insertion
            if path == "/api/bib/search":
                query = str(body.get("query") or "").strip()
                if not query:
                    self._send_json(400, {"error": "请输入论文标题、关键词、DOI 或 arXiv ID"})
                    return
                source_pref = str(body.get("source") or "all").strip().lower()
                limit = max(1, min(20, int(body.get("limit") or 10)))
                existing_keys = set()
                proj_id = str(body.get("project_id") or "").strip()
                if proj_id:
                    proj = ctx.store.get_project(proj_id)
                    if proj:
                        bib_info = list_project_bib_entries(Path(str(proj["path"])), str(proj["main_file"]))
                        existing_keys = set(bib_info.get("keys") or [])
                res = search_papers(query, source=source_pref, limit=limit, existing_keys=existing_keys)
                self._send_json(200, res)
                return

            m_bib_add = re.fullmatch(r"/api/projects/([^/]+)/bib/add", path)
            if m_bib_add:
                proj_id = m_bib_add.group(1)
                proj = ctx.store.get_project(proj_id)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                proj_dir = Path(str(proj["path"]))
                main_file = str(proj["main_file"])
                bibtex = str(body.get("bibtex") or "").strip()
                if not bibtex:
                    self._send_json(400, {"error": "BibTeX 内容不能为空"})
                    return
                bib_file = str(body.get("bib_file") or "").strip() or None
                title = str(body.get("title") or "")
                doi = str(body.get("doi") or "")
                res = add_bibtex_entry_to_project(
                    project_dir=proj_dir,
                    bibtex=bibtex,
                    bib_file=bib_file,
                    main_file=main_file,
                    title=title,
                    doi=doi,
                )

                # Optionally wire \bibliographystyle + \bibliography into main.tex if missing
                wire_bib = bool(body.get("wire_bibliography", False))
                updated_main_source = None
                bibliography_wired = False
                if wire_bib:
                    if body.get("main_source") is not None:
                        src_in = str(body.get("main_source"))
                        new_src, wired = wire_bibliography_in_tex(src_in, str(res["bib_file"]))
                        if wired:
                            updated_main_source = new_src
                            bibliography_wired = True
                    else:
                        main_path = proj_dir / main_file
                        if main_path.exists():
                            src_in = _read_text_smart(main_path)
                            new_src, wired = wire_bibliography_in_tex(src_in, str(res["bib_file"]))
                            if wired:
                                main_path.write_text(new_src, encoding="utf-8")
                                updated_main_source = new_src
                                bibliography_wired = True

                ctx.store.touch_project(proj_id)
                refreshed = list_project_bib_entries(proj_dir, main_file)
                res["bibliography_wired"] = bibliography_wired
                res["updated_main_source"] = updated_main_source
                res["files"] = _list_project_files(proj_dir)
                res["bib_info"] = refreshed
                self._send_json(200, res)
                return

            # 3d. On-Demand AST-Protected Single-Paragraph Translation
            if path == "/api/translate/paragraph":
                source = str(body.get("source") or "")
                offset = body.get("offset")
                line = body.get("line")
                sel_start = body.get("sel_start")
                sel_end = body.get("sel_end")
                settings_comp = ctx.store.get_all_settings()["compiler"]
                target_lang_raw = str(body.get("target_lang") or settings_comp.get("target_lang", "auto"))
                target_lang = None if target_lang_raw == "auto" else target_lang_raw
                force_refresh = bool(body.get("force_refresh", False))
                res = translate_single_paragraph(
                    source=source,
                    llm_config=ctx.llm_config(),
                    cache=ctx.trans_cache,
                    offset=int(offset) if offset is not None else None,
                    line=int(line) if line is not None else None,
                    sel_start=int(sel_start) if sel_start is not None else None,
                    sel_end=int(sel_end) if sel_end is not None else None,
                    target_lang=target_lang,
                    force_refresh=force_refresh,
                )
                self._send_json(200, res)
                return

            # 3e. One-Click LLM API Connectivity Test
            if path == "/api/llm/test":
                prov = str(body.get("provider") or "demo").strip().lower()
                stored_secret = ctx.store.resolve_llm_secret(prov)
                raw_key = str(body.get("api_key") or "").strip() or str(stored_secret.get("api_key") or "")
                model = str(body.get("model") or "").strip()
                base_url = str(body.get("base_url") or "").strip()
                cfg = LLMConfig(
                    provider=prov,
                    api_key=raw_key,
                    base_url=base_url,
                    model=model,
                    timeout=25,
                )
                res = LLMClient(cfg).test_connection()
                self._send_json(200, res)
                return

            # 3f. Fetch live available models for a provider (or local Ollama installed models)
            if path == "/api/llm/models":
                prov = str(body.get("provider") or "demo").strip().lower()
                stored_secret = ctx.store.resolve_llm_secret(prov)
                raw_key = str(body.get("api_key") or "").strip() or str(stored_secret.get("api_key") or "")
                base_url = str(body.get("base_url") or "").strip() or str(stored_secret.get("base_url") or "")
                cfg = LLMConfig(
                    provider=prov,
                    api_key=raw_key,
                    base_url=base_url,
                    timeout=12,
                )
                res = LLMClient(cfg).list_available_models()
                self._send_json(200, res)
                return

            # 4. AI Polish / Rewrite
            if path == "/api/ai/polish":
                text = str(body.get("text", ""))
                instruction = str(body.get("instruction", "学术润色，使其更简洁专业"))
                client = LLMClient(ctx.llm_config())
                res = client.polish_text(text, instruction)
                self._send_json(200, res)
                return

            # 5. AI Error Diagnosis
            if path == "/api/ai/diagnose":
                source = str(body.get("source", ""))
                log_text = str(body.get("log", ""))
                line_hint = body.get("line")
                # Extract 40 lines around line_hint for context
                lines = source.splitlines()
                if isinstance(line_hint, int) and 1 <= line_hint <= len(lines):
                    lo = max(0, line_hint - 20)
                    hi = min(len(lines), line_hint + 20)
                    snippet = "\n".join(f"{idx+1}: {lines[idx]}" for idx in range(lo, hi))
                else:
                    snippet = "\n".join(f"{idx+1}: {l}" for idx, l in enumerate(lines[:80]))
                client = LLMClient(ctx.llm_config())
                res = client.diagnose_error(snippet, log_text, line_hint if isinstance(line_hint, int) else None)
                self._send_json(200, res)
                return

            # 5b. Vision OCR: Single or Multi-Page Screenshot -> LaTeX Formula / Table / Theorem+Proof Derivation
            if path == "/api/ai/vision-ocr":
                t0 = time.time()
                image_b64 = str(body.get("image_base64") or "").strip()
                mime_type = str(body.get("mime_type") or "image/png").strip()
                mode = str(body.get("mode") or "auto").strip().lower()
                extra_images = body.get("extra_images") if isinstance(body.get("extra_images"), list) else None
                verify_derivation = bool(body.get("verify_derivation", False))
                client = LLMClient(ctx.llm_config())
                res = client.vision_ocr(
                    image_b64,
                    mime_type=mime_type,
                    mode=mode,
                    extra_images=extra_images,
                    verify_derivation=verify_derivation,
                )
                self._send_json(200, {"ok": True, "elapsed_ms": int((time.time() - t0) * 1000), **res})
                return

            # 5e. AI Research Assistant — Streaming Chat / Grounded Literature / Multimodal Image-to-Code
            if path == "/api/ai/agent/stream":
                proj_id = str(body.get("project_id") or "").strip()
                proj = ctx.store.get_project(proj_id) if proj_id else None
                proj_dir = Path(str(proj["path"])) if proj else (ctx.data_dir / "scratch_proj")
                main_file = str(proj.get("main_file") or "main.tex") if proj else "main.tex"
                current_file = str(body.get("current_file") or main_file)
                current_source = str(body.get("source") or "")
                cursor_line = int(body.get("cursor_line") or 1)
                selection = str(body.get("selection") or "")
                messages = body.get("messages") if isinstance(body.get("messages"), list) else []
                contexts = body.get("contexts") if isinstance(body.get("contexts"), list) else []
                mode = str(body.get("mode") or "chat").strip().lower()
                compile_errors = body.get("compile_errors") if isinstance(body.get("compile_errors"), list) else []
                raw_log = str(body.get("raw_log") or "")
                images = body.get("images") if isinstance(body.get("images"), list) else []
                extra_files = body.get("extra_files") if isinstance(body.get("extra_files"), list) else []
                project_rules = str(ctx.store.get_ai_rules(proj_id).get("rules") or "") if proj_id else ""

                self._send_sse_headers()
                try:
                    for ev in stream_agent_turn(
                        llm_config=ctx.llm_config(),
                        project_dir=proj_dir,
                        main_file=main_file,
                        current_file=current_file,
                        current_source=current_source,
                        cursor_line=cursor_line,
                        selection=selection,
                        messages=messages,
                        contexts=contexts,
                        mode=mode,
                        compile_errors=compile_errors,
                        raw_log=raw_log,
                        images=images,
                        extra_files=[str(x) for x in extra_files],
                        project_rules=project_rules,
                    ):
                        self._write_sse(str(ev.get("event") or "message"), ev.get("data"))
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                except Exception as exc:
                    try:
                        self._write_sse("error", {"error": str(exc)})
                    except OSError:
                        pass
                return

            m_ai_chat_clr = re.fullmatch(r"/api/projects/([^/]+)/ai-chat/clear", path)
            if m_ai_chat_clr:
                self._send_json(200, ctx.store.clear_ai_chat(m_ai_chat_clr.group(1)))
                return

            m_ai_rules_app = re.fullmatch(r"/api/projects/([^/]+)/ai-rules/append", path)
            if m_ai_rules_app:
                pid = m_ai_rules_app.group(1)
                rule_line = str(body.get("rule") or "")
                self._send_json(200, ctx.store.append_ai_rule(pid, rule_line))
                return

            # 5f. Floating Inline Edit (⌘I) — sync JSON & streaming SSE with custom macros & project rules
            if path in {"/api/ai/inline-edit", "/api/ai/inline-edit/stream"}:
                proj_id = str(body.get("project_id") or "").strip()
                proj = ctx.store.get_project(proj_id) if proj_id else None
                proj_dir = Path(str(proj["path"])) if proj else None
                main_file = str(proj.get("main_file") or "main.tex") if proj else "main.tex"
                current_file = str(body.get("current_file") or main_file)
                selection = str(body.get("selection") or "")
                instruction = str(body.get("instruction") or "").strip()
                surrounding = str(body.get("surrounding_context") or "")
                full_src = str(body.get("source") or "")
                if not selection.strip():
                    self._send_json(400, {"error": "请先选中一段 LaTeX 代码或定位到某一行"})
                    return
                if not instruction:
                    self._send_json(400, {"error": "请输入改写指令"})
                    return
                custom_macros = extract_project_custom_macros(proj_dir, main_file, current_file, full_src)
                project_rules = str(ctx.store.get_ai_rules(proj_id).get("rules") or "") if proj_id else ""
                if path == "/api/ai/inline-edit/stream":
                    self._send_sse_headers()
                    try:
                        for ev in stream_inline_edit(
                            llm_config=ctx.llm_config(),
                            current_file=current_file,
                            selection=selection,
                            instruction=instruction,
                            surrounding_context=surrounding,
                            custom_macros=custom_macros,
                            project_rules=project_rules,
                        ):
                            self._write_sse(str(ev.get("event") or "message"), ev.get("data"))
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass
                    except Exception as exc:
                        try:
                            self._write_sse("error", {"error": str(exc)})
                        except OSError:
                            pass
                    return
                res = run_inline_edit(
                    llm_config=ctx.llm_config(),
                    current_file=current_file,
                    selection=selection,
                    instruction=instruction,
                    surrounding_context=surrounding,
                    custom_macros=custom_macros,
                    project_rules=project_rules,
                )
                self._send_json(200, res)
                return

            # 5g. Autonomous 3-Round Self-Healing Compile Error Loop (SSE)
            if path == "/api/ai/agent/autofix-loop":
                proj_id = str(body.get("project_id") or "").strip()
                proj = ctx.store.get_project(proj_id) if proj_id else None
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                proj_dir = Path(str(proj["path"]))
                main_file = str(body.get("main_file") or proj.get("main_file") or "main.tex")
                # Persist latest unsaved main source first if provided
                if body.get("source") is not None and str(body.get("current_file") or main_file) == main_file:
                    _safe_project_file(proj_dir, main_file).write_text(str(body["source"]), encoding="utf-8")
                settings = ctx.store.get_all_settings()["compiler"]
                engine_pref = str(body.get("engine") or settings.get("engine", "auto"))
                max_rounds = int(body.get("max_rounds") or 3)

                self._send_sse_headers()
                try:
                    for ev in stream_autofix_loop(
                        llm_config=ctx.llm_config(),
                        project_dir=proj_dir,
                        main_file=main_file,
                        build_root=ctx.build_root,
                        engine_pref=engine_pref,
                        pdfrender_bin=ctx.pdfrender_bin,
                        create_snapshot_cb=lambda msg: ctx.store.create_snapshot(proj_id, msg),
                        max_rounds=max_rounds,
                    ):
                        self._write_sse(str(ev.get("event") or "message"), ev.get("data"))
                    ctx.store.touch_project(proj_id)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                except Exception as exc:
                    try:
                        self._write_sse("error", {"error": str(exc)})
                    except OSError:
                        pass
                return

            # 5h. Apply a SEARCH/REPLACE patch to any project file safely (supports multi-file edits)
            if path == "/api/ai/agent/apply-patch":
                proj_id = str(body.get("project_id") or "").strip()
                proj = ctx.store.get_project(proj_id) if proj_id else None
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                rel_file = str(body.get("file") or proj.get("main_file") or "main.tex").strip()
                search_txt = str(body.get("search") or "")
                replace_txt = str(body.get("replace") or "")
                pdir = Path(str(proj["path"]))
                fp = _safe_project_file(pdir, rel_file)
                if not fp.is_file():
                    self._send_json(404, {"error": f"找不到目标文件：{rel_file}"})
                    return
                orig = _read_text_smart(fp)
                updated, ok, how = apply_patch_to_text(orig, search_txt, replace_txt)
                if not ok:
                    self._send_json(409, {"error": f"未能在 {rel_file} 中匹配到待替换原文（可能该段已被修改），可复制代码手动粘贴"})
                    return
                fp.write_text(updated, encoding="utf-8")
                ctx.store.touch_project(proj_id)
                self._send_json(200, {"ok": True, "file": rel_file, "match_mode": how, "content": updated})
                return

            # 6. Create project from built-in/custom template, delete project, manage custom templates, or open local folder
            if path == "/api/projects/create":
                name = str(body.get("name", "未命名论文")).strip() or "未命名论文"
                tpl_id = str(body.get("template_id", "blank_article"))
                slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", name).strip("_") or "paper"
                proj_id = f"{slug}_{os.urandom(3).hex()}"
                pdir = ctx.store.projects_dir / proj_id
                pdir.mkdir(parents=True, exist_ok=True)

                custom_tpl = ctx.store.get_custom_template_dir(tpl_id)
                if custom_tpl:
                    cmeta, cfiles = custom_tpl
                    for src_fp in cfiles.rglob("*"):
                        if src_fp.is_file():
                            rel = src_fp.relative_to(cfiles)
                            dst = pdir / rel
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(src_fp, dst)
                    main_file = str(cmeta.get("main_file") or "main.tex")
                else:
                    tpl = TEMPLATES.get(tpl_id, TEMPLATES["blank_article"])
                    for fname, content in tpl["files"].items():
                        fp = pdir / fname
                        fp.parent.mkdir(parents=True, exist_ok=True)
                        fp.write_text(str(content), encoding="utf-8")
                    main_file = str(tpl["main_file"])

                proj = ctx.store.register_project(proj_id, name, pdir, main_file, tpl_id)
                ws_note = ""
                if body.get("sync_to_workspace"):
                    try:
                        ws_res = ctx.store.github_add_project_to_workspace(proj_id)
                        proj = ws_res.get("project") or proj
                        ws_note = str(ws_res.get("message") or "")
                    except Exception as exc:
                        ws_note = f"本地已建好，同步云端工作区失败：{exc}"
                self._send_json(200, {"project": proj, "workspace_note": ws_note})
                return

            m_proj_del = re.fullmatch(r"/api/projects/([^/]+)/delete", path)
            if m_proj_del:
                pid = m_proj_del.group(1)
                try:
                    res = ctx.store.delete_project(pid, delete_files=bool(body.get("delete_files")))
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(404, {"error": str(exc)})
                return

            if path == "/api/templates/import-folder":
                folder = str(body.get("folder_path", "")).strip()
                if not folder:
                    picked = _pick_local_folder_native("选择要添加到模板广场的本地 LaTeX 模板文件夹")
                    if not picked:
                        self._send_json(200, {"cancelled": True})
                        return
                    folder = picked
                try:
                    meta = ctx.store.import_custom_template_from_folder(
                        Path(folder),
                        name=str(body.get("name", "")).strip(),
                        description=str(body.get("description", "")).strip(),
                    )
                    self._send_json(200, {"ok": True, "template": meta, "templates": ctx.list_all_templates()})
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/templates/save-project":
                pid = str(body.get("project_id", "")).strip()
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                try:
                    meta = ctx.store.import_custom_template_from_folder(
                        Path(str(proj["path"])),
                        name=str(body.get("name", "")).strip() or f"{proj['name']}（模板）",
                        description=str(body.get("description", "")).strip(),
                        main_file_hint=str(proj.get("main_file") or "main.tex"),
                    )
                    self._send_json(200, {"ok": True, "template": meta, "templates": ctx.list_all_templates()})
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            m_tpl_del = re.fullmatch(r"/api/templates/([^/]+)/delete", path)
            if m_tpl_del:
                tid = m_tpl_del.group(1)
                try:
                    ctx.store.delete_custom_template(tid)
                    self._send_json(200, {"ok": True, "templates": ctx.list_all_templates()})
                except ValueError as exc:
                    self._send_json(404, {"error": str(exc)})
                return

            if path == "/api/projects/open-folder":
                folder = str(body.get("folder_path", "")).strip()
                if not folder:
                    picked = _pick_local_folder_native("选择包含 LaTeX 模板或论文的本地文件夹")
                    if not picked:
                        self._send_json(200, {"cancelled": True})
                        return
                    folder = picked
                pdir = Path(folder).expanduser().resolve()
                if not pdir.is_dir():
                    self._send_json(400, {"error": f"目录不存在: {pdir}"})
                    return
                # Auto-detect main .tex file (contains \documentclass)
                tex_files = sorted(pdir.glob("*.tex"))
                main_file = "main.tex"
                for tf in tex_files:
                    try:
                        if "\\documentclass" in tf.read_text(encoding="utf-8", errors="ignore"):
                            main_file = tf.name
                            break
                    except OSError:
                        pass
                if not (pdir / main_file).exists() and tex_files:
                    main_file = tex_files[0].name
                proj_id = f"local_{os.urandom(4).hex()}"
                proj = ctx.store.register_project(proj_id, pdir.name, pdir, main_file, "local")
                self._send_json(200, {"project": proj})
                return

            # 7. Export PDF to user-chosen location (or Reveal in Finder)
            if path == "/api/export-pdf":
                build_id = str(body.get("build_id", ""))
                bdir = (ctx.build_root / build_id).resolve()
                pdfs = list(bdir.glob("*.pdf")) if ctx.build_root.resolve() in bdir.parents else []
                if not pdfs:
                    self._send_json(404, {"error": "请先成功编译后再导出 PDF"})
                    return
                _reveal_file_in_os(pdfs[0])
                self._send_json(200, {"ok": True, "path": str(pdfs[0])})
                return

            # 7b. Upload clipboard / dropped image directly into project `figures/` folder
            m_up_img = re.fullmatch(r"/api/projects/([^/]+)/upload-image", path)
            if m_up_img:
                proj_id = m_up_img.group(1)
                proj = ctx.store.get_project(proj_id)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                b64_raw = str(body.get("data_base64") or "").strip()
                if not b64_raw:
                    self._send_json(400, {"error": "缺少图片数据"})
                    return
                if "," in b64_raw and b64_raw.startswith("data:"):
                    b64_raw = b64_raw.split(",", 1)[1]
                try:
                    img_bytes = base64.b64decode(b64_raw, validate=False)
                except Exception as exc:
                    self._send_json(400, {"error": f"图片解码失败：{exc}"})
                    return
                if len(img_bytes) == 0 or len(img_bytes) > 20 * 1024 * 1024:
                    self._send_json(400, {"error": "图片大小需在 1B ~ 20MB 之间"})
                    return

                ext = re.sub(r"[^a-zA-Z0-9]", "", str(body.get("ext") or "png").lower())
                if ext == "jpeg":
                    ext = "jpg"
                if ext not in {"png", "jpg", "webp", "pdf", "svg"}:
                    ext = "png"

                folder = re.sub(r"[^a-zA-Z0-9_-]", "", str(body.get("folder") or "figures")) or "figures"
                raw_name = str(body.get("filename") or "").strip()
                if raw_name:
                    stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(raw_name).stem).strip("_.-") or "fig"
                else:
                    stem = f"fig_{time.strftime('%Y%m%d_%H%M%S')}"

                proj_dir = Path(str(proj["path"]))
                fig_dir = _safe_project_file(proj_dir, folder)
                fig_dir.mkdir(parents=True, exist_ok=True)
                cand = fig_dir / f"{stem}.{ext}"
                idx = 2
                while cand.exists():
                    cand = fig_dir / f"{stem}_{idx}.{ext}"
                    idx += 1
                cand.write_bytes(img_bytes)
                rel_path = str(cand.relative_to(proj_dir)).replace("\\", "/")
                ctx.store.touch_project(proj_id)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "rel_path": rel_path,
                        "stem": cand.stem,
                        "size": len(img_bytes),
                        "files": _list_project_files(proj_dir),
                    },
                )
                return

            # 7c. Export clean submission / arXiv .zip archive (optional comment stripping + .bbl)
            m_exp_zip = re.fullmatch(r"/api/projects/([^/]+)/export-zip", path)
            if m_exp_zip:
                proj_id = m_exp_zip.group(1)
                proj = ctx.store.get_project(proj_id)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                strip_comments = bool(body.get("strip_comments", True))
                include_bbl = bool(body.get("include_bbl", True))
                reveal = bool(body.get("reveal", True))
                build_id = str(body.get("build_id") or "").strip()
                bdir: Optional[Path] = None
                if build_id:
                    cand = (ctx.build_root / build_id).resolve()
                    if ctx.build_root.resolve() in cand.parents and cand.is_dir():
                        bdir = cand
                res = export_submission_zip(
                    project_dir=Path(str(proj["path"])),
                    export_dir=ctx.export_root,
                    project_name=str(proj["name"]),
                    main_file=str(proj["main_file"]),
                    build_dir=bdir,
                    strip_comments=strip_comments,
                    include_bbl=include_bbl,
                )
                if reveal:
                    _reveal_file_in_os(Path(str(res["zip_path"])))
                self._send_json(200, res)
                return

            # 7d. Export Word (.docx) with Pandoc native editable OMML math (or pure-Python fallback)
            m_exp_docx = re.fullmatch(r"/api/projects/([^/]+)/export-docx", path)
            if m_exp_docx:
                proj_id = m_exp_docx.group(1)
                proj = ctx.store.get_project(proj_id)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                reveal = bool(body.get("reveal", True))
                res = export_word_docx(
                    project_dir=Path(str(proj["path"])),
                    export_dir=ctx.export_root,
                    project_name=str(proj["name"]),
                    main_file=str(proj.get("main_file") or "main.tex"),
                )
                if reveal and res.get("docx_path"):
                    _reveal_file_in_os(Path(str(res["docx_path"])))
                self._send_json(200, res)
                return

            # 8. Snapshots, Zero-Account iCloud/Folder Sync & Native Git Sync
            m_snap = re.fullmatch(r"/api/projects/([^/]+)/snapshots", path)
            if m_snap:
                msg = str(body.get("message", "手动保存快照"))
                snap = ctx.store.create_snapshot(m_snap.group(1), msg)
                self._send_json(200, {"snapshot": snap})
                return

            m_restore = re.fullmatch(r"/api/projects/([^/]+)/snapshots/([^/]+)/restore", path)
            if m_restore:
                res = ctx.store.restore_snapshot(m_restore.group(1), m_restore.group(2))
                self._send_json(200, res)
                return

            if path == "/api/sync/choose-folder":
                chosen = _pick_local_folder_native("选择本地同步目录")
                if not chosen:
                    self._send_json(200, {"cancelled": True})
                    return
                updated = ctx.store.update_settings({"sync": {"mode": "folder", "vault_path": chosen}})
                self._send_json(200, {"cancelled": False, "path": chosen, "settings": updated})
                return

            m_sync = re.fullmatch(r"/api/projects/([^/]+)/sync", path)
            if m_sync:
                direction = str(body.get("direction", "push"))
                vault_path = str(body.get("vault_path") or "").strip() or None
                if vault_path:
                    ctx.store.update_settings({"sync": {"vault_path": vault_path}})
                res = ctx.store.sync_project(m_sync.group(1), direction, vault_path=vault_path)
                self._send_json(200, res)
                return

            m_git_init = re.fullmatch(r"/api/projects/([^/]+)/git/init", path)
            if m_git_init:
                remote_url = str(body.get("remote_url") or "").strip()
                branch = str(body.get("branch") or "main").strip() or "main"
                res = ctx.store.git_init_or_bind(m_git_init.group(1), remote_url=remote_url, branch=branch)
                self._send_json(200, res)
                return

            m_git_push = re.fullmatch(r"/api/projects/([^/]+)/git/push", path)
            if m_git_push:
                msg = str(body.get("message") or "Update from Hachimitex")
                res = ctx.store.git_commit_and_push(m_git_push.group(1), message=msg)
                self._send_json(200, res)
                return

            m_git_pull = re.fullmatch(r"/api/projects/([^/]+)/git/pull", path)
            if m_git_pull:
                res = ctx.store.git_pull(m_git_pull.group(1))
                self._send_json(200, res)
                return

            # 9. GitHub Authentication (One-Click Web OAuth + PKCE / gh CLI / PAT / legacy Device Flow)
            if path == "/api/github/oauth/config":
                cid = body.get("client_id")
                proxy = body.get("oauth_proxy_url")
                self._send_json(
                    200,
                    ctx.store.set_github_oauth_config(
                        client_id=str(cid) if cid is not None else None,
                        oauth_proxy_url=str(proxy) if proxy is not None else None,
                    ),
                )
                return

            if path == "/api/github/oauth/web/start":
                cid_in = str(body.get("client_id") or "").strip()
                proxy_in = str(body.get("oauth_proxy_url") or "").strip().rstrip("/")
                if cid_in or proxy_in:
                    ctx.store.set_github_oauth_config(
                        client_id=cid_in or None,
                        oauth_proxy_url=proxy_in or None,
                    )
                gh_st = ctx.store.get_github_status(include_gh_cli=False)
                effective_cid = cid_in or str(gh_st.get("effective_client_id") or "")
                effective_proxy = proxy_in or str(gh_st.get("effective_oauth_proxy_url") or "")
                if not effective_cid or not effective_proxy:
                    self._send_json(
                        400,
                        {
                            "error": "请先填写 GitHub OAuth Client ID 与免费中转 Worker 地址（只需填一次，详见 deploy/github-oauth-worker/README.md）",
                            "needs_oauth_config": True,
                        },
                    )
                    return

                local_port = ctx.server_port
                if not local_port:
                    host_hdr = str(self.headers.get("Host") or "")
                    if ":" in host_hdr:
                        try:
                            local_port = int(host_hdr.rsplit(":", 1)[1])
                        except ValueError:
                            local_port = 0
                if not local_port:
                    local_port = 8765

                oauth_base = _safe_github_base(str(body.get("oauth_base") or ""), GITHUB_OAUTH_BASE)
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                flow = build_web_oauth_authorize_url(
                    client_id=effective_cid,
                    oauth_proxy_url=effective_proxy,
                    local_port=local_port,
                    oauth_base=oauth_base,
                )
                with ctx._oauth_lock:
                    # Prune stale sessions older than 10 minutes
                    now_ts = time.time()
                    stale = [k for k, v in ctx.pending_web_oauth.items() if now_ts - float(v.get("created_at", 0)) > 600]
                    for k in stale:
                        ctx.pending_web_oauth.pop(k, None)
                    ctx.pending_web_oauth[flow["state"]] = {
                        "code_verifier": flow["code_verifier"],
                        "redirect_uri": flow["redirect_uri"],
                        "oauth_proxy_url": effective_proxy,
                        "client_id": effective_cid,
                        "api_base": api_base,
                        "created_at": now_ts,
                        "status": "pending",
                        "github": None,
                        "error": None,
                    }
                if body.get("open_browser", True):
                    _open_external_url(flow["authorize_url"])
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "state": flow["state"],
                        "authorize_url": flow["authorize_url"],
                        "local_port": local_port,
                    },
                )
                return

            if path == "/api/github/oauth/web/cancel":
                st_key = str(body.get("state") or "").strip()
                if st_key:
                    with ctx._oauth_lock:
                        ctx.pending_web_oauth.pop(st_key, None)
                self._send_json(200, {"ok": True})
                return

            if path == "/api/github/client-id":
                cid = str(body.get("client_id") or "").strip()
                self._send_json(200, ctx.store.set_github_client_id(cid))
                return

            if path == "/api/github/oauth/start":
                cid = str(body.get("client_id") or "").strip()
                if cid:
                    ctx.store.set_github_client_id(cid)
                gh_st = ctx.store.get_github_status(include_gh_cli=False)
                effective_cid = cid or str(gh_st.get("effective_client_id") or "")
                oauth_base = _safe_github_base(str(body.get("oauth_base") or ""), GITHUB_OAUTH_BASE)
                if not effective_cid:
                    self._send_json(
                        400,
                        {
                            "error": "尚未配置 GitHub OAuth App Client ID（可在下方填入，或直接使用本机 gh / Token 一键登录）",
                            "needs_client_id": True,
                        },
                    )
                    return
                flow = start_device_flow(effective_cid, oauth_base=oauth_base)
                if body.get("open_browser", False):
                    _open_external_url(str(flow.get("verification_uri") or "https://github.com/login/device"))
                self._send_json(200, {"ok": True, "client_id": effective_cid, **flow})
                return

            if path == "/api/github/oauth/poll":
                cid = str(body.get("client_id") or "").strip()
                if not cid:
                    cid = str(ctx.store.get_github_status(include_gh_cli=False).get("effective_client_id") or "")
                dcode = str(body.get("device_code") or "").strip()
                oauth_base = _safe_github_base(str(body.get("oauth_base") or ""), GITHUB_OAUTH_BASE)
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                res = poll_device_flow(cid, dcode, oauth_base=oauth_base)
                if res.get("status") == "authorized":
                    tok = str(res["access_token"])
                    user_info = GitHubClient(tok, api_base=api_base).get_user()
                    gh_status = ctx.store.save_github_session(tok, user_info, auth_method="oauth_device", client_id=cid)
                    self._send_json(200, {"status": "authorized", "github": gh_status})
                else:
                    self._send_json(200, res)
                return

            if path == "/api/github/login/token":
                tok = str(body.get("token") or "").strip()
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                if not tok:
                    self._send_json(400, {"error": "请输入 GitHub Personal Access Token"})
                    return
                user_info = GitHubClient(tok, api_base=api_base).get_user()
                gh_status = ctx.store.save_github_session(tok, user_info, auth_method="token")
                self._send_json(200, {"ok": True, "github": gh_status})
                return

            if path == "/api/github/login/gh-cli":
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                tok = read_gh_cli_token()
                if not tok:
                    self._send_json(400, {"error": "未从本机 GitHub CLI (gh) 读取到有效登录态，请先运行 gh auth login 或使用其他登录方式"})
                    return
                user_info = GitHubClient(tok, api_base=api_base).get_user()
                gh_status = ctx.store.save_github_session(tok, user_info, auth_method="gh_cli")
                self._send_json(200, {"ok": True, "github": gh_status})
                return

            if path == "/api/github/logout":
                self._send_json(200, {"ok": True, "github": ctx.store.logout_github()})
                return

            m_gh_create = re.fullmatch(r"/api/projects/([^/]+)/github/create-and-sync", path)
            if m_gh_create:
                repo_name = str(body.get("repo_name") or "").strip()
                private = bool(body.get("private", True))
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                res = ctx.store.github_auto_create_and_sync(
                    m_gh_create.group(1),
                    repo_name=repo_name,
                    private=private,
                    api_base=api_base,
                )
                self._send_json(200, res)
                return

            if path == "/api/github/clone":
                clone_url = str(body.get("clone_url") or "").strip()
                repo_name = str(body.get("repo_name") or "").strip()
                display_name = str(body.get("display_name") or repo_name).strip()
                owner = str(body.get("owner") or "").strip()
                default_branch = str(body.get("default_branch") or "").strip()
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                res = ctx.store.github_clone_repo(
                    clone_url=clone_url,
                    repo_name=repo_name,
                    display_name=display_name,
                    owner=owner,
                    default_branch=default_branch,
                    api_base=api_base,
                )
                self._send_json(200, res)
                return

            if path == "/api/github/sync-all":
                self._send_json(200, ctx.store.github_sync_all_local())
                return

            if path == "/api/github/workspace/sync":
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                self._send_json(200, ctx.store.github_get_workspace(sync_local=True, api_base=api_base))
                return

            if path == "/api/github/workspace/open":
                folder = str(body.get("folder") or "").strip()
                display_name = str(body.get("name") or "").strip()
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                self._send_json(
                    200,
                    ctx.store.github_open_workspace_paper(folder=folder, display_name=display_name, api_base=api_base),
                )
                return

            m_gh_add_ws = re.fullmatch(r"/api/projects/([^/]+)/github/add-to-workspace", path)
            if m_gh_add_ws:
                folder_name = str(body.get("folder_name") or "").strip()
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                self._send_json(
                    200,
                    ctx.store.github_add_project_to_workspace(
                        m_gh_add_ws.group(1),
                        folder_name=folder_name,
                        api_base=api_base,
                    ),
                )
                return

            if path == "/api/github/import-url":
                repo_input = str(body.get("repo_url") or body.get("repo") or "").strip()
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                self._send_json(200, ctx.store.github_import_repo_url(repo_input, api_base=api_base))
                return

            # --- 9b. GitHub Single-Paper Collaboration, Smart Pull & Visual Conflict Resolution ---
            m_collab_share = re.fullmatch(r"/api/projects/([^/]+)/collab/share", path)
            if m_collab_share:
                repo_name = str(body.get("repo_name") or "").strip()
                raw_inv = body.get("invite_usernames")
                if isinstance(raw_inv, str):
                    invite_list = [u.strip() for u in re.split(r"[,，\s]+", raw_inv) if u.strip()]
                elif isinstance(raw_inv, list):
                    invite_list = [str(u).strip() for u in raw_inv if str(u).strip()]
                else:
                    invite_list = []
                perm = str(body.get("permission") or "push").strip()
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                res = share_project_as_collab_repo(
                    ctx.store,
                    m_collab_share.group(1),
                    repo_name=repo_name,
                    invite_usernames=invite_list,
                    permission=perm,
                    api_base=api_base,
                )
                self._send_json(200, res)
                return

            m_collab_inv = re.fullmatch(r"/api/projects/([^/]+)/collab/invite", path)
            if m_collab_inv:
                pid = m_collab_inv.group(1)
                st = ctx.store.git_status(pid)
                owner = str(st.get("github_owner") or "")
                repo = str(st.get("github_repo") or "")
                if not st.get("is_collab") or not owner or not repo:
                    self._send_json(400, {"error": "当前论文尚未开启独立协作库，请先点击「开启单篇共享协作」"})
                    return
                token, _ = ctx.store.resolve_github_token()
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                client = GitHubClient(token, api_base=api_base)
                res = client.invite_collaborator(
                    owner,
                    repo,
                    username=str(body.get("username") or ""),
                    permission=str(body.get("permission") or "push"),
                )
                self._send_json(200, res)
                return

            m_collab_rm = re.fullmatch(r"/api/projects/([^/]+)/collab/remove-collaborator", path)
            if m_collab_rm:
                pid = m_collab_rm.group(1)
                st = ctx.store.git_status(pid)
                owner = str(st.get("github_owner") or "")
                repo = str(st.get("github_repo") or "")
                if not st.get("is_collab") or not owner or not repo:
                    self._send_json(400, {"error": "当前项目不是共享协作仓库"})
                    return
                token, _ = ctx.store.resolve_github_token()
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                client = GitHubClient(token, api_base=api_base)
                self._send_json(200, client.remove_collaborator(owner, repo, str(body.get("username") or "")))
                return

            m_collab_cancel = re.fullmatch(r"/api/projects/([^/]+)/collab/cancel-invitation", path)
            if m_collab_cancel:
                pid = m_collab_cancel.group(1)
                st = ctx.store.git_status(pid)
                owner = str(st.get("github_owner") or "")
                repo = str(st.get("github_repo") or "")
                if not st.get("is_collab") or not owner or not repo:
                    self._send_json(400, {"error": "当前项目不是共享协作仓库"})
                    return
                token, _ = ctx.store.resolve_github_token()
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                client = GitHubClient(token, api_base=api_base)
                self._send_json(200, client.cancel_repo_invitation(owner, repo, int(body.get("invitation_id") or 0)))
                return

            m_collab_pull = re.fullmatch(r"/api/projects/([^/]+)/collab/pull", path)
            if m_collab_pull:
                self._send_json(200, collab_pull_smart(ctx.store, m_collab_pull.group(1)))
                return

            m_collab_res = re.fullmatch(r"/api/projects/([^/]+)/collab/resolve-conflicts", path)
            if m_collab_res:
                resolutions = body.get("resolutions") if isinstance(body.get("resolutions"), dict) else {}
                binary_choices = body.get("binary_choices") if isinstance(body.get("binary_choices"), dict) else {}
                self._send_json(
                    200,
                    resolve_merge_conflicts(
                        ctx.store,
                        m_collab_res.group(1),
                        resolutions={str(k): str(v) for k, v in resolutions.items()},
                        binary_choices={str(k): str(v) for k, v in binary_choices.items()},
                    ),
                )
                return

            m_collab_abort = re.fullmatch(r"/api/projects/([^/]+)/collab/abort-merge", path)
            if m_collab_abort:
                self._send_json(200, abort_merge(ctx.store, m_collab_abort.group(1)))
                return

            if path == "/api/collab/invitations/accept":
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                res = accept_invitation_and_open(
                    ctx.store,
                    invitation_id=int(body.get("invitation_id") or 0),
                    clone_url=str(body.get("clone_url") or ""),
                    repo_name=str(body.get("repo_name") or ""),
                    display_name=str(body.get("display_name") or ""),
                    owner=str(body.get("owner") or ""),
                    default_branch=str(body.get("default_branch") or ""),
                    api_base=api_base,
                )
                self._send_json(200, res)
                return

            if path == "/api/collab/invitations/decline":
                token, _ = ctx.store.resolve_github_token()
                api_base = _safe_github_base(str(body.get("api_base") or ""), GITHUB_API_BASE)
                client = GitHubClient(token, api_base=api_base)
                self._send_json(200, client.decline_invitation(int(body.get("invitation_id") or 0)))
                return

            # 10. In-app Lightweight Hot Updater (~150 KB incremental engine + UI update)
            # --- 10a. Pre-Submission Paper Health Check ---
            m_hc = re.fullmatch(r"/api/projects/([^/]+)/health-check", path)
            if m_hc:
                pid = m_hc.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                compile_log = str(body.get("compile_log") or "")
                res = run_paper_health_check(
                    Path(str(proj["path"])),
                    main_file=str(proj.get("main_file") or "main.tex"),
                    compile_log=compile_log,
                )
                self._send_json(200, res)
                return

            # --- 10b. Visual History Diff & One-Click Red/Blue latexdiff Revision PDF ---
            m_diff = re.fullmatch(r"/api/projects/([^/]+)/diff", path)
            if m_diff:
                pid = m_diff.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                rel_file = str(body.get("file") or proj["main_file"])
                source_kind = str(body.get("source_kind") or body.get("source_type") or "snapshot")
                ref_id = str(body.get("ref_id") or body.get("ref") or "").strip()
                target_ref = str(body.get("target_ref") or "").strip()
                cur_fp = _safe_project_file(Path(str(proj["path"])), rel_file)
                if source_kind == "git" and target_ref:
                    new_text = ctx.store.git_show_file(pid, target_ref, rel_file)
                else:
                    new_text = str(body.get("current_content")) if body.get("current_content") is not None else (_read_text_smart(cur_fp) if cur_fp.is_file() else "")
                if source_kind == "git":
                    try:
                        old_text = ctx.store.git_show_file(pid, ref_id, rel_file)
                    except ValueError:
                        if target_ref and ref_id.endswith("~1"):
                            old_text = ""
                        else:
                            raise
                else:
                    snap_files = ctx.store.get_snapshot_files(pid, ref_id)
                    if rel_file not in snap_files:
                        self._send_json(404, {"error": f"该快照中不包含文件 {rel_file}"})
                        return
                    old_text = str(snap_files[rel_file])
                diff_res = compute_visual_diff(old_text, new_text)
                diff_res["file"] = rel_file
                diff_res["old_text"] = old_text
                self._send_json(200, diff_res)
                return

            m_ldiff = re.fullmatch(r"/api/projects/([^/]+)/latexdiff-pdf", path)
            if m_ldiff:
                pid = m_ldiff.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                rel_file = str(body.get("file") or proj["main_file"])
                source_kind = str(body.get("source_kind") or body.get("source_type") or "snapshot")
                ref_id = str(body.get("ref_id") or body.get("ref") or "").strip()
                target_ref = str(body.get("target_ref") or "").strip()
                proj_dir = Path(str(proj["path"]))
                cur_fp = _safe_project_file(proj_dir, rel_file)
                if source_kind == "git" and target_ref:
                    new_tex = ctx.store.git_show_file(pid, target_ref, rel_file)
                else:
                    new_tex = str(body.get("current_content")) if body.get("current_content") is not None else (_read_text_smart(cur_fp) if cur_fp.is_file() else "")
                if source_kind == "git":
                    try:
                        old_tex = ctx.store.git_show_file(pid, ref_id, rel_file)
                    except ValueError:
                        if target_ref and ref_id.endswith("~1"):
                            old_tex = ""
                        else:
                            raise
                else:
                    snap_files = ctx.store.get_snapshot_files(pid, ref_id)
                    if rel_file not in snap_files:
                        self._send_json(404, {"error": f"该快照中不包含文件 {rel_file}"})
                        return
                    old_tex = str(snap_files[rel_file])
                diff_tex, diff_engine = generate_latexdiff_tex(old_tex, new_tex)
                settings = ctx.store.get_all_settings()["compiler"]
                build_res = compile_tex(
                    diff_tex,
                    proj_dir,
                    ctx.build_root,
                    rel_file,
                    str(settings.get("engine", "auto")),
                    True,
                    "diff",
                    ctx.pdfrender_bin,
                )
                self._send_json(
                    200,
                    {
                        "ok": bool(build_res.get("has_pdf")),
                        "diff_engine": diff_engine,
                        "build": build_res,
                        "error": build_res.get("error") if not build_res.get("has_pdf") else None,
                    },
                )
                return

            # --- 10c. Multi-File Long Paper: Global Search/Replace, File Ops, Set Main, Upload ---
            m_gsearch = re.fullmatch(r"/api/projects/([^/]+)/search", path)
            if m_gsearch:
                pid = m_gsearch.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                query = str(body.get("query") or "")
                if not query:
                    self._send_json(200, {"ok": True, "matches": [], "total_matches": 0})
                    return
                use_regex = bool(body.get("regex", False))
                case_sens = bool(body.get("case_sensitive", False))
                flags = 0 if case_sens else re.IGNORECASE
                try:
                    pat = re.compile(query if use_regex else re.escape(query), flags)
                except re.error as exc:
                    self._send_json(400, {"error": f"正则表达式语法错误：{exc}"})
                    return
                pdir = Path(str(proj["path"]))
                grouped = []
                total = 0
                for finfo in _list_project_files(pdir):
                    if not finfo.get("editable"):
                        continue
                    fp = pdir / str(finfo["path"])
                    try:
                        lines = _read_text_smart(fp).splitlines()
                    except OSError:
                        continue
                    hits = []
                    for ln, txt in enumerate(lines, 1):
                        m = pat.search(txt)
                        if m:
                            hits.append({"line": ln, "col": m.start() + 1, "preview": txt[:180]})
                            total += 1
                            if total >= 400:
                                break
                    if hits:
                        grouped.append({"file": finfo["path"], "hits": hits})
                    if total >= 400:
                        break
                self._send_json(200, {"ok": True, "matches": grouped, "total_matches": total})
                return

            m_greplace = re.fullmatch(r"/api/projects/([^/]+)/replace-all", path)
            if m_greplace:
                pid = m_greplace.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                query = str(body.get("query") or "")
                replacement = str(body.get("replacement") or "")
                if not query:
                    self._send_json(400, {"error": "请输入要查找的内容"})
                    return
                use_regex = bool(body.get("regex", False))
                case_sens = bool(body.get("case_sensitive", False))
                flags = 0 if case_sens else re.IGNORECASE
                try:
                    pat = re.compile(query if use_regex else re.escape(query), flags)
                except re.error as exc:
                    self._send_json(400, {"error": f"正则表达式语法错误：{exc}"})
                    return
                ctx.store.create_snapshot(pid, f"全局替换前备份: {query[:24]}")
                pdir = Path(str(proj["path"]))
                changed_files = []
                total_repl = 0
                for finfo in _list_project_files(pdir):
                    if not finfo.get("editable"):
                        continue
                    fp = pdir / str(finfo["path"])
                    orig = _read_text_smart(fp)
                    new_txt, cnt = pat.subn(replacement if use_regex else (lambda _m: replacement), orig)
                    if cnt > 0:
                        fp.write_text(new_txt, encoding="utf-8")
                        changed_files.append({"file": finfo["path"], "count": cnt})
                        total_repl += cnt
                ctx.store.touch_project(pid)
                self._send_json(200, {"ok": True, "changed_files": changed_files, "total_replacements": total_repl})
                return

            m_frename = re.fullmatch(r"/api/projects/([^/]+)/file/rename", path)
            if m_frename:
                pid = m_frename.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                pdir = Path(str(proj["path"]))
                old_rel = str(body.get("old_path") or "").strip().replace("\\", "/")
                new_rel = str(body.get("new_path") or "").strip().replace("\\", "/")
                if not old_rel or not new_rel:
                    self._send_json(400, {"error": "缺少文件名"})
                    return
                old_fp = _safe_project_file(pdir, old_rel)
                new_fp = _safe_project_file(pdir, new_rel)
                if not old_fp.exists():
                    self._send_json(404, {"error": f"源文件不存在：{old_rel}"})
                    return
                if new_fp.exists():
                    self._send_json(400, {"error": f"目标文件已存在：{new_rel}"})
                    return
                new_fp.parent.mkdir(parents=True, exist_ok=True)
                old_fp.rename(new_fp)
                if str(proj.get("main_file")) == old_rel and new_rel.endswith(".tex"):
                    ctx.store.set_project_main_file(pid, new_rel)
                ctx.store.touch_project(pid)
                self._send_json(
                    200,
                    {"ok": True, "new_path": new_rel, "project": ctx.store.get_project(pid), "files": _list_project_files(pdir)},
                )
                return

            m_fdel = re.fullmatch(r"/api/projects/([^/]+)/file/delete", path)
            if m_fdel:
                pid = m_fdel.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                pdir = Path(str(proj["path"]))
                rel = str(body.get("path") or "").strip().replace("\\", "/")
                fp = _safe_project_file(pdir, rel)
                if not fp.is_file():
                    self._send_json(404, {"error": f"文件不存在：{rel}"})
                    return
                ctx.store.create_snapshot(pid, f"删除文件前备份: {rel}")
                fp.unlink()
                ctx.store.touch_project(pid)
                self._send_json(200, {"ok": True, "files": _list_project_files(pdir)})
                return

            m_frev = re.fullmatch(r"/api/projects/([^/]+)/file/reveal", path)
            if m_frev:
                pid = m_frev.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                pdir = Path(str(proj["path"]))
                rel = str(body.get("path") or "").strip().replace("\\", "/")
                fp = _safe_project_file(pdir, rel) if rel else pdir
                _reveal_file_in_os(fp)
                self._send_json(200, {"ok": True})
                return

            m_mkdir = re.fullmatch(r"/api/projects/([^/]+)/mkdir", path)
            if m_mkdir:
                pid = m_mkdir.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                pdir = Path(str(proj["path"]))
                folder = str(body.get("folder") or body.get("rel_path") or "").strip().replace("\\", "/").strip("/")
                if not folder:
                    self._send_json(400, {"error": "请输入文件夹名称"})
                    return
                target = _safe_project_file(pdir, folder)
                target.mkdir(parents=True, exist_ok=True)
                self._send_json(200, {"ok": True, "folder": folder, "files": _list_project_files(pdir)})
                return

            m_setmain = re.fullmatch(r"/api/projects/([^/]+)/set-main", path)
            if m_setmain:
                pid = m_setmain.group(1)
                main_file = str(body.get("main_file") or "").strip()
                updated_proj = ctx.store.set_project_main_file(pid, main_file)
                self._send_json(200, {"ok": True, "project": updated_proj})
                return

            m_upfile = re.fullmatch(r"/api/projects/([^/]+)/upload-file", path)
            if m_upfile:
                pid = m_upfile.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                rel = str(body.get("rel_path") or body.get("filename") or "").strip().replace("\\", "/").lstrip("/")
                b64_raw = str(body.get("data_base64") or "").strip()
                if not rel or not b64_raw:
                    self._send_json(400, {"error": "缺少文件名或内容"})
                    return
                if "," in b64_raw and b64_raw.startswith("data:"):
                    b64_raw = b64_raw.split(",", 1)[1]
                raw_bytes = base64.b64decode(b64_raw, validate=False)
                if len(raw_bytes) > 25 * 1024 * 1024:
                    self._send_json(400, {"error": "单文件不能超过 25 MB"})
                    return
                pdir = Path(str(proj["path"]))
                dest = _safe_project_file(pdir, rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(raw_bytes)
                ctx.store.touch_project(pid)
                self._send_json(200, {"ok": True, "rel_path": rel, "files": _list_project_files(pdir)})
                return

            # --- 10d. Project Comments & TODOs ---
            m_addcmt = re.fullmatch(r"/api/projects/([^/]+)/comments", path)
            if m_addcmt:
                pid = m_addcmt.group(1)
                if not ctx.store.get_project(pid):
                    self._send_json(404, {"error": "项目不存在"})
                    return
                cmt = ctx.store.add_comment(
                    pid,
                    file_path=str(body.get("file_path") or "main.tex"),
                    line=int(body.get("line") or 1),
                    quote=str(body.get("quote") or ""),
                    note=str(body.get("note") or body.get("content") or ""),
                )
                self._send_json(200, {"ok": True, "comment": cmt})
                return

            m_togcmt = re.fullmatch(r"/api/projects/([^/]+)/comments/([^/]+)/toggle", path)
            if m_togcmt:
                self._send_json(200, ctx.store.toggle_comment(m_togcmt.group(1), m_togcmt.group(2)))
                return

            m_delcmt = re.fullmatch(r"/api/projects/([^/]+)/comments/([^/]+)/delete", path)
            if m_delcmt:
                self._send_json(200, ctx.store.delete_comment(m_delcmt.group(1), m_delcmt.group(2)))
                return

            # --- 10e. Local Zotero Library & Better BibTeX Sync ---
            if path == "/api/zotero/items":
                source_path = str(body.get("path") or "").strip()
                query = str(body.get("query") or "").strip()
                coll_id = body.get("collection_id")
                if not source_path:
                    det = detect_zotero_sources()
                    source_path = str(det.get("sqlite_path") or "") or (
                        det["bib_files"][0]["path"] if det.get("bib_files") else ""  # type: ignore[index]
                    )
                if not source_path:
                    self._send_json(404, {"error": "本机未检测到 Zotero 数据库或 .bib 导出文件，请手动填入 .bib 文件路径"})
                    return
                sp = Path(source_path).expanduser().resolve()
                if sp.suffix.lower() == ".bib":
                    res = read_external_bib_file(sp, query=query)
                else:
                    res = read_zotero_sqlite(
                        sp,
                        query=query,
                        collection_id=int(coll_id) if (coll_id is not None and str(coll_id).strip() != "") else None,
                    )
                self._send_json(200, res)
                return

            m_zsync = re.fullmatch(r"/api/projects/([^/]+)/zotero/sync", path)
            if m_zsync:
                pid = m_zsync.group(1)
                proj = ctx.store.get_project(pid)
                if not proj:
                    self._send_json(404, {"error": "项目不存在"})
                    return
                entries = body.get("entries") if isinstance(body.get("entries"), list) else []
                target_bib = str(body.get("bib_file") or "refs.bib").strip() or "refs.bib"
                pdir = Path(str(proj["path"]))
                main_f = str(proj.get("main_file") or "main.tex")
                existing_bib = list_project_bib_entries(pdir, main_f)
                existing_keys = {str(e.get("key") or "") for e in existing_bib.get("entries", [])}
                added_cnt = 0
                skipped_cnt = 0
                for ent in entries:
                    if not isinstance(ent, dict) or not ent.get("bibtex"):
                        continue
                    ent_key = str(ent.get("key") or "").strip()
                    if ent_key and ent_key in existing_keys:
                        skipped_cnt += 1
                        continue
                    r = add_bibtex_entry_to_project(
                        pdir,
                        bibtex=str(ent["bibtex"]),
                        bib_file=target_bib,
                        main_file=main_f,
                        title=str(ent.get("title") or ""),
                        doi=str(ent.get("doi") or ""),
                    )
                    if r.get("added"):
                        added_cnt += 1
                        if r.get("cite_key"):
                            existing_keys.add(str(r["cite_key"]))
                    else:
                        skipped_cnt += 1
                ctx.store.touch_project(pid)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "bib_file": target_bib,
                        "added": added_cnt,
                        "skipped": skipped_cnt,
                        "message": f"已从 Zotero 同步 {added_cnt} 篇新文献至 {target_bib}" + (f"（跳过 {skipped_cnt} 篇已存在）" if skipped_cnt else ""),
                    },
                )
                return

            # 10. In-app Lightweight Hot Updater (~150 KB incremental engine + UI update)
            if path == "/api/update/apply":
                tag = str(body.get("tag") or "").strip()
                res = download_and_apply_hot_update(ctx.data_dir, current_version=APP_VERSION, tag=tag)
                self._send_json(200, res)
                return

            if path == "/api/update/relaunch":
                cb = getattr(ctx, "relaunch_callback", None)
                if callable(cb):
                    self._send_json(200, {"ok": True, "relaunching": True})
                    threading.Timer(0.25, cb).start()
                    return
                self._send_json(200, {"ok": True, "relaunching": False})
                return

            if path == "/api/open-url":
                url = str(body.get("url") or "").strip()
                ok = _open_external_url(url)
                self._send_json(200 if ok else 400, {"ok": ok})
                return

            self._send_json(404, {"error": f"Unknown POST endpoint: {path}"})

    return Handler


def run_server(host: str, port: int, app_root: Path, data_dir: Path, pdfrender_bin: Optional[Path]) -> None:
    ctx = AppContext(app_root=app_root, data_dir=data_dir, pdfrender_bin=pdfrender_bin)
    server = ThreadingHTTPServer((host, port), make_handler(ctx))
    actual_port = server.server_address[1]
    ctx.server_port = actual_port
    # Print ready beacon so native Swift desktop shell knows exact port immediately
    print(f"HACHIMITEX_READY http://{host}:{actual_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _migrate_legacy_data_dir(target_dir: Path) -> None:
    """Preserve user settings/projects if upgrading from legacy ~/.lingotex-studio."""
    legacy_dir = Path.home() / ".lingotex-studio"
    if target_dir.exists() or not legacy_dir.exists():
        return
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        legacy_db = legacy_dir / "lingotex.db"
        if legacy_db.exists():
            shutil.copy2(legacy_db, target_dir / "hachimitex.db")
        legacy_projs = legacy_dir / "projects"
        if legacy_projs.exists():
            shutil.copytree(legacy_projs, target_dir / "projects", dirs_exist_ok=True)
    except OSError:
        pass


def main() -> None:
    default_data = Path.home() / ".hachimitex"
    parser = argparse.ArgumentParser(description="Hachimitex Engine Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--app-root", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--data-dir", default=str(default_data))
    parser.add_argument("--pdfrender", default="")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    if data_dir == default_data:
        _migrate_legacy_data_dir(data_dir)

    pdfrender = Path(args.pdfrender) if args.pdfrender else None
    if not pdfrender:
        candidate = Path(args.app_root) / "desktop" / "bin" / "pdfrender"
        if candidate.exists():
            pdfrender = candidate

    run_server(args.host, args.port, Path(args.app_root), data_dir, pdfrender)


if __name__ == "__main__":
    main()
