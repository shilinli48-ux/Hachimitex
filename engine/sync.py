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
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .bibtex import (
    add_bibtex_entry_to_project,
    list_project_bib_entries,
    parse_bib_entries,
    resolve_project_bib_files,
)
from .github_sync import (
    DEFAULT_GITHUB_CLIENT_ID,
    DEFAULT_GITHUB_OAUTH_PROXY,
    GITHUB_API_BASE,
    GITHUB_TOKEN_KEY,
    WORKSPACE_MANIFEST_FILE,
    WORKSPACE_REPO_NAME,
    GitHubClient,
    build_github_git_env,
    detect_local_gh_cli,
    parse_github_owner_repo,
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
        self.custom_templates_dir = self.data_dir / "custom_templates"
        self.custom_templates_dir.mkdir(parents=True, exist_ok=True)
        self.workspace_repo_dir = self.data_dir / "workspace_repo"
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
                CREATE TABLE IF NOT EXISTS project_comments (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    line INTEGER NOT NULL DEFAULT 1,
                    quote TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    resolved INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS project_ai_chats (
                    project_id TEXT PRIMARY KEY,
                    messages_json TEXT NOT NULL DEFAULT '[]',
                    history_json TEXT NOT NULL DEFAULT '[]',
                    usage_json TEXT NOT NULL DEFAULT '{}',
                    updated_at REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS project_ai_rules (
                    project_id TEXT PRIMARY KEY,
                    rules_text TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL DEFAULT 0
                );
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(project_comments)").fetchall()}
            if "author" not in cols:
                conn.execute("ALTER TABLE project_comments ADD COLUMN author TEXT NOT NULL DEFAULT ''")
            if "updated_at" not in cols:
                conn.execute("ALTER TABLE project_comments ADD COLUMN updated_at REAL NOT NULL DEFAULT 0")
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
            "telemetry": {
                "enabled": True,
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

        # 4. Privacy-first anonymous usage stats preference
        if isinstance(patch.get("telemetry"), dict) and isinstance(cur.get("telemetry"), dict):
            if "enabled" in patch["telemetry"]:
                cur["telemetry"]["enabled"] = bool(patch["telemetry"]["enabled"])

        self.set_setting("app_settings", cur)
        return self.get_all_settings()

    def get_or_create_anon_client_id(self) -> str:
        """Return a stable, purely random 32-hex anonymous installation ID (zero PII)."""
        existing = self.get_setting("anon_install_id", "")
        if isinstance(existing, str) and re.fullmatch(r"[0-9a-f]{32}", existing):
            return existing
        new_id = os.urandom(16).hex()
        self.set_setting("anon_install_id", new_id)
        return new_id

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

    def set_project_main_file(self, project_id: str, main_file: str) -> Dict[str, object]:
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError("项目不存在")
        clean_rel = (main_file or "").strip().replace("\\", "/")
        if not clean_rel or not clean_rel.endswith(".tex"):
            raise ValueError("编译主文件必须是 .tex 文件")
        target = (Path(str(proj["path"])) / clean_rel).resolve()
        root = Path(str(proj["path"])).resolve()
        if root not in target.parents and target != root:
            raise ValueError("非法主文件路径")
        if not target.is_file():
            raise ValueError(f"文件不存在：{clean_rel}")
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET main_file = ?, updated_at = ? WHERE id = ?",
                (clean_rel, time.time(), project_id),
            )
            conn.commit()
        return self.get_project(project_id) or {}

    def delete_project(self, project_id: str, delete_files: bool = False) -> Dict[str, object]:
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError("项目不存在")
        pdir = Path(str(proj["path"])).resolve()
        managed_root = self.projects_dir.resolve()
        is_managed = managed_root in pdir.parents
        with self._conn() as conn:
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            conn.execute("DELETE FROM snapshots WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM project_comments WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM project_ai_chats WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM project_ai_rules WHERE project_id = ?", (project_id,))
            conn.commit()
        files_deleted = False
        if delete_files and is_managed and pdir.exists():
            shutil.rmtree(pdir, ignore_errors=True)
            files_deleted = True
        return {"ok": True, "id": project_id, "files_deleted": files_deleted, "was_managed": is_managed}

    # ---------- User Custom Templates (Saved in data_dir/custom_templates/) ----------
    def list_custom_templates(self) -> List[Dict[str, object]]:
        out: List[Dict[str, object]] = []
        if not self.custom_templates_dir.exists():
            return out
        for d in sorted(self.custom_templates_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            meta_file = d / "template.json"
            if not d.is_dir() or not meta_file.is_file():
                continue
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                if not isinstance(meta, dict) or not meta.get("id"):
                    continue
                meta["is_custom"] = True
                out.append(meta)
            except Exception:
                continue
        return out

    def get_custom_template_dir(self, template_id: str) -> Optional[Tuple[Dict[str, object], Path]]:
        tid = re.sub(r"[^a-zA-Z0-9_-]", "", (template_id or "").strip())
        if not tid:
            return None
        tdir = (self.custom_templates_dir / tid).resolve()
        root = self.custom_templates_dir.resolve()
        if root not in tdir.parents or not tdir.is_dir():
            return None
        meta_file = tdir / "template.json"
        files_dir = tdir / "files"
        if not meta_file.is_file() or not files_dir.is_dir():
            return None
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        return meta, files_dir

    def import_custom_template_from_folder(
        self,
        src_dir: Path,
        name: str = "",
        description: str = "",
        main_file_hint: str = "",
    ) -> Dict[str, object]:
        src = src_dir.expanduser().resolve()
        if not src.is_dir():
            raise ValueError(f"目录不存在: {src}")

        allowed_exts = TEXT_EXTS | ASSET_EXTS | {".def", ".cfg", ".fd", ".ttf", ".otf", ".bib", ".cls", ".sty", ".bst"}
        ignore_dirs = {".git", "_build", "__pycache__", ".vscode", ".idea", "node_modules"}
        ignore_exts = {".aux", ".log", ".out", ".toc", ".nav", ".snm", ".bbl", ".blg", ".fls", ".fdb_latexmk", ".gz", ".synctex", ".xdv", ".dvi"}

        collected: List[Tuple[Path, Path]] = []
        for p in sorted(src.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(src)
            if any(part.startswith(".") or part in ignore_dirs for part in rel.parts):
                continue
            ext = p.suffix.lower()
            if ext in ignore_exts:
                continue
            if ext not in allowed_exts:
                continue
            try:
                if p.stat().st_size > MAX_ASSET_BYTES:
                    continue
            except OSError:
                continue
            collected.append((rel, p))

        if not collected:
            raise ValueError("该文件夹中未找到有效的 .tex / .cls / .sty / .bib 或插图文件")

        tex_rels = [str(rel).replace("\\", "/") for rel, _ in collected if rel.suffix.lower() == ".tex"]
        main_file = main_file_hint.strip() if (main_file_hint and main_file_hint in tex_rels) else ""
        if not main_file:
            for rel, p in collected:
                if rel.suffix.lower() == ".tex":
                    try:
                        if "\\documentclass" in p.read_text(encoding="utf-8", errors="ignore"):
                            main_file = str(rel).replace("\\", "/")
                            break
                    except OSError:
                        pass
        if not main_file:
            main_file = tex_rels[0] if tex_rels else "main.tex"

        # Detect whether this template is a Beamer slide deck for preview wireframe
        preview_kind = "single_col"
        main_path = src / main_file
        if main_path.is_file():
            head = main_path.read_text(encoding="utf-8", errors="ignore")[:1200]
            if "{beamer}" in head:
                preview_kind = "slides"
            elif "twocolumn" in head or "IEEEtran" in head or "sigconf" in head:
                preview_kind = "two_col"

        clean_name = (name or "").strip() or src.name
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", clean_name).strip("_")[:28] or "custom"
        tpl_id = f"custom_{slug}_{os.urandom(3).hex()}"
        dest_root = self.custom_templates_dir / tpl_id
        files_dir = dest_root / "files"
        files_dir.mkdir(parents=True, exist_ok=True)
        for rel, p in collected:
            dst = files_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)

        meta: Dict[str, object] = {
            "id": tpl_id,
            "name": clean_name,
            "category": "我的模板",
            "badge": f"自定义 · {len(collected)} 文件",
            "preview_kind": preview_kind,
            "description": (description or "").strip() or f"用户导入模板（主文件 {main_file}，共 {len(collected)} 个文件）",
            "main_file": main_file,
            "is_custom": True,
            "created_at": time.time(),
        }
        (dest_root / "template.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def delete_custom_template(self, template_id: str) -> Dict[str, object]:
        found = self.get_custom_template_dir(template_id)
        if not found:
            raise ValueError("自定义模板不存在")
        _, files_dir = found
        shutil.rmtree(files_dir.parent, ignore_errors=True)
        return {"ok": True, "id": template_id}

    # ---------- Non-Intrusive Project Comments & TODOs (Never pollutes .tex files!) ----------
    def _comments_sync_file(self, project_id: str) -> Optional[Path]:
        proj = self.get_project(project_id)
        if not proj:
            return None
        pdir = Path(str(proj["path"]))
        if not pdir.is_dir():
            return None
        return pdir / ".hachimitex" / "comments.json"

    def _should_mirror_comments_file(self, project_id: str) -> bool:
        proj = self.get_project(project_id)
        if not proj:
            return False
        pdir = Path(str(proj["path"]))
        if not pdir.is_dir():
            return False
        if (pdir / ".hachimitex" / "comments.json").is_file():
            return True
        # Mirror automatically for git-backed / collaboration projects so co-authors share comments
        return (pdir / ".git").exists() or bool(self._workspace_folder_of(pdir))

    def export_comments_json(self, project_id: str, tombstones: Optional[Dict[str, float]] = None) -> Optional[Path]:
        """Mirror SQLite comments into `<project>/.hachimitex/comments.json` (excluded from .tex and arXiv .zip)."""
        cfile = self._comments_sync_file(project_id)
        if cfile is None:
            return None
        existing_deleted: Dict[str, float] = {}
        if cfile.is_file():
            try:
                old_data = json.loads(cfile.read_text(encoding="utf-8"))
                if isinstance(old_data, dict) and isinstance(old_data.get("deleted"), dict):
                    for k, v in old_data["deleted"].items():
                        existing_deleted[str(k)] = float(v or 0)
            except Exception:
                pass
        if tombstones:
            for k, v in tombstones.items():
                existing_deleted[str(k)] = max(existing_deleted.get(str(k), 0.0), float(v or time.time()))

        rows = self.list_comments(project_id, sync_from_disk=False)
        for r in rows:
            cid = str(r["id"])
            if cid in existing_deleted and float(r.get("updated_at") or r.get("created_at") or 0) > existing_deleted[cid]:
                existing_deleted.pop(cid, None)

        payload = {
            "version": 1,
            "comments": [
                {
                    "id": str(r["id"]),
                    "file_path": str(r["file_path"]),
                    "line": int(r["line"] or 1),
                    "quote": str(r.get("quote") or ""),
                    "note": str(r.get("note") or ""),
                    "author": str(r.get("author") or ""),
                    "resolved": bool(r.get("resolved")),
                    "created_at": float(r.get("created_at") or 0),
                    "updated_at": float(r.get("updated_at") or r.get("created_at") or 0),
                }
                for r in rows
            ],
            "deleted": existing_deleted,
        }
        cfile.parent.mkdir(parents=True, exist_ok=True)
        cfile.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return cfile

    def sync_comments_from_disk(self, project_id: str) -> Dict[str, int]:
        """Merge `<project>/.hachimitex/comments.json` into SQLite (union + last-write-wins + tombstones)."""
        cfile = self._comments_sync_file(project_id)
        if cfile is None or not cfile.is_file():
            return {"imported": 0, "updated": 0, "deleted": 0}
        try:
            data = json.loads(cfile.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return {"imported": 0, "updated": 0, "deleted": 0}
        if not isinstance(data, dict):
            return {"imported": 0, "updated": 0, "deleted": 0}

        disk_comments = data.get("comments") if isinstance(data.get("comments"), list) else []
        disk_deleted = data.get("deleted") if isinstance(data.get("deleted"), dict) else {}

        imported = 0
        updated = 0
        deleted = 0

        with self._conn() as conn:
            cur_rows = conn.execute(
                "SELECT id, file_path, line, quote, note, author, resolved, created_at, updated_at "
                "FROM project_comments WHERE project_id = ?",
                (project_id,),
            ).fetchall()
            local_by_id = {str(r["id"]): dict(r) for r in cur_rows}

            for del_id, del_ts_raw in disk_deleted.items():
                cid = str(del_id)
                del_ts = float(del_ts_raw or 0)
                loc = local_by_id.get(cid)
                if loc and del_ts >= float(loc.get("updated_at") or loc.get("created_at") or 0):
                    conn.execute("DELETE FROM project_comments WHERE id = ? AND project_id = ?", (cid, project_id))
                    local_by_id.pop(cid, None)
                    deleted += 1

            for item in disk_comments:
                if not isinstance(item, dict) or not item.get("id") or not str(item.get("note") or "").strip():
                    continue
                cid = str(item["id"])
                c_ts = float(item.get("updated_at") or item.get("created_at") or 0)
                if cid in disk_deleted and float(disk_deleted.get(cid) or 0) >= c_ts:
                    continue
                loc = local_by_id.get(cid)
                if loc is None:
                    conn.execute(
                        "INSERT INTO project_comments "
                        "(id, project_id, file_path, line, quote, note, author, resolved, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            cid,
                            project_id,
                            str(item.get("file_path") or "main.tex"),
                            max(1, int(item.get("line") or 1)),
                            str(item.get("quote") or "")[:200],
                            str(item.get("note") or "")[:1000],
                            str(item.get("author") or "")[:80],
                            1 if item.get("resolved") else 0,
                            float(item.get("created_at") or c_ts or time.time()),
                            c_ts or time.time(),
                        ),
                    )
                    imported += 1
                else:
                    loc_ts = float(loc.get("updated_at") or loc.get("created_at") or 0)
                    if c_ts > loc_ts:
                        conn.execute(
                            "UPDATE project_comments SET file_path = ?, line = ?, quote = ?, note = ?, "
                            "author = ?, resolved = ?, updated_at = ? WHERE id = ? AND project_id = ?",
                            (
                                str(item.get("file_path") or loc["file_path"]),
                                max(1, int(item.get("line") or loc["line"])),
                                str(item.get("quote") or "")[:200],
                                str(item.get("note") or loc["note"])[:1000],
                                str(item.get("author") or loc.get("author") or "")[:80],
                                1 if item.get("resolved") else 0,
                                c_ts,
                                cid,
                                project_id,
                            ),
                        )
                        updated += 1
            conn.commit()
        return {"imported": imported, "updated": updated, "deleted": deleted}

    def list_comments(self, project_id: str, sync_from_disk: bool = True) -> List[Dict[str, object]]:
        if sync_from_disk:
            self.sync_comments_from_disk(project_id)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, project_id, file_path, line, quote, note, author, resolved, created_at, updated_at "
                "FROM project_comments WHERE project_id = ? ORDER BY resolved ASC, created_at DESC",
                (project_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["resolved"] = bool(d["resolved"])
                out.append(d)
            return out

    def add_comment(
        self,
        project_id: str,
        file_path: str,
        line: int,
        quote: str,
        note: str,
        author: str = "",
    ) -> Dict[str, object]:
        clean_note = (note or "").strip()
        if not clean_note:
            raise ValueError("批注内容不能为空")
        clean_author = (author or "").strip()
        if not clean_author:
            gh = self.get_github_status(include_gh_cli=False)
            if gh.get("logged_in") and gh.get("login"):
                clean_author = str(gh["login"])
        cid = f"cmt_{int(time.time() * 1000)}_{os.urandom(2).hex()}"
        now = time.time()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO project_comments "
                "(id, project_id, file_path, line, quote, note, author, resolved, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
                (
                    cid,
                    project_id,
                    (file_path or "main.tex").strip(),
                    max(1, int(line or 1)),
                    (quote or "")[:200],
                    clean_note[:1000],
                    clean_author[:80],
                    now,
                    now,
                ),
            )
            conn.commit()
        if self._should_mirror_comments_file(project_id):
            self.export_comments_json(project_id)
        return {
            "id": cid,
            "project_id": project_id,
            "file_path": (file_path or "main.tex").strip(),
            "line": max(1, int(line or 1)),
            "quote": (quote or "")[:200],
            "note": clean_note[:1000],
            "author": clean_author[:80],
            "resolved": False,
            "created_at": now,
            "updated_at": now,
        }

    def toggle_comment(self, project_id: str, comment_id: str) -> Dict[str, object]:
        now = time.time()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT resolved FROM project_comments WHERE id = ? AND project_id = ?",
                (comment_id, project_id),
            ).fetchone()
            if not row:
                raise ValueError("批注不存在")
            nxt = 0 if row["resolved"] else 1
            conn.execute("UPDATE project_comments SET resolved = ?, updated_at = ? WHERE id = ?", (nxt, now, comment_id))
            conn.commit()
        if self._should_mirror_comments_file(project_id):
            self.export_comments_json(project_id)
        return {"ok": True, "id": comment_id, "resolved": bool(nxt)}

    def delete_comment(self, project_id: str, comment_id: str) -> Dict[str, object]:
        now = time.time()
        with self._conn() as conn:
            conn.execute("DELETE FROM project_comments WHERE id = ? AND project_id = ?", (comment_id, project_id))
            conn.commit()
        if self._should_mirror_comments_file(project_id):
            self.export_comments_json(project_id, tombstones={comment_id: now})
        return {"ok": True, "id": comment_id}

    def get_snapshot_files(self, project_id: str, snapshot_id: str) -> Dict[str, str]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT files_json FROM snapshots WHERE id = ? AND project_id = ?",
                (snapshot_id, project_id),
            ).fetchone()
            if not row:
                raise ValueError("快照不存在")
            data = json.loads(row["files_json"])
            return data if isinstance(data, dict) else {}

    def git_list_commits(self, project_id: str, limit: int = 20, include_files: bool = False) -> List[Dict[str, object]]:
        proj = self.get_project(project_id)
        if not proj or not find_git_bin():
            return []
        proj_dir = Path(str(proj["path"]))
        ws_folder = self._workspace_folder_of(proj_dir)
        args = ["log", f"-{max(1, min(50, limit))}", "--format=%H\x1f%h\x1f%an\x1f%ae\x1f%s\x1f%cr"]
        if include_files:
            args.append("--name-only")
        if ws_folder:
            args.extend(["--", "."])
        proc = self._run_git(proj_dir, args)
        if proc.returncode != 0:
            return []
        out: List[Dict[str, object]] = []
        current: Optional[Dict[str, object]] = None
        for ln in (proc.stdout or "").splitlines():
            if "\x1f" in ln:
                parts = ln.split("\x1f", 5)
                if len(parts) == 6:
                    current = {
                        "sha": parts[0],
                        "short": parts[1],
                        "hash": parts[1],
                        "author": parts[2],
                        "email": parts[3],
                        "message": parts[4],
                        "ago": parts[5],
                        "relative": parts[5],
                        "files": [],
                    }
                    out.append(current)
            elif include_files and current is not None and ln.strip():
                flist = current["files"]
                if isinstance(flist, list) and len(flist) < 12:
                    flist.append(ln.strip())
        return out

    def git_show_file(self, project_id: str, rev: str, rel_file: str) -> str:
        proj = self.get_project(project_id)
        if not proj or not find_git_bin():
            raise ValueError("无法读取 Git 历史文件")
        proj_dir = Path(str(proj["path"]))
        ws_folder = self._workspace_folder_of(proj_dir)
        clean_rel = (rel_file or str(proj["main_file"])).strip().replace("\\", "/")
        git_path = f"{ws_folder}/{clean_rel}" if ws_folder else clean_rel
        git_cwd = self.workspace_repo_dir if ws_folder else proj_dir
        proc = self._run_git(git_cwd, ["show", f"{rev}:{git_path}"])
        if proc.returncode != 0:
            raise ValueError(f"历史提交 {rev[:7]} 中不存在文件 {clean_rel}")
        return proc.stdout or ""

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

    def _workspace_folder_of(self, proj_dir: Path) -> Optional[str]:
        """Return the top-level folder slug if `proj_dir` lives inside the single `workspace_repo`, else None."""
        try:
            ws_root = self.workspace_repo_dir.resolve()
            resolved = proj_dir.resolve()
            if ws_root in resolved.parents:
                rel = resolved.relative_to(ws_root)
                if rel.parts:
                    return rel.parts[0]
        except OSError:
            pass
        return None

    def _read_workspace_manifest(self) -> Dict[str, object]:
        mf = self.workspace_repo_dir / WORKSPACE_MANIFEST_FILE
        if mf.is_file():
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("papers"), dict):
                    return data
            except (OSError, json.JSONDecodeError):
                pass
        return {"version": 1, "papers": {}}

    def _write_workspace_manifest(self, manifest: Dict[str, object]) -> None:
        self.workspace_repo_dir.mkdir(parents=True, exist_ok=True)
        mf = self.workspace_repo_dir / WORKSPACE_MANIFEST_FILE
        mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def _detect_main_tex(folder_dir: Path) -> str:
        tex_files = sorted(folder_dir.glob("*.tex"))
        if not tex_files:
            tex_files = sorted(folder_dir.rglob("*.tex"))
        for tf in tex_files:
            try:
                if "\\documentclass" in tf.read_text(encoding="utf-8", errors="ignore"):
                    return str(tf.relative_to(folder_dir)).replace("\\", "/")
            except OSError:
                pass
        if tex_files:
            return str(tex_files[0].relative_to(folder_dir)).replace("\\", "/")
        return "main.tex"

    def git_status(self, project_id: str) -> Dict[str, object]:
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError("项目不存在")
        proj_dir = Path(str(proj["path"]))
        ws_folder = self._workspace_folder_of(proj_dir)
        suggested_repo = sanitize_repo_name(str(proj.get("name") or ""), str(proj.get("id") or ""))
        git_bin = find_git_bin()
        if not git_bin:
            return {
                "git_available": False,
                "is_repo": False,
                "is_workspace": bool(ws_folder),
                "workspace_folder": ws_folder or "",
                "suggested_repo_name": suggested_repo,
            }

        is_repo = (proj_dir / ".git").exists()
        if not is_repo:
            probe = self._run_git(proj_dir, ["rev-parse", "--is-inside-work-tree"])
            is_repo = probe.returncode == 0 and probe.stdout.strip() == "true"

        if not is_repo:
            return {
                "git_available": True,
                "is_repo": False,
                "is_workspace": False,
                "workspace_folder": "",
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

        # Scope status & log to this paper's subfolder when inside the single hachimitex-workspace repo
        st_args = ["status", "--porcelain", "--", "."] if ws_folder else ["status", "--porcelain"]
        st_proc = self._run_git(proj_dir, st_args)
        dirty_files = [ln[3:].strip() for ln in (st_proc.stdout or "").splitlines() if ln.strip()]

        log_args = ["log", "-1", "--format=%h|%s|%cr", "--", "."] if ws_folder else ["log", "-1", "--format=%h|%s|%cr"]
        log_proc = self._run_git(proj_dir, log_args)
        last_commit = None
        if log_proc.returncode == 0 and log_proc.stdout.strip():
            parts = log_proc.stdout.strip().split("|", 2)
            if len(parts) == 3:
                last_commit = {"hash": parts[0], "message": parts[1], "ago": parts[2]}

        unmerged_proc = self._run_git(proj_dir, ["diff", "--name-only", "--diff-filter=U"])
        conflict_files = (
            [ln.strip() for ln in (unmerged_proc.stdout or "").splitlines() if ln.strip()]
            if unmerged_proc.returncode == 0
            else []
        )
        parsed_gh = parse_github_owner_repo(remote_url)
        is_gh = "github.com" in remote_url.lower()
        is_collab = bool(is_repo and not ws_folder and bool(remote_url))

        return {
            "git_available": True,
            "is_repo": True,
            "is_workspace": bool(ws_folder),
            "is_collab": is_collab,
            "workspace_folder": ws_folder or "",
            "branch": branch,
            "remote_url": remote_url,
            "remote_html_url": self._remote_to_html_url(remote_url),
            "is_github_remote": is_gh,
            "github_owner": parsed_gh[0] if parsed_gh else "",
            "github_repo": parsed_gh[1] if parsed_gh else "",
            "suggested_repo_name": suggested_repo,
            "dirty_count": len(dirty_files),
            "dirty_files": dirty_files[:20],
            "has_conflicts": bool(conflict_files),
            "conflict_files": conflict_files[:20],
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

        ws_folder = self._workspace_folder_of(proj_dir)
        git_cwd = self.workspace_repo_dir if ws_folder else proj_dir

        # Mirror SQLite comments to .hachimitex/comments.json so co-authors stay in sync (never touches .tex)
        if self.list_comments(project_id, sync_from_disk=False) or (proj_dir / ".hachimitex" / "comments.json").is_file():
            self.export_comments_json(project_id)

        if ws_folder:
            # Keep manifest fresh for this paper folder
            mf = self._read_workspace_manifest()
            papers_map = mf.setdefault("papers", {})
            if isinstance(papers_map, dict):
                papers_map[ws_folder] = {
                    "name": str(proj["name"]),
                    "main_file": str(proj["main_file"]),
                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
                self._write_workspace_manifest(mf)
            stage_paths = [ws_folder, WORKSPACE_MANIFEST_FILE]
            if (self.workspace_repo_dir / ".gitignore").exists():
                stage_paths.append(".gitignore")
            add_p = self._run_git(git_cwd, ["add", "-A", "--"] + stage_paths)
        else:
            add_p = self._run_git(git_cwd, ["add", "-A"])
        if add_p.returncode != 0:
            raise ValueError(f"git add 失败：{add_p.stderr.strip()}")

        commit_msg = message.strip() or (f"Sync {proj['name']} from Hachimitex" if ws_folder else "Update from Hachimitex")
        committed = False
        diff_cached = self._run_git(git_cwd, ["diff", "--cached", "--quiet"])
        if diff_cached.returncode != 0:
            cm_p = self._run_git(git_cwd, ["commit", "-m", commit_msg])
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
            if ws_folder:
                # Rebase onto latest cloud workspace before push so concurrent edits on different papers never clash
                self._run_git(
                    git_cwd,
                    ["pull", "--rebase", "--autostash", "origin", branch],
                    timeout=45,
                    remote_url=remote_url,
                    use_github_auth=True,
                )
            push_p = self._run_git(
                git_cwd,
                ["push", "-u", "origin", branch],
                timeout=60,
                remote_url=remote_url,
                use_github_auth=True,
            )
            if push_p.returncode != 0:
                err = (push_p.stderr or push_p.stdout).strip()
                low_err = err.lower()
                if "non-fast-forward" in low_err or "fetch first" in low_err or "[rejected]" in low_err:
                    raise ValueError("远端已有合作者的新提交，请先点击「拉取合并」同步并解决冲突后再推送")
                raise ValueError(f"已本地提交，但推送到远程失败：{err[:300]}")
            pushed = True
            note = f"已同步至专属云端空间 {WORKSPACE_REPO_NAME}/{ws_folder}" if ws_folder else f"已推送至 origin/{branch}"
        else:
            note = "已提交到本地 Git 仓库（登录 GitHub 后可一键加入专属云端空间）"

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

        self.sync_comments_from_disk(project_id)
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

    # ---------- Single Dedicated Private Workspace Repo (Zero /user/repos Scan!) ----------
    def _ensure_local_workspace_checkout(
        self,
        repo: Dict[str, object],
        pull: bool = True,
    ) -> Tuple[bool, str]:
        """Clone or pull the single `<owner>/hachimitex-workspace` repo into `~/.hachimitex/workspace_repo`."""
        git_bin = find_git_bin()
        if not git_bin:
            return False, "未安装 Git（可直连只读打开云端论文，安装 Git 后支持双向同步）"

        clone_url = str(repo.get("clone_url") or "").strip()
        branch = str(repo.get("default_branch") or "main").strip() or "main"
        if not clone_url:
            return False, "缺少云端空间仓库地址"

        token, _ = self.resolve_github_token()
        ws_dir = self.workspace_repo_dir

        if not (ws_dir / ".git").exists():
            if ws_dir.exists() and any(ws_dir.iterdir()):
                shutil.rmtree(ws_dir, ignore_errors=True)
            ws_dir.parent.mkdir(parents=True, exist_ok=True)
            env = build_github_git_env(os.environ, token, remote_url=clone_url)
            kwargs: Dict[str, object] = {}
            if sys.platform == "win32":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            proc = subprocess.run(
                [git_bin, "clone", clone_url, str(ws_dir)],
                env=env,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                **kwargs,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout).strip()
                raise ValueError(f"初始化本地云端空间失败：{err[:260]}")
        elif pull:
            # Ensure origin points to the current user's workspace repo
            cur_rem = self._run_git(ws_dir, ["remote", "get-url", "origin"]).stdout.strip()
            if cur_rem and cur_rem.rstrip("/").lower() != clone_url.rstrip("/").lower():
                self._run_git(ws_dir, ["remote", "set-url", "origin", clone_url])
            self._run_git(
                ws_dir,
                ["pull", "--rebase", "--autostash", "origin", branch],
                timeout=45,
                remote_url=clone_url,
                use_github_auth=True,
            )

        # Guarantee clean LaTeX .gitignore & git identity
        gi = ws_dir / ".gitignore"
        if not gi.exists():
            gi.write_text(LATEX_GITIGNORE, encoding="utf-8")
        gh_st = self.get_github_status(include_gh_cli=False)
        fallback_name = str(gh_st.get("name") or gh_st.get("login") or "Hachimitex Author")
        fallback_email = str(gh_st.get("email") or "author@hachimitex.local")
        if self._run_git(ws_dir, ["config", "user.name"]).returncode != 0:
            self._run_git(ws_dir, ["config", "user.name", fallback_name])
        if self._run_git(ws_dir, ["config", "user.email"]).returncode != 0:
            self._run_git(ws_dir, ["config", "user.email", fallback_email])
        return True, "ok"

    def github_get_workspace(self, sync_local: bool = False, api_base: str = GITHUB_API_BASE) -> Dict[str, object]:
        """Connect to the single dedicated private `<owner>/hachimitex-workspace` repo (ZERO /user/repos scan!)."""
        token, _ = self.resolve_github_token()
        gh_st = self.get_github_status(include_gh_cli=False)
        if not token or not gh_st.get("logged_in"):
            raise ValueError("请先登录 GitHub 账号")

        owner = str(gh_st.get("login") or "").strip()
        client = GitHubClient(token, api_base=api_base)
        repo = client.ensure_workspace_repo(owner_login=owner, repo_name=WORKSPACE_REPO_NAME, private=True)
        branch = str(repo.get("default_branch") or "main")

        local_synced = False
        sync_note = ""
        if sync_local and find_git_bin():
            try:
                local_synced, sync_note = self._ensure_local_workspace_checkout(repo, pull=True)
            except Exception as exc:
                sync_note = str(exc)

        papers = client.list_workspace_papers(owner=str(repo.get("owner") or owner), repo_name=str(repo["name"]), branch=branch)

        # Also include any local workspace folders not pushed yet
        seen_folders = {str(p["folder"]) for p in papers}
        if (self.workspace_repo_dir / ".git").exists():
            mf = self._read_workspace_manifest()
            pmap = mf.get("papers") if isinstance(mf.get("papers"), dict) else {}
            for child in sorted(self.workspace_repo_dir.iterdir()):
                if not child.is_dir() or child.name.startswith(".") or child.name == "_build":
                    continue
                if child.name not in seen_folders:
                    meta = pmap.get(child.name) if isinstance(pmap.get(child.name), dict) else {}
                    papers.append(
                        {
                            "folder": child.name,
                            "name": str(meta.get("name") or child.name),
                            "main_file": str(meta.get("main_file") or self._detect_main_tex(child)),
                            "file_count": sum(1 for _ in child.rglob("*") if _.is_file()),
                            "has_tex": bool(list(child.rglob("*.tex"))),
                            "updated_at": str(meta.get("updated_at") or ""),
                            "local_only_unpushed": True,
                        }
                    )

        # Match each workspace paper folder to any locally registered project
        local_by_folder: Dict[str, Dict[str, object]] = {}
        for proj in self.list_projects():
            if not proj.get("exists"):
                continue
            pdir = Path(str(proj["path"]))
            wf = self._workspace_folder_of(pdir)
            if wf:
                local_by_folder[wf] = proj
            elif str(proj.get("template_id") or "") == f"ws:{pdir.name}":
                local_by_folder[pdir.name] = proj

        for p in papers:
            matched = local_by_folder.get(str(p["folder"]))
            p["local_project_id"] = matched["id"] if matched else None
            p["local_project_name"] = matched["name"] if matched else None

        return {
            "ok": True,
            "repo": repo,
            "git_available": bool(find_git_bin()),
            "local_synced": local_synced,
            "sync_note": sync_note,
            "papers": papers,
        }

    def github_open_workspace_paper(
        self,
        folder: str,
        display_name: str = "",
        api_base: str = GITHUB_API_BASE,
    ) -> Dict[str, object]:
        """Open a paper folder from `<owner>/hachimitex-workspace` (uses git checkout or zero-Git zipball)."""
        clean_folder = re.sub(r"[^a-zA-Z0-9._-]+", "-", (folder or "").strip()).strip("-.")
        if not clean_folder:
            raise ValueError("缺少云端论文目录名")

        token, _ = self.resolve_github_token()
        gh_st = self.get_github_status(include_gh_cli=False)
        if not token or not gh_st.get("logged_in"):
            raise ValueError("请先登录 GitHub 账号")

        owner = str(gh_st.get("login") or "").strip()
        client = GitHubClient(token, api_base=api_base)
        repo = client.ensure_workspace_repo(owner_login=owner, repo_name=WORKSPACE_REPO_NAME, private=True)
        branch = str(repo.get("default_branch") or "main")

        git_bin = find_git_bin()
        if git_bin:
            self._ensure_local_workspace_checkout(repo, pull=True)
            dest_dir = self.workspace_repo_dir / clean_folder
            if not dest_dir.is_dir():
                raise ValueError(f"云端空间中未找到论文目录 {clean_folder}")
            opened_via = "git"
        else:
            dest_dir = self.projects_dir / clean_folder
            client.download_workspace_subfolder(
                owner=str(repo.get("owner") or owner),
                repo_name=str(repo["name"]),
                ref=branch,
                folder=clean_folder,
                dest_dir=dest_dir,
            )
            opened_via = "zipball"

        # Check if already registered in SQLite
        for proj in self.list_projects():
            try:
                if Path(str(proj["path"])).resolve() == dest_dir.resolve():
                    self.touch_project(str(proj["id"]))
                    return {
                        "ok": True,
                        "already_exists": True,
                        "opened_via": opened_via,
                        "project": self.get_project(str(proj["id"])),
                        "message": f"已同步并打开云端论文「{proj['name']}」",
                    }
            except OSError:
                pass

        mf = self._read_workspace_manifest() if git_bin else {}
        pmap = mf.get("papers") if isinstance(mf.get("papers"), dict) else {}
        meta = pmap.get(clean_folder) if isinstance(pmap.get(clean_folder), dict) else {}
        label = (display_name or str(meta.get("name") or "") or clean_folder).strip()
        main_file = str(meta.get("main_file") or "")
        if not main_file or not (dest_dir / main_file).is_file():
            main_file = self._detect_main_tex(dest_dir)
        if not (dest_dir / main_file).is_file():
            (dest_dir / "main.tex").write_text(
                "\\documentclass{article}\n\\begin{document}\nHello from Hachimitex.\n\\end{document}\n",
                encoding="utf-8",
            )
            main_file = "main.tex"

        proj_id = f"ws_{sanitize_repo_name(clean_folder, prefix='')}_{os.urandom(3).hex()}"
        proj = self.register_project(proj_id, label, dest_dir, main_file, f"ws:{clean_folder}")
        msg = (
            f"已从专属云端空间打开「{label}」（未安装 Git，安装 Git 后可双向同步）"
            if opened_via == "zipball"
            else f"已从专属云端空间同步并打开「{label}」"
        )
        return {"ok": True, "already_exists": False, "opened_via": opened_via, "project": proj, "message": msg}

    def github_add_project_to_workspace(
        self,
        project_id: str,
        folder_name: str = "",
        api_base: str = GITHUB_API_BASE,
    ) -> Dict[str, object]:
        """Add an existing local project into `<owner>/hachimitex-workspace/<folder>/` and push immediately."""
        proj = self.get_project(project_id)
        if not proj:
            raise ValueError("项目不存在")
        token, _ = self.resolve_github_token()
        gh_st = self.get_github_status(include_gh_cli=False)
        if not token or not gh_st.get("logged_in"):
            raise ValueError("请先登录 GitHub 账号")
        if not find_git_bin():
            raise ValueError("推送论文到云端空间需要本机安装 Git（Windows 运行 winget install Git.Git）")

        proj_dir = Path(str(proj["path"]))
        existing_ws_folder = self._workspace_folder_of(proj_dir)
        if existing_ws_folder:
            push_res = self.git_commit_and_push(project_id, message=f"Sync {proj['name']} to Hachimitex workspace")
            return {
                "ok": True,
                "folder": existing_ws_folder,
                "project": self.get_project(project_id),
                "push_result": push_res,
                "status": push_res["status"],
                "message": f"已同步到专属云端空间 {WORKSPACE_REPO_NAME}/{existing_ws_folder}",
            }

        owner = str(gh_st.get("login") or "").strip()
        client = GitHubClient(token, api_base=api_base)
        repo = client.ensure_workspace_repo(owner_login=owner, repo_name=WORKSPACE_REPO_NAME, private=True)
        self._ensure_local_workspace_checkout(repo, pull=True)

        base_slug = sanitize_repo_name(folder_name or str(proj["name"]), project_id=str(proj["id"]), prefix="")
        target_folder = base_slug
        target_dir = self.workspace_repo_dir / target_folder
        idx = 2
        while target_dir.exists():
            target_folder = f"{base_slug}-{idx}"
            target_dir = self.workspace_repo_dir / target_folder
            idx += 1

        target_dir.mkdir(parents=True, exist_ok=True)
        copied = 0
        for rel, src_path in self._collect_sync_files(proj_dir):
            dst = target_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_path, dst)
            copied += 1

        # Update project path in SQLite to live inside workspace_repo/<target_folder> (external dirs stay untouched as backup!)
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET path = ?, updated_at = ? WHERE id = ?",
                (str(target_dir.resolve()), time.time(), project_id),
            )
            conn.commit()

        push_res = self.git_commit_and_push(project_id, message=f"Add paper {proj['name']} to workspace")
        return {
            "ok": True,
            "folder": target_folder,
            "copied_files": copied,
            "repo": repo,
            "project": self.get_project(project_id),
            "push_result": push_res,
            "status": push_res["status"],
            "message": f"已加入专属云端空间 {repo.get('full_name') or WORKSPACE_REPO_NAME}/{target_folder} 并完成首次同步",
        }

    def github_import_repo_url(self, repo_input: str, api_base: str = GITHUB_API_BASE) -> Dict[str, object]:
        """Advanced: import a standalone Git repository by explicit URL or `owner/repo` shorthand (no /user/repos scan)."""
        raw = (repo_input or "").strip()
        if not raw:
            raise ValueError("请输入 Git 仓库地址（例如 https://github.com/user/paper 或 user/paper）")

        owner = ""
        repo_name = ""
        clone_url = raw
        if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", raw):
            owner, repo_name = raw.split("/", 1)
            if repo_name.endswith(".git"):
                repo_name = repo_name[:-4]
            clone_url = f"https://github.com/{owner}/{repo_name}.git"
        else:
            # Extract repo name from URL
            tail = raw.rstrip("/").rsplit("/", 1)[-1]
            repo_name = tail[:-4] if tail.endswith(".git") else tail
            if "github.com/" in raw:
                gh_tail = raw.split("github.com/", 1)[1].strip("/")
                if gh_tail.endswith(".git"):
                    gh_tail = gh_tail[:-4]
                parts = gh_tail.split("/", 1)
                if len(parts) == 2:
                    owner, repo_name = parts[0], parts[1]
                    if not clone_url.endswith(".git"):
                        clone_url = f"https://github.com/{owner}/{repo_name}.git"

        return self.github_clone_repo(
            clone_url=clone_url,
            repo_name=repo_name or "paper",
            display_name=repo_name or "paper",
            owner=owner,
            default_branch="",
            api_base=api_base,
        )

    def github_sync_all_local(self) -> Dict[str, object]:
        """Pull latest commits for the single workspace repo and any legacy standalone Git repos."""
        pulled: List[str] = []
        skipped: List[str] = []
        ws_pulled = False

        # 1. Pull single dedicated workspace repo once if checked out
        if (self.workspace_repo_dir / ".git").exists() and find_git_bin():
            try:
                rem = self._run_git(self.workspace_repo_dir, ["remote", "get-url", "origin"]).stdout.strip()
                br = self._run_git(self.workspace_repo_dir, ["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip() or "main"
                if rem:
                    p = self._run_git(
                        self.workspace_repo_dir,
                        ["pull", "--rebase", "--autostash", "origin", br],
                        timeout=45,
                        remote_url=rem,
                        use_github_auth=True,
                    )
                    if p.returncode == 0:
                        ws_pulled = True
                        pulled.append(f"云端工作区 ({WORKSPACE_REPO_NAME})")
                    else:
                        skipped.append(f"{WORKSPACE_REPO_NAME}（{(p.stderr or p.stdout).strip()[:40]}）")
            except Exception as exc:
                skipped.append(f"{WORKSPACE_REPO_NAME}（{str(exc)[:40]}）")

        # 2. Pull any standalone legacy Git projects
        for proj in self.list_projects():
            if not proj.get("exists"):
                continue
            pid = str(proj["id"])
            if self._workspace_folder_of(Path(str(proj["path"]))):
                continue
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
        return {"ok": True, "workspace_pulled": ws_pulled, "pulled": pulled, "skipped": skipped}

    # ---------- Cross-Project & Cloud Workspace File Import (e.g. .bib / .sty / .tex / figures) ----------
    @staticmethod
    def _classify_import_file(rel: str) -> str:
        ext = Path(rel).suffix.lower()
        if ext == ".bib":
            return "bib"
        if ext == ".tex":
            return "tex"
        if ext in {".cls", ".sty", ".bst", ".def", ".cfg"}:
            return "style"
        if ext in {".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg", ".webp"}:
            return "image"
        return "other"

    @staticmethod
    def _scan_local_importable_files(project_dir: Path) -> List[Dict[str, object]]:
        ignore_exts = {
            ".aux", ".log", ".out", ".toc", ".nav", ".snm", ".bbl", ".blg",
            ".fls", ".fdb_latexmk", ".gz", ".synctex", ".xdv", ".dvi", ".lof", ".lot",
        }
        out: List[Dict[str, object]] = []
        if not project_dir.is_dir():
            return out
        for p in sorted(project_dir.rglob("*")):
            if not p.is_file():
                continue
            rel_path = p.relative_to(project_dir)
            if any(part.startswith(".") or part == "_build" for part in rel_path.parts):
                continue
            ext = p.suffix.lower()
            if ext in ignore_exts:
                continue
            rel_str = str(rel_path).replace("\\", "/")
            try:
                sz = p.stat().st_size
            except OSError:
                continue
            out.append(
                {
                    "path": rel_str,
                    "name": p.name,
                    "ext": ext,
                    "size": sz,
                    "kind": WorkspaceStore._classify_import_file(rel_str),
                }
            )
        rank = {"bib": 0, "style": 1, "tex": 2, "image": 3, "other": 4}
        out.sort(key=lambda x: (rank.get(str(x["kind"]), 9), str(x["path"]).lower()))
        return out

    def list_import_sources(
        self,
        exclude_project_id: str = "",
        include_cloud: bool = True,
        api_base: str = GITHUB_API_BASE,
    ) -> Dict[str, object]:
        """List local projects and `hachimitex-workspace` cloud papers available for cross-project file import."""
        exclude_ws_folder = ""
        if exclude_project_id:
            cur_proj = self.get_project(exclude_project_id)
            if cur_proj:
                exclude_ws_folder = self._workspace_folder_of(Path(str(cur_proj["path"]))) or ""

        sources: List[Dict[str, object]] = []
        local_ws_folders: set = set()

        for proj in self.list_projects():
            if not proj.get("exists"):
                continue
            pid = str(proj["id"])
            if pid == exclude_project_id:
                continue
            pdir = Path(str(proj["path"]))
            ws_folder = self._workspace_folder_of(pdir) or ""
            if ws_folder:
                local_ws_folders.add(ws_folder)
            files = self._scan_local_importable_files(pdir)
            bib_cnt = sum(1 for f in files if f["kind"] == "bib")
            sources.append(
                {
                    "source_kind": "local",
                    "source_id": pid,
                    "name": str(proj["name"]),
                    "workspace_folder": ws_folder,
                    "file_count": len(files),
                    "bib_count": bib_cnt,
                    "location_label": "本地 + 云端空间" if ws_folder else "本地项目",
                }
            )

        cloud_logged_in = False
        cloud_error = ""
        if include_cloud:
            token, _ = self.resolve_github_token()
            gh_st = self.get_github_status(include_gh_cli=False)
            if token and gh_st.get("logged_in"):
                cloud_logged_in = True
                try:
                    ws = self.github_get_workspace(sync_local=False, api_base=api_base)
                    for paper in ws.get("papers") or []:
                        folder = str(paper.get("folder") or "")
                        if not folder or folder == exclude_ws_folder:
                            continue
                        if folder in local_ws_folders:
                            continue
                        sources.append(
                            {
                                "source_kind": "workspace_cloud",
                                "source_id": folder,
                                "name": str(paper.get("name") or folder),
                                "workspace_folder": folder,
                                "file_count": int(paper.get("file_count") or 0),
                                "bib_count": None,
                                "location_label": f"云端空间 ({WORKSPACE_REPO_NAME})",
                            }
                        )
                except Exception as exc:
                    cloud_error = str(exc)

        return {
            "ok": True,
            "sources": sources,
            "cloud_logged_in": cloud_logged_in,
            "cloud_error": cloud_error,
        }

    def list_import_source_files(
        self,
        source_kind: str,
        source_id: str,
        api_base: str = GITHUB_API_BASE,
    ) -> Dict[str, object]:
        """List files inside a selected local project or `hachimitex-workspace` cloud paper."""
        kind = (source_kind or "local").strip().lower()
        sid = (source_id or "").strip()
        if not sid:
            raise ValueError("请选择来源项目")

        if kind == "local":
            proj = self.get_project(sid)
            if not proj:
                raise ValueError("来源本地项目不存在")
            pdir = Path(str(proj["path"]))
            if not pdir.is_dir():
                raise ValueError("来源项目目录不存在")
            files = self._scan_local_importable_files(pdir)
            return {
                "ok": True,
                "source_kind": "local",
                "source_id": sid,
                "source_name": str(proj["name"]),
                "files": files,
            }

        if kind == "workspace_cloud":
            token, _ = self.resolve_github_token()
            gh_st = self.get_github_status(include_gh_cli=False)
            if not token or not gh_st.get("logged_in"):
                raise ValueError("请先登录 GitHub 账号以浏览云端空间文件")
            owner = str(gh_st.get("login") or "").strip()
            client = GitHubClient(token, api_base=api_base)
            repo = client.ensure_workspace_repo(owner_login=owner, repo_name=WORKSPACE_REPO_NAME, private=True)
            branch = str(repo.get("default_branch") or "main")
            files = client.list_workspace_paper_files(
                owner=str(repo.get("owner") or owner),
                repo_name=str(repo["name"]),
                branch=branch,
                folder=sid,
            )
            return {
                "ok": True,
                "source_kind": "workspace_cloud",
                "source_id": sid,
                "source_name": sid,
                "files": files,
            }

        raise ValueError(f"不支持的导入来源类型：{kind}")

    def import_files_from_source(
        self,
        target_project_id: str,
        source_kind: str,
        source_id: str,
        file_paths: List[str],
        bib_mode: str = "merge",  # "merge" | "copy"
        target_bib: str = "",
        overwrite: bool = False,
        api_base: str = GITHUB_API_BASE,
    ) -> Dict[str, object]:
        """Import selected files (`.bib`, `.sty`, `.cls`, `.tex`, figures) from a local or cloud paper into target project."""
        target_proj = self.get_project(target_project_id)
        if not target_proj:
            raise ValueError("目标项目不存在")
        target_dir = Path(str(target_proj["path"])).resolve()
        if not target_dir.is_dir():
            raise ValueError("目标项目目录不存在")
        main_file = str(target_proj.get("main_file") or "main.tex")

        clean_paths = [
            str(fp).strip().replace("\\", "/").lstrip("/")
            for fp in (file_paths or [])
            if str(fp).strip()
        ]
        if not clean_paths:
            raise ValueError("请至少勾选一个要导入的文件")

        kind = (source_kind or "local").strip().lower()
        sid = (source_id or "").strip()
        if not sid:
            raise ValueError("缺少来源项目标识")

        src_dir: Optional[Path] = None
        gh_client: Optional[GitHubClient] = None
        gh_owner = ""
        gh_repo_name = WORKSPACE_REPO_NAME
        gh_branch = "main"

        if kind == "local":
            src_proj = self.get_project(sid)
            if not src_proj:
                raise ValueError("来源本地项目不存在")
            src_dir = Path(str(src_proj["path"])).resolve()
            if not src_dir.is_dir():
                raise ValueError("来源项目目录不存在")
        elif kind == "workspace_cloud":
            token, _ = self.resolve_github_token()
            gh_st = self.get_github_status(include_gh_cli=False)
            if not token or not gh_st.get("logged_in"):
                raise ValueError("请先登录 GitHub 账号以导入云端文件")
            gh_owner = str(gh_st.get("login") or "").strip()
            gh_client = GitHubClient(token, api_base=api_base)
            repo = gh_client.ensure_workspace_repo(owner_login=gh_owner, repo_name=WORKSPACE_REPO_NAME, private=True)
            gh_owner = str(repo.get("owner") or gh_owner)
            gh_repo_name = str(repo["name"])
            gh_branch = str(repo.get("default_branch") or "main")
        else:
            raise ValueError(f"不支持的导入来源类型：{kind}")

        self.create_snapshot(target_project_id, f"跨项目导入 {len(clean_paths)} 个文件前备份")

        _, default_bib, _ = resolve_project_bib_files(target_dir, main_file)
        chosen_bib = (target_bib or "").strip() or default_bib
        if not chosen_bib.endswith(".bib"):
            chosen_bib += ".bib"

        copied: List[Dict[str, object]] = []
        merged_bibs: List[Dict[str, object]] = []
        total_bib_added = 0
        total_bib_skipped = 0

        for rel in clean_paths:
            rel_parts = Path(rel).parts
            if not rel_parts or ".." in rel_parts or any(p.startswith(".") or p == "_build" for p in rel_parts):
                raise ValueError(f"非法文件路径：{rel}")

            if kind == "local":
                assert src_dir is not None
                src_fp = (src_dir / rel).resolve()
                if src_dir not in src_fp.parents or not src_fp.is_file():
                    raise ValueError(f"来源文件不存在：{rel}")
                raw_bytes = src_fp.read_bytes()
            else:
                assert gh_client is not None
                raw_bytes = gh_client.download_repo_file_bytes(
                    owner=gh_owner,
                    repo_name=gh_repo_name,
                    branch=gh_branch,
                    repo_path=f"{sid}/{rel}",
                )

            if len(raw_bytes) > 25 * 1024 * 1024:
                raise ValueError(f"文件过大（超过 25 MB）：{rel}")

            is_bib = rel.lower().endswith(".bib")
            if is_bib and bib_mode == "merge":
                bib_text = ""
                for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
                    try:
                        bib_text = raw_bytes.decode(enc)
                        break
                    except UnicodeDecodeError:
                        continue
                entries = parse_bib_entries(bib_text)
                existing_info = list_project_bib_entries(target_dir, main_file)
                existing_by_key = {
                    str(e.get("key") or ""): str(e.get("title") or "").strip().lower()
                    for e in existing_info.get("entries", [])
                }
                added_here = 0
                skipped_here = 0
                for ent in entries:
                    ek = str(ent.get("key") or "").strip()
                    et = str(ent.get("title") or "").strip().lower()
                    if ek and ek in existing_by_key and (not et or not existing_by_key[ek] or existing_by_key[ek] == et):
                        skipped_here += 1
                        continue
                    r = add_bibtex_entry_to_project(
                        target_dir,
                        bibtex=str(ent["raw"]),
                        bib_file=chosen_bib,
                        main_file=main_file,
                        title=str(ent.get("title") or ""),
                        doi=str(ent.get("doi") or ""),
                    )
                    if r.get("added"):
                        added_here += 1
                        existing_by_key[str(r.get("cite_key") or ek)] = et
                    else:
                        skipped_here += 1
                total_bib_added += added_here
                total_bib_skipped += skipped_here
                merged_bibs.append(
                    {
                        "source_path": rel,
                        "target_bib": chosen_bib,
                        "added": added_here,
                        "skipped": skipped_here,
                        "total_parsed": len(entries),
                    }
                )
                continue

            # Direct copy (safe collision handling so existing main.tex or files are never silently clobbered)
            dest = (target_dir / rel).resolve()
            if target_dir not in dest.parents:
                raise ValueError(f"非法目标路径：{rel}")
            renamed = False
            if dest.exists() and (not overwrite or rel == main_file):
                stem = dest.stem
                suf = dest.suffix
                cand = dest.with_name(f"{stem}_imported{suf}")
                idx = 2
                while cand.exists():
                    cand = dest.with_name(f"{stem}_imported_{idx}{suf}")
                    idx += 1
                dest = cand
                renamed = True
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw_bytes)
            dest_rel = str(dest.relative_to(target_dir)).replace("\\", "/")
            copied.append(
                {
                    "source_path": rel,
                    "dest_path": dest_rel,
                    "renamed": renamed,
                    "size": len(raw_bytes),
                }
            )

        self.touch_project(target_project_id)
        summary_parts: List[str] = []
        if merged_bibs:
            msg_bib = f"已智能合并 {total_bib_added} 条文献到 {chosen_bib}"
            if total_bib_skipped:
                msg_bib += f"（自动去重跳过 {total_bib_skipped} 条）"
            summary_parts.append(msg_bib)
        if copied:
            summary_parts.append(f"已复制 {len(copied)} 个文件到本项目")

        return {
            "ok": True,
            "copied": copied,
            "merged_bibs": merged_bibs,
            "total_bib_added": total_bib_added,
            "total_bib_skipped": total_bib_skipped,
            "target_bib": chosen_bib,
            "message": "；".join(summary_parts) or "导入完成",
        }

    # ---------- Per-Project Persisted AI Chat History ----------
    def get_ai_chat(self, project_id: str) -> Dict[str, object]:
        pid = (project_id or "").strip()
        if not pid:
            return {"ok": True, "messages": [], "history": [], "usage": {"prompt": 0, "completion": 0, "total": 0}}
        with self._conn() as conn:
            row = conn.execute(
                "SELECT messages_json, history_json, usage_json, updated_at FROM project_ai_chats WHERE project_id = ?",
                (pid,),
            ).fetchone()
        if not row:
            return {"ok": True, "messages": [], "history": [], "usage": {"prompt": 0, "completion": 0, "total": 0}}
        try:
            msgs = json.loads(row["messages_json"]) if row["messages_json"] else []
        except Exception:
            msgs = []
        try:
            hist = json.loads(row["history_json"]) if row["history_json"] else []
        except Exception:
            hist = []
        try:
            usage = json.loads(row["usage_json"]) if row["usage_json"] else {}
        except Exception:
            usage = {}
        return {
            "ok": True,
            "messages": msgs if isinstance(msgs, list) else [],
            "history": hist if isinstance(hist, list) else [],
            "usage": usage if isinstance(usage, dict) else {},
            "updated_at": float(row["updated_at"] or 0),
        }

    def save_ai_chat(
        self,
        project_id: str,
        messages: List[Dict[str, object]],
        history: List[Dict[str, object]],
        usage: Optional[Dict[str, object]] = None,
    ) -> Dict[str, object]:
        pid = (project_id or "").strip()
        if not pid:
            raise ValueError("缺少项目 ID")
        # Keep SQLite lean: cap at 40 messages and omit large base64 image blobs
        clean_msgs: List[Dict[str, object]] = []
        for m in (messages or [])[-40:]:
            if not isinstance(m, dict):
                continue
            item = dict(m)
            item["streaming"] = False
            if isinstance(item.get("images"), list):
                item["images"] = []  # avoid bloating SQLite with MBs of base64 screenshots
            clean_msgs.append(item)
        clean_hist = [h for h in (history or [])[-40:] if isinstance(h, dict)]
        clean_usage = usage if isinstance(usage, dict) else {}
        now = time.time()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO project_ai_chats
                (project_id, messages_json, history_json, usage_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    json.dumps(clean_msgs, ensure_ascii=False),
                    json.dumps(clean_hist, ensure_ascii=False),
                    json.dumps(clean_usage, ensure_ascii=False),
                    now,
                ),
            )
            conn.commit()
        return {"ok": True, "count": len(clean_msgs), "updated_at": now}

    def clear_ai_chat(self, project_id: str) -> Dict[str, object]:
        pid = (project_id or "").strip()
        with self._conn() as conn:
            conn.execute("DELETE FROM project_ai_chats WHERE project_id = ?", (pid,))
            conn.commit()
        return {"ok": True}

    # ---------- Per-Project AI Writing Rules / Persistent Memory ----------
    def get_ai_rules(self, project_id: str) -> Dict[str, object]:
        pid = (project_id or "").strip()
        if not pid:
            return {"ok": True, "rules": "", "updated_at": 0.0}
        with self._conn() as conn:
            row = conn.execute(
                "SELECT rules_text, updated_at FROM project_ai_rules WHERE project_id = ?",
                (pid,),
            ).fetchone()
        if not row:
            return {"ok": True, "rules": "", "updated_at": 0.0}
        return {
            "ok": True,
            "rules": str(row["rules_text"] or ""),
            "updated_at": float(row["updated_at"] or 0.0),
        }

    def save_ai_rules(self, project_id: str, rules_text: str) -> Dict[str, object]:
        pid = (project_id or "").strip()
        if not pid:
            raise ValueError("缺少项目 ID")
        cleaned = str(rules_text or "").replace("\r\n", "\n").strip()[:4000]
        now = time.time()
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO project_ai_rules (project_id, rules_text, updated_at) VALUES (?, ?, ?)",
                (pid, cleaned, now),
            )
            conn.commit()
        return {"ok": True, "rules": cleaned, "updated_at": now}

    def append_ai_rule(self, project_id: str, rule_line: str) -> Dict[str, object]:
        pid = (project_id or "").strip()
        if not pid:
            raise ValueError("缺少项目 ID")
        item = re.sub(r"\s+", " ", str(rule_line or "").strip())
        if not item:
            cur = self.get_ai_rules(pid)
            return {"ok": True, "rules": cur["rules"], "added": False, "updated_at": cur["updated_at"]}
        if len(item) > 280:
            item = item[:277].rstrip() + "…"
        cur_text = str(self.get_ai_rules(pid).get("rules") or "").strip()
        existing_lines = [ln.strip() for ln in cur_text.splitlines() if ln.strip()]
        norm_new = re.sub(r"^[-*•]\s*", "", item).strip().lower()
        for ex in existing_lines:
            if re.sub(r"^[-*•]\s*", "", ex).strip().lower() == norm_new:
                return {"ok": True, "rules": cur_text, "added": False, "updated_at": time.time()}
        bullet = item if re.match(r"^[-*•]\s+", item) else f"- {item}"
        merged = (cur_text + "\n" + bullet).strip() if cur_text else bullet
        saved = self.save_ai_rules(pid, merged)
        saved["added"] = True
        return saved
