"""In-App Lightweight Hot Updater (~150 KB engine + UI incremental bundle).

Checks https://hachimitex.pages.dev/api/latest-release (edge-cached, with GitHub API fallback),
downloads `Hachimitex-HotUpdate.zip` via the Cloudflare edge-accelerated `/dl/` proxy,
validates all Python files with `ast.parse` and required UI files in a staging directory,
then atomically activates `~/.hachimitex/app_override/`.
"""

from __future__ import annotations

import ast
import io
import json
import platform
import shutil
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .version import (
    APP_VERSION,
    GITHUB_RELEASE_API,
    HOT_UPDATE_ASSET_NAME,
    UPDATE_CHECK_URL,
    UPDATE_DOWNLOAD_BASE,
    WEBSITE_URL,
    is_newer_version,
    parse_version,
)

REQUIRED_FILES = (
    "VERSION",
    "engine/__init__.py",
    "engine/server.py",
    "engine/version.py",
    "ui/index.html",
    "ui/app.js",
    "ui/reference.js",
    "ui/styles.css",
)


def get_override_dir(data_dir: Path) -> Path:
    return data_dir / "app_override"


def read_override_version(data_dir: Path) -> Optional[str]:
    ov = get_override_dir(data_dir)
    vf = ov / "VERSION"
    if not vf.is_file():
        return None
    try:
        v = vf.read_text(encoding="utf-8").strip().lstrip("vV")
        return v if parse_version(v) != (0, 0, 0) else None
    except OSError:
        return None


def _http_get_bytes(url: str, timeout: int = 20, headers: Optional[Dict[str, str]] = None) -> bytes:
    hdrs = {"User-Agent": f"Hachimitex/{APP_VERSION}"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs, method="GET")
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.read()


def _detect_platform_tag() -> Tuple[str, str]:
    """Return coarse `(os_name, arch)` tuple like `('mac', 'arm64')` or `('win', 'x64')`."""
    if sys.platform == "darwin":
        os_name = "mac"
    elif sys.platform == "win32":
        os_name = "win"
    else:
        os_name = "linux"
    mach = (platform.machine() or "").lower()
    if mach in ("arm64", "aarch64"):
        arch = "arm64"
    elif mach in ("x86_64", "amd64", "x64"):
        arch = "x64"
    else:
        arch = mach[:16] or "unknown"
    return os_name, arch


def fetch_latest_release_info(
    timeout: int = 12,
    client_id: Optional[str] = None,
    app_version: Optional[str] = None,
    telemetry_enabled: bool = True,
) -> Dict[str, object]:
    """Query edge-cached website API first (piggybacking anonymous version/OS count if enabled),
    falling back to GitHub Releases API (never sends client_id to GitHub).
    """
    primary_url = UPDATE_CHECK_URL
    cid = (client_id or "").strip()
    if telemetry_enabled and cid:
        os_name, arch = _detect_platform_tag()
        qs = urllib.parse.urlencode(
            {
                "v": (app_version or APP_VERSION).strip(),
                "os": os_name,
                "arch": arch,
                "cid": cid,
            }
        )
        sep = "&" if "?" in primary_url else "?"
        primary_url = f"{primary_url}{sep}{qs}"

    errors: List[str] = []
    for url in (primary_url, GITHUB_RELEASE_API):
        try:
            raw = _http_get_bytes(url, timeout=timeout, headers={"Accept": "application/vnd.github+json"})
            data = json.loads(raw.decode("utf-8", errors="replace"))
            if isinstance(data, dict) and data.get("tag_name"):
                return data
            if isinstance(data, dict) and data.get("pending"):
                errors.append("版本列表正在同步中")
        except Exception as exc:
            errors.append(f"{url}: {exc}")
    raise ValueError(f"无法连接更新服务器，请检查网络连接（{errors[0] if errors else '未知错误'}）")


def check_for_updates(
    data_dir: Path,
    current_version: str = APP_VERSION,
    client_id: Optional[str] = None,
    telemetry_enabled: bool = True,
) -> Dict[str, object]:
    """Compare local running version & staged override against latest published release."""
    override_ver = read_override_version(data_dir)
    effective_installed = override_ver if (override_ver and is_newer_version(override_ver, current_version)) else current_version
    rel = fetch_latest_release_info(
        client_id=client_id,
        app_version=effective_installed,
        telemetry_enabled=telemetry_enabled,
    )
    latest_tag = str(rel.get("tag_name") or "").strip()
    latest_ver = latest_tag.lstrip("vV")

    assets = rel.get("assets") if isinstance(rel.get("assets"), list) else []
    hot_asset = None
    for a in assets:
        if isinstance(a, dict) and str(a.get("name") or "") == HOT_UPDATE_ASSET_NAME:
            hot_asset = a
            break

    has_update = is_newer_version(latest_ver, effective_installed)
    pending_restart = bool(override_ver and is_newer_version(override_ver, current_version))

    hot_urls: List[str] = []
    if hot_asset:
        hot_urls.append(f"{UPDATE_DOWNLOAD_BASE}/{HOT_UPDATE_ASSET_NAME}?tag={urllib.parse.quote(latest_tag)}")
        dl = str(hot_asset.get("browser_download_url") or "").strip()
        if dl:
            hot_urls.append(dl)

    return {
        "ok": True,
        "current_version": current_version,
        "installed_version": effective_installed,
        "pending_restart": pending_restart,
        "latest_tag": latest_tag,
        "latest_version": latest_ver,
        "has_update": has_update,
        "published_at": str(rel.get("published_at") or ""),
        "release_url": str(rel.get("html_url") or f"{WEBSITE_URL}"),
        "website_url": WEBSITE_URL,
        "hot_update_available": bool(hot_asset),
        "hot_update_size": int(hot_asset.get("size") or 0) if hot_asset else 0,
        "hot_update_urls": hot_urls,
        "notes": str(rel.get("body") or "")[:1800],
    }


