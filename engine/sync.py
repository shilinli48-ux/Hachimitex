"""Local-First Workspace Store, Secure BYOK Profiles, Snapshots, iCloud/Folder & Git Sync.

Zero-server, privacy-first architecture:
1. Per-provider BYOK LLM profiles with macOS Keychain storage (with safe SQLite fallback).
2. One-click local snapshots & rollback per project.
3. Zero-account cross-device sync via:
   - iCloud Drive / OneDrive / Dropbox / local synced folder (text + figures)
   - Native Git (GitHub / Gitee / Overleaf Git): init, bind remote, commit & push, pull
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .github_sync import (
    DEFAULT_GITHUB_CLIENT_ID,
    DEFAULT_GITHUB_OAUTH_PROXY,
    GITHUB_API_BASE,
    GITHUB_TOKEN_KEY,
    GitHubClient,
    build_github_git_env,
    detect_local_gh_cli,
    sanitize_repo_name,
)
from .keychain import (
    delete_api_key,
    is_keychain_available,
    load_api_key,
    sanitize_secret,
    save_api_key,
    secret_storage_backend,
)
from .llm import PROVIDER_PRESETS

TEXT_EXTS = {".tex", ".bib", ".cls", ".sty", ".bst", ".txt", ".md", ".gitignore"}
ASSET_EXTS = {".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg"}
MAX_ASSET_BYTES = 20 * 1024 * 1024

LATEX_GITIGNORE = """# Hachimitex / LaTeX build artifacts
_build/
*.aux
*.bbl
*.blg
*.fdb_latexmk
*.fls
*.lof
*.log
*.lot
*.nav
*.out
*.snm
*.synctex.gz
*.synctex
*.toc
*.vrb
*.xdv
.DS_Store
"""


def find_git_bin() -> Optional[str]:
    """Find git binary across PATH and standard Windows / macOS install locations."""
    found = shutil.which("git")
    if found:
        return found
    if sys.platform == "win32":
        prog = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            os.path.join(prog, "Git", "cmd", "git.exe"),
            os.path.join(prog, "Git", "bin", "git.exe"),
            os.path.join(prog86, "Git", "cmd", "git.exe"),
            os.path.join(local, "Programs", "Git", "cmd", "git.exe"),
            os.path.join(str(Path.home()), "scoop", "shims", "git.exe"),
        ]
        # Also check GitHub Desktop's bundled git on Windows
        gh_desk = Path(local) / "GitHubDesktop" if local else None
        if gh_desk and gh_desk.is_dir():
            for app_dir in sorted(gh_desk.glob("app-*"), reverse=True):
                candidates.append(str(app_dir / "resources" / "app" / "git" / "cmd" / "git.exe"))
        for c in candidates:
            if c and os.path.isfile(c):
                return c
    else:
        for c in ("/usr/bin/git", "/opt/homebrew/bin/git", "/usr/local/bin/git"):
            if os.path.isfile(c):
                return c
    return None


def detect_icloud_drive_dir() -> Optional[Path]:
    """Return ~/Library/Mobile Documents/com~apple~CloudDocs/Hachimitex if iCloud Drive is accessible on macOS."""
    try:
        cloud_docs = Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
        if cloud_docs.is_dir() and os.access(str(cloud_docs), os.W_OK):
            return cloud_docs / "Hachimitex"
    except OSError:
        return None
    return None


def _is_temp_path(p: Path) -> bool:
    try:
        rp = str(p.resolve())
        tmp = str(Path(tempfile.gettempdir()).resolve())
        return rp.startswith(tmp) or rp.startswith("/tmp/") or rp.startswith("/private/tmp/")
    except OSError:
        return False


def _mask_secret(secret: str) -> str:
    s = secret.strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "•" * len(s)
    return f"{s[:4]}••••{s[-4:]}"


class WorkspaceStore:
    def __init__(self, data_dir: Path, use_keychain: Optional[bool] = None) -> None:
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.projects_dir = self.data_dir / "projects"
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.vault_dir = self.data_dir / "cloud_vault"
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "hachimitex.db"
        # Avoid polluting user's real macOS Keychain during temporary-directory unit tests
        if use_keychain is None:
            self.use_keychain = is_keychain_available() and not _is_temp_path(self.data_dir)
        else:
            self.use_keychain = bool(use_keychain) and is_keychain_available()
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv_store (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    path TEXT NOT NULL,
                    main_file TEXT NOT NULL DEFAULT 'main.tex',
                    template_id TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    last_synced_at REAL DEFAULT 0,
                    sync_rev TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS snapshots (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    message TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    files_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )
            conn.commit()

    # ---------- Settings & Secure Per-Provider BYOK Profiles ----------
    def get_setting(self, key: str, default: object = None) -> object:
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM kv_store WHERE key = ?", (key,)).fetchone()
            if row is None:
                return default
            try:
                return json.loads(row["value"])
            except json.JSONDecodeError:
                return row["value"]

    def set_setting(self, key: str, value: object) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO kv_store (key, value) VALUES (?, ?)",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            conn.commit()

    def _load_raw_provider_key(self, provider: str, stored_profile: Dict[str, object]) -> Tuple[str, str]:
        """Return (api_key, storage_kind: 'keychain' | 'sqlite' | 'none')."""
        prov = provider.strip().lower()
        if prov in {"demo", "ollama"}:
            return "", "none"
        if self.use_keychain:
            kc = load_api_key(prov)
            if kc:
                return kc, secret_storage_backend()
        fallback = str(stored_profile.get("api_key_fallback") or stored_profile.get("api_key") or "").strip()
        if fallback:
            return fallback, "sqlite"
        return "", "none"

    def resolve_llm_secret(self, provider: Optional[str] = None) -> Dict[str, object]:
        """Return active provider's full resolved LLM config (including raw api_key for server-side calls)."""
        raw_settings = self._get_raw_settings()
        llm = raw_settings["llm"]
        prov = (provider or str(llm.get("provider", "demo"))).strip().lower()
        profiles = llm.get("profiles") if isinstance(llm.get("profiles"), dict) else {}
        prof = profiles.get(prov) if isinstance(profiles.get(prov), dict) else {}

        # Legacy migration: only fall back to top-level model/base_url when profiles dict has no entry for prov
        has_profile_entry = isinstance(profiles.get(prov), dict)
        model = str(prof.get("model") or ("" if has_profile_entry else (llm.get("model") if prov == llm.get("provider") else "")) or "")
        base_url = str(prof.get("base_url") or ("" if has_profile_entry else (llm.get("base_url") if prov == llm.get("provider") else "")) or "")
        api_key, storage = self._load_raw_provider_key(prov, prof)
        if not api_key and not has_profile_entry and prov == llm.get("provider") and llm.get("api_key"):
            api_key = sanitize_secret(str(llm.get("api_key")))
            storage = "sqlite"

        return {
            "provider": prov,
            "model": model,
            "base_url": base_url,
            "api_key": api_key,
            "key_storage": storage,
            "temperature": float(llm.get("temperature", 0.2)),
        }

    def _get_raw_settings(self) -> Dict[str, object]:
        icloud_dir = detect_icloud_drive_dir()
        default_vault = str(icloud_dir) if (icloud_dir and not _is_temp_path(self.data_dir)) else str(self.vault_dir)
        defaults: Dict[str, object] = {
            "llm": {
                "provider": "demo",
                "api_key": "",
                "base_url": "",
                "model": "",
                "temperature": 0.2,
                "profiles": {},
            },
            "compiler": {
                "engine": "auto",
                "auto_packages": True,
                "bilingual_enabled": False,
                "target_lang": "auto",
            },
            "sync": {
                "mode": "git",  # 'git' (GitHub/Git) or 'folder'
                "vault_path": default_vault,
                "icloud_available": bool(icloud_dir),
                "icloud_default_path": str(icloud_dir) if icloud_dir else "",
                "auto_sync_on_compile": True,
                "auto_pull_on_open": True,
            },
            "github": {
                "logged_in": False,
                "login": "",
                "name": "",
                "email": "",
                "avatar_url": "",
                "html_url": "",
                "auth_method": "",
                "client_id": "",
                "oauth_proxy_url": "",
                "token_fallback": "",
            },
            # Keep backward-compat alias for legacy callers/tests
            "account": {
                "logged_in": False,
                "email": "",
                "display_name": "本地同步",
                "sync_mode": "vault",
                "vault_path": default_vault,
            },
        }
        stored = self.get_setting("app_settings", {})
        if isinstance(stored, dict):
            for section, vals in defaults.items():
                if isinstance(stored.get(section), dict) and isinstance(vals, dict):
                    vals.update(stored[section])
        # Always refresh runtime iCloud detection
        sync_sec = defaults["sync"]
        if isinstance(sync_sec, dict):
            sync_sec["icloud_available"] = bool(icloud_dir)
            sync_sec["icloud_default_path"] = str(icloud_dir) if icloud_dir else ""
            # Migrate old account.vault_path if sync.vault_path wasn't explicitly set
            acct = defaults.get("account")
            if (
                isinstance(acct, dict)
                and acct.get("vault_path")
                and not (isinstance(stored, dict) and isinstance(stored.get("sync"), dict) and stored["sync"].get("vault_path"))
            ):
                sync_sec["vault_path"] = str(acct["vault_path"])
        return defaults

    def get_all_settings(self) -> Dict[str, object]:
        """Return settings safe for UI display (with per-provider profiles, masked key previews & storage badge)."""
        raw = self._get_raw_settings()
        llm = dict(raw["llm"])  # type: ignore[arg-type]
        raw_profiles = llm.get("profiles") if isinstance(llm.get("profiles"), dict) else {}
        active_prov = str(llm.get("provider", "demo")).lower()

        ui_profiles: Dict[str, Dict[str, object]] = {}
        for prov_id, preset in PROVIDER_PRESETS.items():
            has_entry = isinstance(raw_profiles.get(prov_id), dict)
            p_raw = raw_profiles.get(prov_id) if has_entry else {}
            secret, storage = self._load_raw_provider_key(prov_id, p_raw)
            if not secret and not has_entry and prov_id == active_prov and llm.get("api_key"):
                secret = sanitize_secret(str(llm.get("api_key")))
                storage = "sqlite"
            ui_profiles[prov_id] = {
                "name": preset["name"],
                "default_model": preset["model"],
                "default_base_url": preset["base_url"],
                "needs_key": preset["needs_key"],
                "models": list(preset.get("models") or []),
                "model": str(p_raw.get("model") or ("" if has_entry else (llm.get("model") if prov_id == active_prov else "")) or ""),
                "base_url": str(p_raw.get("base_url") or ("" if has_entry else (llm.get("base_url") if prov_id == active_prov else "")) or ""),
                "has_key": bool(secret),
                "key_preview": _mask_secret(secret),
                "key_storage": storage,
            }

        active_info = ui_profiles.get(active_prov, {})
        llm["model"] = active_info.get("model", "")
        llm["base_url"] = active_info.get("base_url", "")
        llm["has_key"] = bool(active_info.get("has_key", False))
        llm["key_preview"] = str(active_info.get("key_preview", ""))
        llm["key_storage"] = str(active_info.get("key_storage", "none"))
        llm["keychain_available"] = self.use_keychain
        llm["api_key"] = ""  # Never leak raw plaintext key over HTTP GET
        llm["profiles"] = ui_profiles

        raw["llm"] = llm
        raw["github"] = self.get_github_status(include_gh_cli=False)
        return raw

    # ---------- GitHub Account Session & Secure Token Store ----------
    def resolve_github_token(self) -> Tuple[str, str]:
        """Return (raw_github_token, storage_kind: 'keychain' | 'dpapi' | 'sqlite' | 'none')."""
        if self.use_keychain:
            kc = load_api_key(GITHUB_TOKEN_KEY)
            if kc:
                return kc, secret_storage_backend()
        raw = self._get_raw_settings()
        gh = raw.get("github") if isinstance(raw.get("github"), dict) else {}
        fb = str(gh.get("token_fallback") or "").strip()
        if fb:
            return fb, "sqlite"
        return "", "none"

    def get_github_status(self, include_gh_cli: bool = True) -> Dict[str, object]:
        raw = self._get_raw_settings()
        gh = raw.get("github") if isinstance(raw.get("github"), dict) else {}
        tok, storage = self.resolve_github_token()
        logged_in = bool(tok and gh.get("logged_in") and gh.get("login"))
        saved_cid = str(gh.get("client_id") or "").strip()
        effective_cid = saved_cid or DEFAULT_GITHUB_CLIENT_ID
        saved_proxy = str(gh.get("oauth_proxy_url") or "").strip().rstrip("/")
        effective_proxy = saved_proxy or DEFAULT_GITHUB_OAUTH_PROXY
        out: Dict[str, object] = {
            "logged_in": logged_in,
            "login": str(gh.get("login") or "") if logged_in else "",
            "name": str(gh.get("name") or gh.get("login") or "") if logged_in else "",
            "email": str(gh.get("email") or "") if logged_in else "",
            "avatar_url": str(gh.get("avatar_url") or "") if logged_in else "",
            "html_url": str(gh.get("html_url") or "") if logged_in else "",
            "auth_method": str(gh.get("auth_method") or "") if logged_in else "",
            "token_storage": storage if logged_in else "none",
            "token_preview": _mask_secret(tok) if logged_in else "",
            "client_id": saved_cid,
            "effective_client_id": effective_cid,
            "oauth_proxy_url": saved_proxy,
            "effective_oauth_proxy_url": effective_proxy,
            "has_client_id": bool(effective_cid),
            "has_web_oauth": bool(effective_cid and effective_proxy),
            "has_default_client_id": bool(DEFAULT_GITHUB_CLIENT_ID),
            "has_default_web_oauth": bool(DEFAULT_GITHUB_CLIENT_ID and DEFAULT_GITHUB_OAUTH_PROXY),
        }
        if include_gh_cli:
            out["gh_cli"] = detect_local_gh_cli()
        return out

    def set_github_client_id(self, client_id: str) -> Dict[str, object]:
        cur = self._get_raw_settings()
        gh = cur["github"]
        assert isinstance(gh, dict)
        gh["client_id"] = (client_id or "").strip()
        self.set_setting("app_settings", cur)
        return self.get_github_status(include_gh_cli=True)

    def set_github_oauth_config(self, client_id: Optional[str] = None, oauth_proxy_url: Optional[str] = None) -> Dict[str, object]:
        cur = self._get_raw_settings()
        gh = cur["github"]
        assert isinstance(gh, dict)
        if client_id is not None:
            gh["client_id"] = client_id.strip()
        if oauth_proxy_url is not None:
            gh["oauth_proxy_url"] = oauth_proxy_url.strip().rstrip("/")
        self.set_setting("app_settings", cur)
        return self.get_github_status(include_gh_cli=True)

    def save_github_session(
        self,
        token: str,
        user_info: Dict[str, object],
        auth_method: str = "oauth",
        client_id: Optional[str] = None,
        oauth_proxy_url: Optional[str] = None,
    ) -> Dict[str, object]:
        tok = (token or "").strip()
        if not tok:
            raise ValueError("GitHub Token 不能为空")
        cur = self._get_raw_settings()
        gh = cur["github"]
        assert isinstance(gh, dict)

        stored_in_kc = self.use_keychain and save_api_key(GITHUB_TOKEN_KEY, tok)
        if stored_in_kc:
            gh["token_fallback"] = ""
        else:
            gh["token_fallback"] = tok

        login = str(user_info.get("login") or "")
        gh["logged_in"] = True
        gh["login"] = login
        gh["name"] = str(user_info.get("name") or login)
        gh["email"] = str(user_info.get("email") or (f"{login}@users.noreply.github.com" if login else ""))
        gh["avatar_url"] = str(user_info.get("avatar_url") or "")
        gh["html_url"] = str(user_info.get("html_url") or (f"https://github.com/{login}" if login else ""))
        gh["auth_method"] = auth_method
        if client_id is not None and client_id.strip():
            gh["client_id"] = client_id.strip()
        if oauth_proxy_url is not None and oauth_proxy_url.strip():
            gh["oauth_proxy_url"] = oauth_proxy_url.strip().rstrip("/")

        self.set_setting("app_settings", cur)
        return self.get_github_status(include_gh_cli=True)

    def logout_github(self) -> Dict[str, object]:
        if self.use_keychain:
            delete_api_key(GITHUB_TOKEN_KEY)
        cur = self._get_raw_settings()
        gh = cur["github"]
        assert isinstance(gh, dict)
        preserved_cid = str(gh.get("client_id") or "")
        preserved_proxy = str(gh.get("oauth_proxy_url") or "")
        cur["github"] = {
            "logged_in": False,
            "login": "",
            "name": "",
            "email": "",
            "avatar_url": "",
            "html_url": "",
            "auth_method": "",
            "client_id": preserved_cid,
            "oauth_proxy_url": preserved_proxy,
            "token_fallback": "",
        }
        self.set_setting("app_settings", cur)
        return self.get_github_status(include_gh_cli=True)

    def update_settings(self, patch: Dict[str, object]) -> Dict[str, object]:
        cur = self._get_raw_settings()

        # 1. Handle LLM update + per-provider profile + OS Keychain/DPAPI storage
        if isinstance(patch.get("llm"), dict):
            llm_patch = patch["llm"]
            cur_llm = cur["llm"]
            assert isinstance(cur_llm, dict)
            profiles = cur_llm.get("profiles") if isinstance(cur_llm.get("profiles"), dict) else {}

            prev_active = str(cur_llm.get("provider") or "demo").strip().lower()
            prov = str(llm_patch.get("provider") or prev_active or "demo").strip().lower()
            # When clearing a key for a non-active provider (or switch_active=False), do NOT hijack the active provider!
            should_switch_active = llm_patch.get("switch_active")
            if should_switch_active is None:
                should_switch_active = not (bool(llm_patch.get("clear_api_key")) and prov != prev_active)
            if should_switch_active:
                cur_llm["provider"] = prov
            if "temperature" in llm_patch:
                cur_llm["temperature"] = float(llm_patch["temperature"])

            prof = dict(profiles.get(prov) or {})
            if "model" in llm_patch:
                prof["model"] = str(llm_patch["model"]).strip()
            if "base_url" in llm_patch:
                prof["base_url"] = str(llm_patch["base_url"]).strip()

            if llm_patch.get("clear_api_key"):
                if self.use_keychain:
                    delete_api_key(prov)
                prof.pop("api_key_fallback", None)
                prof.pop("api_key", None)
                if cur_llm.get("provider") == prov:
                    cur_llm["api_key"] = ""
            elif "api_key" in llm_patch:
                new_key = sanitize_secret(str(llm_patch["api_key"]))
                if new_key:
                    stored_in_kc = False
                    if self.use_keychain and save_api_key(prov, new_key):
                        # Verify read-back succeeds (guards against locked macOS Keychain / ACL mismatch)
                        stored_in_kc = load_api_key(prov) == new_key
                    if stored_in_kc:
                        prof.pop("api_key_fallback", None)
                        prof.pop("api_key", None)
                        cur_llm["api_key"] = ""
                    else:
                        prof["api_key_fallback"] = new_key
                        cur_llm["api_key"] = ""

            profiles[prov] = prof
            cur_llm["profiles"] = profiles

            # Always synchronize top-level model/base_url with the ACTIVE provider so switching never leaks stale values
            active_now = str(cur_llm.get("provider") or "demo").strip().lower()
            active_prof = profiles.get(active_now) if isinstance(profiles.get(active_now), dict) else {}
            cur_llm["model"] = str(active_prof.get("model") or "")
            cur_llm["base_url"] = str(active_prof.get("base_url") or "")

        # 2. Compiler settings
        if isinstance(patch.get("compiler"), dict) and isinstance(cur["compiler"], dict):
            cur["compiler"].update(patch["compiler"])

        # 3. Sync settings (and legacy account patch compatibility)
        if isinstance(patch.get("sync"), dict) and isinstance(cur["sync"], dict):
            cur["sync"].update(patch["sync"])
            if "vault_path" in patch["sync"] and isinstance(cur.get("account"), dict):
                cur["account"]["vault_path"] = patch["sync"]["vault_path"]
        if isinstance(patch.get("account"), dict) and isinstance(cur["account"], dict):
            cur["account"].update(patch["account"])
            if "vault_path" in patch["account"] and isinstance(cur.get("sync"), dict):
                cur["sync"]["vault_path"] = patch["account"]["vault_path"]

        self.set_setting("app_settings", cur)
        return self.get_all_settings()

    # ---------- Projects ----------
    def list_projects(self) -> List[Dict[str, object]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["exists"] = Path(d["path"]).exists()
                out.append(d)
            return out

    def get_project(self, project_id: str) -> Optional[Dict[str, object]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return dict(row) if row else None

    def register_project(
        self,
        project_id: str,
        name: str,
        path: Path,
        main_file: str = "main.tex",
        template_id: str = "",
    ) -> Dict[str, object]:
        now = time.time()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO projects
                (id, name, path, main_file, template_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, name, str(path.resolve()), main_file, template_id, now, now),
            )
            conn.commit()
        return self.get_project(project_id) or {}

    def touch_project(self, project_id: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (time.time(), project_id))
            conn.commit()

    # ---------- Snapshots & Rollback ----------
    def _collect_text_files(self, project_dir: Path) -> Dict[str, str]:
        files: Dict[str, str] = {}
        if not project_dir.exists():
            return files
        for p in sorted(project_dir.rglob("*")):
            rel_parts = p.relative_to(project_dir).parts
            if any(part == "_build" or (part.startswith(".") and part != ".gitignore") for part in rel_parts):
                continue
            if p.is_file() and (p.suffix.lower() in TEXT_EXTS or p.name == ".gitignore"):
                rel = str(p.relative_to(project_dir)).replace(os.sep, "/")
                try:
                    files[rel] = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    pass
        return files

    def _collect_sync_files(self, project_dir: Path) -> List[Tuple[str, Path]]:
        """Collect all source files and figure assets for iCloud/local folder sync."""
        items: List[Tuple[str, Path]] = []
        if not project_dir.exists():
            return items
        for p in sorted(project_dir.rglob("*")):
            rel_parts = p.relative_to(project_dir).parts
            if any(part == "_build" or part == ".git" or part.startswith(".") for part in rel_parts):
                continue
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext in TEXT_EXTS:
                items.append((str(p.relative_to(project_dir)).replace(os.sep, "/"), p))
            elif ext in ASSET_EXTS:
                try:
                    if p.stat().st_size <= MAX_ASSET_BYTES:
                        items.append((str(p.relative_to(project_dir)).replace(os.sep, "/"), p))
                except OSError:
                    pass
        return items

    def create_snapshot(self, project_id: str, message: str = "手动快照") -> Dict[str, object]:
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError(f"项目不存在: {project_id}")
        files = self._collect_text_files(Path(str(proj["path"])))
        blob = json.dumps(files, ensure_ascii=False, sort_keys=True)
        h = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]
        now = time.time()
        snap_id = f"snap_{int(now * 1000)}_{os.urandom(3).hex()}"
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO snapshots (id, project_id, message, content_hash, files_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (snap_id, project_id, message, h, blob, now),
            )
            conn.commit()
        return {
            "id": snap_id,
            "project_id": project_id,
            "message": message,
            "content_hash": h,
            "file_count": len(files),
            "created_at": now,
        }

    def list_snapshots(self, project_id: str) -> List[Dict[str, object]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT id, project_id, message, content_hash, created_at
                FROM snapshots WHERE project_id = ?
                ORDER BY created_at DESC LIMIT 30
                """,
                (project_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def restore_snapshot(self, project_id: str, snapshot_id: str) -> Dict[str, object]:
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError("项目不存在")
        with self._conn() as conn:
            row = conn.execute(
                "SELECT files_json, message, content_hash FROM snapshots WHERE id = ? AND project_id = ?",
                (snapshot_id, project_id),
            ).fetchone()
        if not row:
            raise ValueError("快照不存在")
        files = json.loads(row["files_json"])
        proj_dir = Path(str(proj["path"]))
        for rel, content in files.items():
            target = proj_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        self.touch_project(project_id)
        return {"restored_files": list(files.keys()), "hash": row["content_hash"], "message": row["message"]}

    # ---------- Zero-Account iCloud Drive / Local Sync Folder ----------
    def sync_project(self, project_id: str, direction: str = "push", vault_path: Optional[str] = None) -> Dict[str, object]:
        """Synchronize project files (sources + figures) with iCloud Drive / Dropbox / OneDrive / local folder."""
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError("项目不存在")

        settings = self._get_raw_settings()
        sync_cfg = settings["sync"]
        assert isinstance(sync_cfg, dict)
        chosen_vault = (vault_path or str(sync_cfg.get("vault_path") or self.vault_dir)).strip()
        vault_root = Path(chosen_vault).expanduser()
        proj_dir = Path(str(proj["path"]))
        remote_dir = vault_root / project_id
        manifest_path = remote_dir / ".hachimitex_sync.json"
        now = time.time()

        if direction == "push":
            remote_dir.mkdir(parents=True, exist_ok=True)
            items = self._collect_sync_files(proj_dir)
            hasher = hashlib.sha256()
            synced_rels: List[str] = []
            for rel, src_path in items:
                dst = remote_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                data = src_path.read_bytes()
                dst.write_bytes(data)
                hasher.update(rel.encode("utf-8"))
                hasher.update(hashlib.sha256(data).digest())
                synced_rels.append(rel)

            rev = hasher.hexdigest()[:12]
            manifest = {
                "project_id": project_id,
                "name": proj["name"],
                "rev": rev,
                "synced_at": now,
                "files": sorted(synced_rels),
            }
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            self.create_snapshot(project_id, f"云盘同步推送 ({rev[:6]})")
            with self._conn() as conn:
                conn.execute(
                    "UPDATE projects SET last_synced_at = ?, sync_rev = ? WHERE id = ?",
                    (now, rev, project_id),
                )
                conn.commit()
            return {
                "ok": True,
                "direction": "push",
                "mode": "folder",
                "rev": rev,
                "synced_at": now,
                "target": str(remote_dir),
                "file_count": len(synced_rels),
            }

        # Pull from sync folder
        if not manifest_path.exists():
            # Fallback to legacy manifest name if upgrading
            legacy_m = remote_dir / ".lingotex_sync.json"
            if legacy_m.exists():
                manifest_path = legacy_m
            else:
                raise ValueError(f"云盘目录 `{remote_dir}` 尚无该项目的同步记录，请先执行「推送到云盘」")

        self.create_snapshot(project_id, "拉取云盘前自动备份")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8", errors="replace"))
        pulled = 0
        for rel in manifest.get("files", []):
            src = remote_dir / rel
            if src.exists() and src.is_file():
                dst = proj_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                pulled += 1
        self.touch_project(project_id)
        return {
            "ok": True,
            "direction": "pull",
            "mode": "folder",
            "rev": manifest.get("rev", ""),
            "synced_at": now,
            "target": str(remote_dir),
            "file_count": pulled,
        }

    # ---------- Native Git Sync (GitHub / Gitee / Overleaf Git) ----------
    def _run_git(
        self,
        proj_dir: Path,
        args: List[str],
        timeout: int = 30,
        remote_url: str = "",
        use_github_auth: bool = False,
    ) -> subprocess.CompletedProcess:
        git_bin = find_git_bin()
        if not git_bin:
            raise ValueError("本机未检测到 git 命令，请先安装 Git（Windows 可在 PowerShell 运行 winget install Git.Git）")
        token = ""
        if use_github_auth:
            token, _ = self.resolve_github_token()
        env = build_github_git_env(os.environ, token if use_github_auth else None, remote_url=remote_url)
        kwargs: Dict[str, object] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        return subprocess.run(
            [git_bin] + args,
            cwd=str(proj_dir),
            env=env,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **kwargs,
        )

    @staticmethod
    def _remote_to_html_url(remote_url: str) -> str:
        u = (remote_url or "").strip()
        if u.startswith("https://github.com/") or u.startswith("http://github.com/"):
            return u[:-4] if u.endswith(".git") else u
        if u.startswith("git@github.com:"):
            path = u[len("git@github.com:") :]
            if path.endswith(".git"):
                path = path[:-4]
            return f"https://github.com/{path}"
        return ""

    def git_status(self, project_id: str) -> Dict[str, object]:
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError("项目不存在")
        proj_dir = Path(str(proj["path"]))
        suggested_repo = sanitize_repo_name(str(proj.get("name") or ""), str(proj.get("id") or ""))
        git_bin = find_git_bin()
        if not git_bin:
            return {"git_available": False, "is_repo": False, "suggested_repo_name": suggested_repo}

        is_repo = (proj_dir / ".git").exists()
        if not is_repo:
            # Check if inside a parent git repo
            probe = self._run_git(proj_dir, ["rev-parse", "--is-inside-work-tree"])
            is_repo = probe.returncode == 0 and probe.stdout.strip() == "true"

        if not is_repo:
            return {
                "git_available": True,
                "is_repo": False,
                "branch": "",
                "remote_url": "",
                "remote_html_url": "",
                "is_github_remote": False,
                "suggested_repo_name": suggested_repo,
                "dirty_count": 0,
                "dirty_files": [],
                "last_commit": None,
            }

        br_proc = self._run_git(proj_dir, ["rev-parse", "--abbrev-ref", "HEAD"])
        branch = br_proc.stdout.strip() if br_proc.returncode == 0 else "main"
        if branch == "HEAD":
            branch = "main"

        rem_proc = self._run_git(proj_dir, ["remote", "get-url", "origin"])
        remote_url = rem_proc.stdout.strip() if rem_proc.returncode == 0 else ""

        st_proc = self._run_git(proj_dir, ["status", "--porcelain"])
        dirty_files = [ln[3:].strip() for ln in (st_proc.stdout or "").splitlines() if ln.strip()]

        log_proc = self._run_git(proj_dir, ["log", "-1", "--format=%h|%s|%cr"])
        last_commit = None
        if log_proc.returncode == 0 and log_proc.stdout.strip():
            parts = log_proc.stdout.strip().split("|", 2)
            if len(parts) == 3:
                last_commit = {"hash": parts[0], "message": parts[1], "ago": parts[2]}

        return {
            "git_available": True,
            "is_repo": True,
            "branch": branch,
            "remote_url": remote_url,
            "remote_html_url": self._remote_to_html_url(remote_url),
            "is_github_remote": "github.com" in remote_url.lower(),
            "suggested_repo_name": suggested_repo,
            "dirty_count": len(dirty_files),
            "dirty_files": dirty_files[:20],
            "last_commit": last_commit,
        }

    def git_init_or_bind(self, project_id: str, remote_url: str = "", branch: str = "main") -> Dict[str, object]:
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError("项目不存在")
        proj_dir = Path(str(proj["path"]))
        st = self.git_status(project_id)
        if not st.get("git_available"):
            raise ValueError("本机未检测到 git")

        if not st.get("is_repo"):
            p = self._run_git(proj_dir, ["init", "-b", branch or "main"])
            if p.returncode != 0:
                # Fallback for older git without -b
                p2 = self._run_git(proj_dir, ["init"])
                if p2.returncode != 0:
                    raise ValueError(f"git init 失败：{p2.stderr.strip()}")
            gitignore = proj_dir / ".gitignore"
            if not gitignore.exists():
                gitignore.write_text(LATEX_GITIGNORE, encoding="utf-8")

        clean_url = remote_url.strip()
        if clean_url:
            has_origin = self._run_git(proj_dir, ["remote", "get-url", "origin"]).returncode == 0
            cmd = ["remote", "set-url", "origin", clean_url] if has_origin else ["remote", "add", "origin", clean_url]
            rp = self._run_git(proj_dir, cmd)
            if rp.returncode != 0:
                raise ValueError(f"绑定远程仓库失败：{rp.stderr.strip()}")

        return {"ok": True, "status": self.git_status(project_id)}

    def git_commit_and_push(self, project_id: str, message: str = "Update from Hachimitex") -> Dict[str, object]:
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError("项目不存在")
        proj_dir = Path(str(proj["path"]))
        st = self.git_status(project_id)
        if not st.get("is_repo"):
            self.git_init_or_bind(project_id)
            st = self.git_status(project_id)

        # Ensure git user.name / user.email exist (prefer signed-in GitHub profile if global unset)
        gh_st = self.get_github_status(include_gh_cli=False)
        fallback_name = str(gh_st.get("name") or gh_st.get("login") or "Hachimitex Author")
        fallback_email = str(gh_st.get("email") or "author@hachimitex.local")
        if self._run_git(proj_dir, ["config", "user.name"]).returncode != 0:
            self._run_git(proj_dir, ["config", "user.name", fallback_name])
        if self._run_git(proj_dir, ["config", "user.email"]).returncode != 0:
            self._run_git(proj_dir, ["config", "user.email", fallback_email])

        add_p = self._run_git(proj_dir, ["add", "-A"])
        if add_p.returncode != 0:
            raise ValueError(f"git add 失败：{add_p.stderr.strip()}")

        commit_msg = message.strip() or "Update from Hachimitex"
        committed = False
        diff_cached = self._run_git(proj_dir, ["diff", "--cached", "--quiet"])
        if diff_cached.returncode != 0:
            cm_p = self._run_git(proj_dir, ["commit", "-m", commit_msg])
            if cm_p.returncode != 0:
                raise ValueError(f"git commit 失败：{(cm_p.stderr or cm_p.stdout).strip()}")
            committed = True

        self.create_snapshot(project_id, f"Git 提交: {commit_msg[:40]}")
        new_st = self.git_status(project_id)
        remote_url = str(new_st.get("remote_url") or "")
        branch = str(new_st.get("branch") or "main")

        pushed = False
        note = ""
        if remote_url:
            push_p = self._run_git(
                proj_dir,
                ["push", "-u", "origin", branch],
                timeout=60,
                remote_url=remote_url,
                use_github_auth=True,
            )
            if push_p.returncode != 0:
                err = (push_p.stderr or push_p.stdout).strip()
                raise ValueError(f"已本地提交，但推送到远程失败：{err[:300]}")
            pushed = True
            note = f"已推送至 origin/{branch}"
        else:
            note = "已提交到本地 Git 仓库（登录 GitHub 一键建库或填写远程 URL 后即可同步到云端）"

        return {
            "ok": True,
            "committed": committed,
            "pushed": pushed,
            "message": note,
            "status": self.git_status(project_id),
        }

    def git_pull(self, project_id: str) -> Dict[str, object]:
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError("项目不存在")
        proj_dir = Path(str(proj["path"]))
        st = self.git_status(project_id)
        if not st.get("is_repo"):
            raise ValueError("当前项目尚未初始化 Git 仓库")
        remote_url = str(st.get("remote_url") or "")
        if not remote_url:
            raise ValueError("尚未绑定远程 Git 仓库 URL")

        self.create_snapshot(project_id, "Git Pull 前自动备份")
        branch = str(st.get("branch") or "main")
        pull_p = self._run_git(
            proj_dir,
            ["pull", "--rebase", "--autostash", "origin", branch],
            timeout=60,
            remote_url=remote_url,
            use_github_auth=True,
        )
        if pull_p.returncode != 0:
            err = (pull_p.stderr or pull_p.stdout).strip()
            raise ValueError(f"git pull 失败：{err[:300]}")

        self.touch_project(project_id)
        return {
            "ok": True,
            "output": (pull_p.stdout or "").strip()[:400],
            "message": f"已从 origin/{branch} 拉取最新内容",
            "status": self.git_status(project_id),
        }

    # ---------- GitHub One-Click Auto-Create Repo & Cross-Device Clone ----------
    def _find_local_project_by_remote(self, clone_url: str) -> Optional[Dict[str, object]]:
        norm_target = (clone_url or "").strip().rstrip("/").lower()
        if norm_target.endswith(".git"):
            norm_target = norm_target[:-4]
        if not norm_target:
            return None
        for proj in self.list_projects():
            if not proj.get("exists"):
                continue
            try:
                st = self.git_status(str(proj["id"]))
            except Exception:
                continue
            rem = str(st.get("remote_url") or "").strip().rstrip("/").lower()
            if rem.endswith(".git"):
                rem = rem[:-4]
            if rem and rem == norm_target:
                return proj
        return None

    def github_list_repos(self, api_base: str = GITHUB_API_BASE) -> Dict[str, object]:
        token, _ = self.resolve_github_token()
        if not token:
            raise ValueError("请先登录 GitHub 账号")
        client = GitHubClient(token, api_base=api_base)
        repos = client.list_repos(per_page=100)

        # Build remote -> local project lookup in one pass
        local_by_remote: Dict[str, Dict[str, object]] = {}
        for proj in self.list_projects():
            if not proj.get("exists"):
                continue
            try:
                st = self.git_status(str(proj["id"]))
            except Exception:
                continue
            rem = str(st.get("remote_url") or "").strip().rstrip("/").lower()
            if rem.endswith(".git"):
                rem = rem[:-4]
            if rem:
                local_by_remote[rem] = proj

        for r in repos:
            c_url = str(r.get("clone_url") or "").strip().rstrip("/").lower()
            if c_url.endswith(".git"):
                c_url = c_url[:-4]
            matched = local_by_remote.get(c_url)
            r["local_project_id"] = matched["id"] if matched else None
            r["local_project_name"] = matched["name"] if matched else None

        return {"ok": True, "repos": repos}

    def github_auto_create_and_sync(
        self,
        project_id: str,
        repo_name: str = "",
        private: bool = True,
        api_base: str = GITHUB_API_BASE,
    ) -> Dict[str, object]:
        """Auto-create a private GitHub repo for this project, bind origin, and push immediately."""
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError("项目不存在")
        token, _ = self.resolve_github_token()
        gh_st = self.get_github_status(include_gh_cli=False)
        if not token or not gh_st.get("logged_in"):
            raise ValueError("请先登录 GitHub 账号，再一键创建同步仓库")

        desired = (repo_name or "").strip() or sanitize_repo_name(str(proj["name"]), str(proj["id"]))
        client = GitHubClient(token, api_base=api_base)
        repo = client.create_sync_repo(
            desired_name=desired,
            private=bool(private),
            project_display_name=str(proj["name"]),
            owner_login=str(gh_st.get("login") or ""),
            auto_dedup=True,
        )

        clone_url = str(repo.get("clone_url") or "")
        if not clone_url:
            raise ValueError("GitHub 仓库创建成功但未返回 clone_url")

        self.git_init_or_bind(project_id, remote_url=clone_url, branch="main")
        push_res = self.git_commit_and_push(project_id, message="Initial sync from Hachimitex")

        vis_label = "私有仓库" if repo.get("private") else "公开仓库"
        action_word = "复用已有空仓库" if repo.get("reused") else f"已自动创建{vis_label}"
        return {
            "ok": True,
            "repo": repo,
            "push_result": push_res,
            "status": push_res["status"],
            "message": f"{action_word} {repo.get('full_name') or repo.get('name')} 并完成首次推送",
        }

    def github_clone_repo(
        self,
        clone_url: str,
        repo_name: str,
        display_name: str = "",
        owner: str = "",
        default_branch: str = "",
        api_base: str = GITHUB_API_BASE,
    ) -> Dict[str, object]:
        """Clone (or download via GitHub Zipball if git is not installed) a cloud LaTeX repo into the workspace."""
        clean_url = (clone_url or "").strip()
        if not clean_url:
            raise ValueError("缺少仓库 clone_url")

        existing = self._find_local_project_by_remote(clean_url)
        if existing:
            return {
                "ok": True,
                "already_exists": True,
                "project": existing,
                "message": f"该仓库已在本地项目「{existing['name']}」中，已直接为你打开",
            }

        slug = sanitize_repo_name(repo_name or "paper", prefix="")
        dest_dir = self.projects_dir / slug
        suffix = 2
        while dest_dir.exists():
            dest_dir = self.projects_dir / f"{slug}-{suffix}"
            suffix += 1

        token, _ = self.resolve_github_token()
        git_bin = find_git_bin()
        cloned_via = "git"

        if git_bin:
            env = build_github_git_env(os.environ, token, remote_url=clean_url)
            kwargs: Dict[str, object] = {}
            if sys.platform == "win32":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

            proc = subprocess.run(
                [git_bin, "clone", clean_url, str(dest_dir)],
                env=env,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                **kwargs,
            )
            if proc.returncode != 0:
                if dest_dir.exists():
                    shutil.rmtree(dest_dir, ignore_errors=True)
                err = (proc.stderr or proc.stdout).strip()
                raise ValueError(f"克隆 GitHub 仓库失败：{err[:300]}")
        else:
            # Zero-Git Overleaf-style cloud open via GitHub REST Zipball API!
            cloned_via = "zipball"
            inferred_owner = (owner or "").strip()
            inferred_repo = (repo_name or "").strip()
            if (not inferred_owner or not inferred_repo) and "github.com/" in clean_url:
                tail = clean_url.split("github.com/", 1)[1].strip("/")
                if tail.endswith(".git"):
                    tail = tail[:-4]
                parts = tail.split("/", 1)
                if len(parts) == 2:
                    inferred_owner = inferred_owner or parts[0]
                    inferred_repo = inferred_repo or parts[1]
            if not token or not inferred_owner or not inferred_repo:
                raise ValueError("本机未检测到 git 命令，请先登录 GitHub 或安装 Git (winget install Git.Git)")
            client = GitHubClient(token, api_base=api_base)
            try:
                client.download_repo_zipball(inferred_owner, inferred_repo, default_branch, dest_dir)
            except Exception:
                if dest_dir.exists():
                    shutil.rmtree(dest_dir, ignore_errors=True)
                raise

        # Auto-detect main .tex file (root first, then nested subdirs)
        tex_files = sorted(dest_dir.glob("*.tex"))
        if not tex_files:
            tex_files = sorted(dest_dir.rglob("*.tex"))
        main_file = "main.tex"
        for tf in tex_files:
            try:
                if "\\documentclass" in tf.read_text(encoding="utf-8", errors="ignore"):
                    main_file = str(tf.relative_to(dest_dir)).replace("\\", "/")
                    break
            except OSError:
                pass
        if not (dest_dir / main_file).exists():
            if tex_files:
                main_file = str(tex_files[0].relative_to(dest_dir)).replace("\\", "/")
            else:
                (dest_dir / "main.tex").write_text(
                    "\\documentclass{article}\n\\begin{document}\nHello from Hachimitex.\n\\end{document}\n",
                    encoding="utf-8",
                )

        proj_id = f"gh_{slug}_{os.urandom(3).hex()}"
        proj_label = (display_name or repo_name or slug).strip()
        proj = self.register_project(proj_id, proj_label, dest_dir, main_file, "github")
        msg = (
            f"已直接从云端打开 {repo_name}（未安装 Git，安装 Git 后可推送修改回云端）"
            if cloned_via == "zipball"
            else f"已从云端同步并打开 {repo_name}"
        )
        return {
            "ok": True,
            "already_exists": False,
            "cloned_via": cloned_via,
            "project": proj,
            "message": msg,
        }

    def github_sync_all_local(self) -> Dict[str, object]:
        """Pull latest commits for every locally registered GitHub-bound project with a clean working tree."""
        pulled: List[str] = []
        skipped: List[str] = []
        for proj in self.list_projects():
            if not proj.get("exists"):
                continue
            pid = str(proj["id"])
            try:
                st = self.git_status(pid)
                if not (st.get("is_repo") and st.get("remote_url")):
                    continue
                if int(st.get("dirty_count", 0)) > 0:
                    skipped.append(f"{proj['name']}（有未提交改动）")
                    continue
                self.git_pull(pid)
                pulled.append(str(proj["name"]))
            except Exception as exc:
                skipped.append(f"{proj['name']}（{str(exc)[:40]}）")
        return {"ok": True, "pulled": pulled, "skipped": skipped}
