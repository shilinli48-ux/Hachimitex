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
from .compiler import compile_tex, detect_engines
from .exporter import export_submission_zip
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
from .linter import lint_latex
from .llm import LLMClient, LLMConfig
from .packages import analyze_packages, inject_missing_packages
from .parser import parse_latex
from .sync import WorkspaceStore
from .synctex import forward_sync, inverse_sync
from .templates import TEMPLATES
from .updater import check_for_updates, download_and_apply_hot_update
from .version import APP_VERSION


class AppContext:
    def __init__(self, app_root: Path, data_dir: Path, pdfrender_bin: Optional[Path] = None) -> None:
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
        self._bootstrap_templates()

    def _bootstrap_templates(self) -> None:
        """Seed the 3 built-in real templates on first run so the user can test immediately.
        Register in reverse order so `ieee_conference` (clean compiling paper) has the newest timestamp and opens first.
        """
        existing = {p["id"] for p in self.store.list_projects()}
        for tpl_id, tpl in reversed(list(TEMPLATES.items())):
            if tpl_id in existing:
                continue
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
                        "settings": ctx.store.get_all_settings(),
                        "templates": [
                            {"id": t["id"], "name": t["name"], "description": t["description"]}
                            for t in TEMPLATES.values()
                        ],
                    },
                )
                return

            if path == "/api/update/check":
                self._send_json(200, check_for_updates(ctx.data_dir, current_version=APP_VERSION))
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

            m_export = re.fullmatch(r"/api/exports/([^/]+\.zip)", path)
            if m_export:
                zfp = (ctx.export_root / m_export.group(1)).resolve()
                if ctx.export_root.resolve() not in zfp.parents or not zfp.is_file():
                    self._send_json(404, {"error": "导出包不存在"})
                    return
                self._send_bytes(
                    200,
                    zfp.read_bytes(),
                    "application/zip",
                    cache="no-store",
                    extra_headers={"Content-Disposition": f'attachment; filename="{zfp.name}"'},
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
                    src_res = compile_tex(
                        source,
                        proj_dir,
                        ctx.build_root,
                        main_file,
                        engine_pref,
                        auto_pkgs,
                        "src",
                        ctx.pdfrender_bin,
                    )
                    self._send_json(200, {"source_build": src_res, "target_build": None, "translation": None})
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

            # 6. Create project from template or Open existing local LaTeX folder!
            if path == "/api/projects/create":
                name = str(body.get("name", "未命名论文")).strip() or "未命名论文"
                tpl_id = str(body.get("template_id", "ieee_conference"))
                tpl = TEMPLATES.get(tpl_id, TEMPLATES["ieee_conference"])
                slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", name).strip("_") or "paper"
                proj_id = f"{slug}_{os.urandom(3).hex()}"
                pdir = ctx.store.projects_dir / proj_id
                pdir.mkdir(parents=True, exist_ok=True)
                for fname, content in tpl["files"].items():
                    (pdir / fname).write_text(str(content), encoding="utf-8")
                proj = ctx.store.register_project(proj_id, name, pdir, str(tpl["main_file"]), tpl_id)
                self._send_json(200, {"project": proj})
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
