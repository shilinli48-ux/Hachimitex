"""Cross-Platform / Windows Standalone Desktop Shell for Hachimitex.

Starts the local Hachimitex HTTP engine in-process on 127.0.0.1:0, then opens a
clean standalone app window (no browser tabs or URL bar):
  1. Native Windows Edge WebView2 window via `pywebview` (owns window lifecycle in-process)
  2. Microsoft Edge / Chrome `--app=` standalone window with smart Edge-handoff heartbeat
     protection (prevents Edge Startup Boost / existing-process handoff from prematurely
     shutting down the local 127.0.0.1 HTTP server!)
  3. Default system browser fallback with heartbeat lifecycle
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Optional


def _resolve_app_root() -> Path:
    # Support PyInstaller frozen bundle (`sys._MEIPASS`) and normal source checkout
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


APP_ROOT = _resolve_app_root()
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))


def _setup_windowed_stdio(data_dir: Path) -> None:
    """In PyInstaller `--windowed` mode on Windows, sys.stdout/sys.stderr are None.

    Redirect them to ~/.hachimitex/win_app.log so print() / traceback never crash
    with AttributeError and startup diagnostics are always recorded.
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    log_path = data_dir / "win_app.log"
    if sys.stdout is None or sys.stderr is None:
        try:
            fh = open(log_path, "a", encoding="utf-8", buffering=1)
            if sys.stdout is None:
                sys.stdout = fh  # type: ignore[assignment]
            if sys.stderr is None:
                sys.stderr = fh  # type: ignore[assignment]
        except OSError:
            pass


def _wait_for_port(port: int, timeout: float = 5.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.4):
                return True
        except OSError:
            time.sleep(0.05)
    return False