def apply_hot_update_bytes(zip_bytes: bytes, data_dir: Path, expected_version: str = "") -> Dict[str, object]:
    """Validate and atomically install a `Hachimitex-HotUpdate.zip` bundle into `data_dir/app_override`."""
    stage_dir = data_dir / "app_override_stage"
    backup_dir = data_dir / "app_override_prev"
    target_dir = get_override_dir(data_dir)

    if stage_dir.exists():
        shutil.rmtree(stage_dir, ignore_errors=True)
    stage_dir.mkdir(parents=True, exist_ok=True)

    try:
        stage_resolved = stage_dir.resolve()
        extracted_files = 0
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                rel = Path(member.filename)
                if rel.is_absolute() or ".." in rel.parts:
                    continue
                dest = (stage_dir / rel).resolve()
                if stage_resolved not in dest.parents and dest != stage_resolved:
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as sf, open(dest, "wb") as df:
                    shutil.copyfileobj(sf, df)
                extracted_files += 1

        # Verify all critical files exist
        missing = [req for req in REQUIRED_FILES if not (stage_dir / req).is_file()]
        if missing:
            raise ValueError(f"增量更新包不完整，缺少文件：{', '.join(missing)}")

        new_ver = (stage_dir / "VERSION").read_text(encoding="utf-8").strip().lstrip("vV")
        if parse_version(new_ver) == (0, 0, 0):
            raise ValueError(f"更新包版本号无效：{new_ver!r}")
        if expected_version and parse_version(new_ver) < parse_version(expected_version):
            raise ValueError(f"更新包版本 ({new_ver}) 低于预期 ({expected_version})")

        # Syntax-check every Python module in engine/ before activating!
        for py_file in (stage_dir / "engine").rglob("*.py"):
            src = py_file.read_text(encoding="utf-8")
            ast.parse(src, filename=str(py_file))

        # Atomic swap with rollback backup
        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
        if target_dir.exists():
            target_dir.rename(backup_dir)
        stage_dir.rename(target_dir)
        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)

        return {
            "ok": True,
            "installed_version": new_ver,
            "file_count": extracted_files,
            "override_dir": str(target_dir),
            "message": f"已完成增量更新至 v{new_ver}（共 {extracted_files} 个文件），重启软件后立即生效",
        }
    except Exception:
        # Restore backup if swap failed midway
        if not target_dir.exists() and backup_dir.exists():
            try:
                backup_dir.rename(target_dir)
            except OSError:
                pass
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        raise


def download_and_apply_hot_update(
    data_dir: Path,
    current_version: str = APP_VERSION,
    tag: str = "",
) -> Dict[str, object]:
    """Check latest release, download ~150 KB HotUpdate.zip via Cloudflare proxy (with GitHub fallback), and install."""
    info = check_for_updates(data_dir, current_version=current_version)
    target_tag = (tag or str(info.get("latest_tag") or "")).strip()
    if not target_tag:
        raise ValueError("未找到可用的云端发布版本")

    urls: List[str] = list(info.get("hot_update_urls") or [])  # type: ignore[arg-type]
    if not urls:
        urls = [
            f"{UPDATE_DOWNLOAD_BASE}/{HOT_UPDATE_ASSET_NAME}?tag={urllib.parse.quote(target_tag)}",
            f"https://github.com/shilinli48-ux/Hachimitex/releases/download/{urllib.parse.quote(target_tag)}/{HOT_UPDATE_ASSET_NAME}",
        ]

    zip_bytes: Optional[bytes] = None
    last_err = ""
    for u in urls:
        try:
            data = _http_get_bytes(u, timeout=30)
            if data.startswith(b"PK"):
                zip_bytes = data
                break
            last_err = "返回内容不是有效的 zip 压缩包"
        except Exception as exc:
            last_err = str(exc)

    if not zip_bytes:
        raise ValueError(f"下载增量更新包失败：{last_err or '该版本未包含增量包，请前往官网下载完整版'}")

    res = apply_hot_update_bytes(zip_bytes, data_dir, expected_version=target_tag.lstrip("vV"))
    res["download_bytes"] = len(zip_bytes)
    res["latest_tag"] = target_tag
    return res
