"""Cross-Platform / Windows Standalone Desktop Shell for Hachimitex.

Starts the local Hachimitex HTTP engine in-process on 127.0.0.1:0, then opens a
clean standalone app window (no browser tabs or URL bar):
  1. Native Edge WebView2 window if `pywebview` is installed
  2. Microsoft Edge / Chrome `--app=` standalone window (pre-installed on Windows 10/11)
  3. Default system browser fallback
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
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

from engine.server import AppContext, _migrate_legacy_data_dir, make_handler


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


def main() -> None:
    data_dir = Path.home() / ".hachimitex"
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

    try:
        # Tier 1: Native WebView2 window via pywebview (if installed)
        try:
            import webview  # type: ignore

            webview.create_window(
                "Hachimitex",
                url,
                width=1440,
                height=900,
                min_size=(1060, 660),
            )
            webview.start()
            return
        except ImportError:
            pass

        # Tier 2: Edge / Chrome standalone App Mode window (zero dependencies on Windows 10/11!)
        browser_bin = _find_edge_or_chrome()
        if browser_bin:
            profile_dir = data_dir / "webview_profile"
            profile_dir.mkdir(parents=True, exist_ok=True)
            cmd = [
                browser_bin,
                f"--app={url}",
                "--window-size=1440,900",
                f"--user-data-dir={profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
            ]
            kwargs = {}
            if sys.platform == "win32":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            proc = subprocess.Popen(cmd, **kwargs)
            proc.wait()
            return

        # Tier 3: Fallback to system default browser
        print(f"Hachimitex running at {url} (press Ctrl+C to quit)")
        webbrowser.open(url)
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