def _find_edge_or_chrome() -> Optional[str]:
    if sys.platform == "win32":
        prog = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            os.path.join(prog86, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(prog, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(prog, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(prog86, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(local, "Google", "Chrome", "Application", "chrome.exe"),
        ]
        for c in candidates:
            if c and os.path.isfile(c):
                return c
        return shutil.which("msedge") or shutil.which("chrome")
    return shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("microsoft-edge")


def _wait_until_browser_closes(ctx: object) -> None:
    """Keep the local 127.0.0.1 server alive when Edge/Chrome hands off to an existing process.

    - Allows up to 90s for the browser window to finish initial page load.
    - Once connected, stays alive as long as the page pings every ~8s.
    - Exits cleanly ~4s after `pagehide` beacon (tolerates F5 reloads!) or after 45s idle.
    """
    start_ts = time.time()
    while True:
        time.sleep(1.0)
        now = time.time()
        connected = bool(getattr(ctx, "has_client_connected", False))
        last_act = float(getattr(ctx, "last_activity", start_ts))
        closed_at = getattr(ctx, "window_closed_at", None)

        if not connected:
            if now - start_ts > 90.0:
                return
            continue

        if closed_at is not None and (now - float(closed_at)) >= 4.0:
            return

        if (now - last_act) >= 45.0:
            return


def _run_self_test(ctx: object, url: str, data_dir: Path) -> int:
    """Headless smoke test run during Windows CI to guarantee the frozen .exe serves 127.0.0.1 cleanly."""
    report: dict = {"ok": False, "url": url, "app_root": str(APP_ROOT)}
    try:
        import fitz  # type: ignore  # noqa: F401
        report["pymupdf"] = True
    except Exception as exc:
        report["pymupdf"] = False
        report["pymupdf_error"] = str(exc)

    try:
        import webview  # type: ignore
        report["pywebview"] = getattr(webview, "__version__", "installed")
    except Exception as exc:
        report["pywebview"] = False
        report["pywebview_error"] = str(exc)

    try:
        # Bypass any Windows system proxy when probing 127.0.0.1
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{url}/", timeout=5) as r1:
            html_bytes = r1.read()
            report["index_status"] = r1.status
            report["index_bytes"] = len(html_bytes)
        with opener.open(f"{url}/api/ping", timeout=5) as r2:
            report["ping"] = json.loads(r2.read().decode("utf-8"))
        with opener.open(f"{url}/api/status", timeout=5) as r3:
            st = json.loads(r3.read().decode("utf-8"))
            report["status_ok"] = bool(st.get("ok"))
            report["pdfrender"] = bool(st.get("pdfrender"))
            report["tectonic_bundled"] = bool((st.get("engines") or {}).get("tectonic_bundled"))
            report["synctex_builtin"] = (st.get("engines") or {}).get("synctex_builtin")

        report["ok"] = (
            report.get("index_status") == 200
            and report.get("index_bytes", 0) > 1000
            and bool(report.get("status_ok"))
            and bool(report.get("pdfrender"))
            and bool(report.get("tectonic_bundled"))
        )
    except Exception as exc:
        report["error"] = f"{exc}\n{traceback.format_exc()}"

    out_path = data_dir / "self_test.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1


def main() -> None:
    data_dir = Path.home() / ".hachimitex"
    _setup_windowed_stdio(data_dir)

    from engine.server import AppContext, _migrate_legacy_data_dir, make_handler

    _migrate_legacy_data_dir(data_dir)

    for cand_bin in (APP_ROOT / "bin", APP_ROOT / "desktop" / "bin"):
        if cand_bin.is_dir():
            os.environ.setdefault("HACHIMITEX_BUNDLED_BIN_DIR", str(cand_bin))
            break

    pdfrender = APP_ROOT / "desktop" / "bin" / "pdfrender"
    if not (sys.platform == "darwin" and pdfrender.exists()):
        pdfrender = None

    ctx = AppContext(app_root=APP_ROOT, data_dir=data_dir, pdfrender_bin=pdfrender)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(ctx))
    port = server.server_address[1]
    ctx.server_port = port
    url = f"http://127.0.0.1:{port}"

    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    _wait_for_port(port, timeout=5.0)

    if "--self-test" in sys.argv:
        code = _run_self_test(ctx, url, data_dir)
        server.shutdown()
        server.server_close()
        sys.exit(code)

    try:
        # Tier 1: Native Windows Edge WebView2 window via pywebview (in-process window!)
        try:
            import webview  # type: ignore

            storage_dir = data_dir / "webview_storage"
            storage_dir.mkdir(parents=True, exist_ok=True)
            webview.create_window(
                "Hachimitex",
                url,
                width=1440,
                height=900,
                min_size=(1060, 660),
                text_select=True,
            )
            if sys.platform == "win32":
                webview.start(gui="edgechromium", private_mode=False, storage_path=str(storage_dir))
            else:
                webview.start(private_mode=False, storage_path=str(storage_dir))
            return
        except Exception as exc:
            print(f"[Hachimitex] pywebview unavailable, falling back to Edge/Chrome App Mode: {exc}")

        # Tier 2: Edge / Chrome standalone App Mode window (with handoff & proxy-bypass protection!)
        browser_bin = _find_edge_or_chrome()
        if browser_bin:
            profile_dir = data_dir / "webview_profile"
            profile_dir.mkdir(parents=True, exist_ok=True)
            cmd = [
                browser_bin,
                f"--app={url}",
                "--new-window",
                "--window-size=1440,900",
                f"--user-data-dir={profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-mode",
                "--proxy-bypass-list=127.0.0.1;localhost;<-loopback>",
            ]
            t_launch = time.time()
            proc = subprocess.Popen(cmd)
            proc.wait()
            elapsed = time.time() - t_launch
            # Crucial fix: On Windows 10/11, msedge.exe with Startup Boost or an existing Edge
            # session often hands the window off and exits the launcher process in <1s!
            # Keep the 127.0.0.1 server alive until the actual UI window closes.
            if elapsed < 6.0 or (
                ctx.has_client_connected
                and ctx.window_closed_at is None
                and (time.time() - ctx.last_activity) < 15.0
            ):
                _wait_until_browser_closes(ctx)
            return

        # Tier 3: Fallback to system default browser
        print(f"Hachimitex running at {url}")
        webbrowser.open(url)
        _wait_until_browser_closes(ctx)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
