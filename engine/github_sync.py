"""GitHub Authentication (OAuth Device Flow / gh CLI / PAT) & Auto-Sync Repo Client.

Zero-server, cross-platform (macOS + Windows) GitHub integration using Python stdlib only:
1. OAuth 2.0 Device Authorization Grant (no client_secret or backend server required).
2. One-click reuse of an already signed-in local `gh` CLI session.
3. Fallback Personal Access Token (PAT) sign-in with pre-filled GitHub scopes link.
4. Auto-creation of private LaTeX sync repositories (`POST /user/repos` + `hachimitex` topic).
5. Secure per-command Git authentication via `GIT_CONFIG_COUNT` HTTP extraHeader
   so tokens are NEVER written into `.git/config` or process command-line args.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

GITHUB_TOKEN_KEY = "github_oauth"
GITHUB_API_BASE = "https://api.github.com"
GITHUB_OAUTH_BASE = "https://github.com"
GITHUB_USER_AGENT = "Hachimitex/0.3"
HACHIMITEX_TOPIC = "hachimitex"
HACHIMITEX_COLLAB_TOPIC = "hachimitex-collab"
HACHIMITEX_DESC_TAG = "Synced by Hachimitex"
WORKSPACE_REPO_NAME = "hachimitex-workspace"
WORKSPACE_MANIFEST_FILE = "hachimitex-workspace.json"


def parse_github_owner_repo(remote_or_slug: str) -> Optional[Tuple[str, str]]:
    """Extract `(owner, repo)` from a GitHub HTTPS/SSH URL or `owner/repo` shorthand."""
    raw = (remote_or_slug or "").strip()
    if not raw:
        return None
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", raw):
        owner, repo = raw.split("/", 1)
        if repo.endswith(".git"):
            repo = repo[:-4]
        return (owner, repo) if owner and repo else None
    m = re.match(r"^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$", raw, re.IGNORECASE)
    if m:
        return (m.group(1), m.group(2))
    m2 = re.match(r"^git@github\.com:([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$", raw, re.IGNORECASE)
    if m2:
        return (m2.group(1), m2.group(2))
    return None

# Maintainer note: after deploying `deploy/github-oauth-worker/` (free Cloudflare Worker),
# fill in your public GitHub OAuth App Client ID and Worker URL here (or via env vars)
# so end users get zero-config 1-click browser login with NO device code and NO embedded secret!
DEFAULT_GITHUB_CLIENT_ID = os.environ.get("HACHIMITEX_GITHUB_CLIENT_ID", "Ov23liIaoxlE1albAPwb").strip()
DEFAULT_GITHUB_OAUTH_PROXY = os.environ.get(
    "HACHIMITEX_GITHUB_OAUTH_PROXY",
    "https://hachimitex-github-oauth.shilinli48.workers.dev",
).strip().rstrip("/")


def _no_window_kwargs() -> Dict[str, object]:
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def sanitize_repo_name(project_name: str, project_id: str = "", prefix: str = "hachimitex") -> str:
    """Convert an arbitrary (possibly Chinese) project title into a clean GitHub repository slug."""
    raw_name = (project_name or "").strip()
    raw_id = (project_id or "").strip()

    # Keep ASCII letters, digits, dots, underscores, hyphens
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", raw_name).strip("-._").lower()
    slug = re.sub(r"-{2,}", "-", slug)

    if len(slug) < 3 and raw_id:
        id_slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", raw_id).strip("-._").lower()
        id_slug = re.sub(r"-{2,}", "-", id_slug)
        if id_slug:
            slug = id_slug

    if not slug:
        slug = "paper"

    clean_prefix = re.sub(r"[^a-zA-Z0-9-]+", "", (prefix or "").lower())
    if clean_prefix and not slug.startswith(f"{clean_prefix}-") and slug != clean_prefix:
        full = f"{clean_prefix}-{slug}"
    else:
        full = slug

    full = re.sub(r"-{2,}", "-", full).strip("-._")
    return full[:80] or "hachimitex-paper"


def detect_local_gh_cli() -> Dict[str, object]:
    """Detect whether the official GitHub CLI (`gh`) is installed and currently signed in."""
    gh_bin = shutil.which("gh")
    if not gh_bin:
        return {"available": False, "signed_in": False}
    try:
        proc = subprocess.run(
            [gh_bin, "auth", "token"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            **_no_window_kwargs(),
        )
        has_tok = proc.returncode == 0 and bool((proc.stdout or "").strip())
        return {"available": True, "signed_in": has_tok}
    except (OSError, subprocess.SubprocessError):
        return {"available": True, "signed_in": False}


def read_gh_cli_token() -> Optional[str]:
    """Explicitly read the active GitHub token from local `gh` CLI when requested by the user."""
    gh_bin = shutil.which("gh")
    if not gh_bin:
        return None
    try:
        proc = subprocess.run(
            [gh_bin, "auth", "token"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            **_no_window_kwargs(),
        )
        if proc.returncode == 0:
            tok = (proc.stdout or "").strip()
            return tok or None
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def build_github_git_env(base_env: Dict[str, str], token: Optional[str], remote_url: str = "") -> Dict[str, str]:
    """Return a copy of `base_env` with GitHub HTTPS token injected via Git env config.

    Uses `GIT_CONFIG_COUNT` (Git >= 2.31) so the secret never touches `.git/config` or argv.
    """
    env = dict(base_env)
    env["GIT_TERMINAL_PROMPT"] = "0"
    tok = (token or "").strip()
    if not tok:
        return env

    low_url = (remote_url or "").strip().lower()
    # Apply to github.com HTTPS URLs (or default when cloning/pushing GitHub repos)
    if low_url and not low_url.startswith("https://github.com/") and not low_url.startswith("http://github.com/"):
        return env

    b64 = base64.b64encode(f"x-access-token:{tok}".encode("utf-8")).decode("ascii")
    try:
        count = int(env.get("GIT_CONFIG_COUNT", "0"))
    except ValueError:
        count = 0
    env[f"GIT_CONFIG_KEY_{count}"] = "http.https://github.com/.extraheader"
    env[f"GIT_CONFIG_VALUE_{count}"] = f"AUTHORIZATION: basic {b64}"
    env["GIT_CONFIG_COUNT"] = str(count + 1)
    return env


def _http_json(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    json_body: Optional[object] = None,
    form_body: Optional[Dict[str, str]] = None,
    timeout: int = 18,
) -> Tuple[int, Dict[str, object]]:
    hdrs = {
        "User-Agent": GITHUB_USER_AGENT,
        "Accept": "application/json",
    }
    if headers:
        hdrs.update(headers)

    data: Optional[bytes] = None
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json; charset=utf-8"
    elif form_body is not None:
        data = urllib.parse.urlencode(form_body).encode("utf-8")
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"

    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip() else {}
            if isinstance(parsed, list):
                return resp.status, {"items": parsed}
            return resp.status, parsed if isinstance(parsed, dict) else {"data": parsed}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        try:
            parsed = json.loads(raw) if raw.strip() else {}
            if not isinstance(parsed, dict):
                parsed = {"message": raw}
        except json.JSONDecodeError:
            parsed = {"message": raw or str(exc)}
        return exc.code, parsed
    except urllib.error.URLError as exc:
        raise ValueError(f"无法连接 GitHub（请检查网络或代理设置）：{exc.reason}") from exc


# ---------- GitHub One-Click Browser OAuth (Authorization Code + PKCE S256) ----------
def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def create_pkce_pair() -> Tuple[str, str]:
    """Generate RFC 7636 PKCE (code_verifier, S256 code_challenge)."""
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def encode_oauth_state(local_port: int, nonce: str) -> str:
    payload = json.dumps({"p": int(local_port), "n": nonce}, separators=(",", ":")).encode("utf-8")
    return _b64url(payload)


def decode_oauth_state(state: str) -> Optional[Dict[str, object]]:
    s = (state or "").strip()
    if not s:
        return None
    try:
        pad = "=" * ((4 - len(s) % 4) % 4)
        obj = json.loads(base64.urlsafe_b64decode((s + pad).encode("ascii")).decode("utf-8"))
        if isinstance(obj, dict) and "n" in obj and "p" in obj:
            return {"port": int(obj["p"]), "nonce": str(obj["n"])}
    except Exception:
        pass
    return None


def build_web_oauth_authorize_url(
    client_id: str,
    oauth_proxy_url: str,
    local_port: int,
    scope: str = "repo read:user",
    oauth_base: str = GITHUB_OAUTH_BASE,
) -> Dict[str, str]:
    """Build 1-click GitHub OAuth authorize URL using PKCE S256 and Worker callback relay."""
    cid = (client_id or "").strip()
    proxy = (oauth_proxy_url or "").strip().rstrip("/")
    if not cid:
        raise ValueError("尚未配置 GitHub OAuth App Client ID")
    if not proxy:
        raise ValueError("尚未配置 OAuth 回调中转地址（Cloudflare Worker URL）")

    verifier, challenge = create_pkce_pair()
    nonce = secrets.token_urlsafe(24)
    state = encode_oauth_state(local_port, nonce)
    redirect_uri = f"{proxy}/callback"

    qs = urllib.parse.urlencode(
        {
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "scope": scope,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    authorize_url = f"{oauth_base.rstrip('/')}/login/oauth/authorize?{qs}"
    return {
        "authorize_url": authorize_url,
        "redirect_uri": redirect_uri,
        "state": state,
        "nonce": nonce,
        "code_verifier": verifier,
        "code_challenge": challenge,
    }


def exchange_web_oauth_code(
    oauth_proxy_url: str,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str = "",
) -> Dict[str, object]:
    """Exchange temporary GitHub OAuth code + PKCE verifier via the stateless OAuth proxy Worker."""
    proxy = (oauth_proxy_url or "").strip().rstrip("/")
    if not proxy:
        raise ValueError("缺少 OAuth 中转服务地址")
    if not (code or "").strip():
        raise ValueError("回调缺少 GitHub 授权码 (code)")

    status, data = _http_json(
        f"{proxy}/exchange",
        method="POST",
        json_body={
            "code": code.strip(),
            "code_verifier": code_verifier.strip(),
            "redirect_uri": redirect_uri.strip(),
            "client_id": (client_id or "").strip(),
        },
        timeout=20,
    )
    if status >= 400 or data.get("error"):
        msg = str(data.get("error_description") or data.get("error") or data.get("message") or f"HTTP {status}")
        raise ValueError(f"GitHub 登录换取凭据失败：{msg}")
    tok = str(data.get("access_token") or "").strip()
    if not tok:
        raise ValueError("OAuth 中转服务未返回有效的 access_token")
    return {
        "access_token": tok,
        "scope": str(data.get("scope") or ""),
        "token_type": str(data.get("token_type") or "bearer"),
    }


# ---------- GitHub OAuth 2.0 Device Flow (Legacy Fallback) ----------
def start_device_flow(
    client_id: str,
    scope: str = "repo read:user",
    oauth_base: str = GITHUB_OAUTH_BASE,
) -> Dict[str, object]:
    """Initiate GitHub OAuth Device Authorization Flow (no client_secret needed)."""
    cid = (client_id or "").strip()
    if not cid:
        raise ValueError("尚未配置 GitHub OAuth App Client ID")

    url = f"{oauth_base.rstrip('/')}/login/device/code"
    status, data = _http_json(
        url,
        method="POST",
        form_body={"client_id": cid, "scope": scope},
    )
    if status >= 400 or data.get("error"):
        err_desc = str(data.get("error_description") or data.get("message") or data.get("error") or f"HTTP {status}")
        raise ValueError(f"启动 GitHub 设备授权失败：{err_desc}")

    return {
        "device_code": str(data.get("device_code") or ""),
        "user_code": str(data.get("user_code") or ""),
        "verification_uri": str(data.get("verification_uri") or "https://github.com/login/device"),
        "expires_in": int(data.get("expires_in") or 900),
        "interval": max(5, int(data.get("interval") or 5)),
    }


def poll_device_flow(
    client_id: str,
    device_code: str,
    oauth_base: str = GITHUB_OAUTH_BASE,
) -> Dict[str, object]:
    """Poll GitHub OAuth Device Flow once; returns pending / slow_down / authorized / expired / denied."""
    cid = (client_id or "").strip()
    dcode = (device_code or "").strip()
    if not cid or not dcode:
        raise ValueError("缺少 GitHub 授权参数")

    url = f"{oauth_base.rstrip('/')}/login/oauth/access_token"
    status, data = _http_json(
        url,
        method="POST",
        form_body={
            "client_id": cid,
            "device_code": dcode,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        },
    )

    if data.get("access_token"):
        return {
            "status": "authorized",
            "access_token": str(data["access_token"]),
            "scope": str(data.get("scope") or ""),
            "token_type": str(data.get("token_type") or "bearer"),
        }

    err = str(data.get("error") or "")
    if err == "authorization_pending":
        return {"status": "pending"}
    if err == "slow_down":
        return {"status": "slow_down", "interval": max(6, int(data.get("interval") or 10))}
    if err == "expired_token":
        return {"status": "expired", "error": "授权码已过期，请重新点击「使用 GitHub 登录」"}
    if err == "access_denied":
        return {"status": "denied", "error": "你已取消本次 GitHub 授权"}

    desc = str(data.get("error_description") or data.get("message") or err or f"HTTP {status}")
    return {"status": "error", "error": f"GitHub 授权失败：{desc}"}


# ---------- GitHub REST API Client ----------
class GitHubClient:
    def __init__(self, token: str, api_base: str = GITHUB_API_BASE) -> None:
        self.token = (token or "").strip()
        if not self.token:
            raise ValueError("请先登录 GitHub 账号")
        self.api_base = api_base.rstrip("/")

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def get_user(self) -> Dict[str, object]:
        status, data = _http_json(f"{self.api_base}/user", headers=self._headers())
        if status == 401:
            raise ValueError("GitHub 登录凭据无效或已过期，请重新登录")
        if status >= 400:
            raise ValueError(f"获取 GitHub 用户信息失败：{data.get('message') or status}")
        login = str(data.get("login") or "")
        return {
            "id": data.get("id"),
            "login": login,
            "name": str(data.get("name") or login),
            "email": str(data.get("email") or (f"{login}@users.noreply.github.com" if login else "")),
            "avatar_url": str(data.get("avatar_url") or ""),
            "html_url": str(data.get("html_url") or (f"https://github.com/{login}" if login else "")),
        }

    def get_repo(self, owner: str, name: str) -> Optional[Dict[str, object]]:
        url = f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(name)}"
        status, data = _http_json(url, headers=self._headers())
        if status == 404:
            return None
        if status >= 400:
            return None
        return self._normalize_repo(data)

    def _normalize_repo(self, raw: Dict[str, object]) -> Dict[str, object]:
        name = str(raw.get("name") or "")
        desc = str(raw.get("description") or "")
        language = str(raw.get("language") or "")
        topics_raw = raw.get("topics")
        topics = [str(t).lower() for t in topics_raw] if isinstance(topics_raw, list) else []
        desc_low = desc.lower()
        name_low = name.lower()

        # Exclude the Hachimitex desktop studio source repo itself from being treated as a paper
        is_app_self_repo = (
            name_low == "hachimitex"
            and (
                "desktop studio" in desc_low
                or "latex 桌面" in desc_low
                or "for macos & windows" in desc_low
            )
        )
        is_hachi = (not is_app_self_repo) and (
            HACHIMITEX_TOPIC in topics
            or name_low.startswith("hachimitex-")
            or "hachimitex" in desc_low
        )
        is_latex_repo = (not is_app_self_repo) and (
            is_hachi
            or language.lower() == "tex"
            or any(k in topics for k in ("latex", "tex", "paper", "thesis", "academic"))
            or any(k in desc_low for k in ("latex", "tex ", "论文", "thesis", "manuscript", "paper"))
        )
        owner_obj = raw.get("owner") if isinstance(raw.get("owner"), dict) else {}
        return {
            "id": raw.get("id"),
            "name": name,
            "full_name": str(raw.get("full_name") or ""),
            "owner": str(owner_obj.get("login") or ""),
            "private": bool(raw.get("private", True)),
            "description": desc,
            "language": language,
            "clone_url": str(raw.get("clone_url") or ""),
            "html_url": str(raw.get("html_url") or ""),
            "default_branch": str(raw.get("default_branch") or "main"),
            "updated_at": str(raw.get("updated_at") or ""),
            "size": int(raw.get("size") or 0),
            "topics": topics,
            "is_hachimitex": is_hachi,
            "is_latex_repo": is_latex_repo,
            "is_app_self_repo": is_app_self_repo,
        }

    def list_repos(self, per_page: int = 100) -> List[Dict[str, object]]:
        url = f"{self.api_base}/user/repos?affiliation=owner&sort=updated&direction=desc&per_page={max(1, min(100, per_page))}"
        status, data = _http_json(url, headers=self._headers())
        if status == 401:
            raise ValueError("GitHub 登录凭据已过期，请重新登录")
        if status >= 400:
            raise ValueError(f"获取 GitHub 仓库列表失败：{data.get('message') or status}")
        raw_items = data.get("items") if isinstance(data.get("items"), list) else []
        repos = [self._normalize_repo(r) for r in raw_items if isinstance(r, dict)]
        # Sort Hachimitex / LaTeX paper repos first (preserving recency via Python stable sort)
        repos.sort(
            key=lambda r: (
                0 if r["is_hachimitex"] else (1 if r["is_latex_repo"] else (3 if r["is_app_self_repo"] else 2))
            )
        )
        return repos

    def download_repo_zipball(self, owner: str, repo: str, ref: str, dest_dir: Path, timeout: int = 60) -> int:
        """Download & extract a GitHub repo archive via REST API (works even when git is not installed)."""
        branch_part = f"/{urllib.parse.quote(ref)}" if ref else ""
        url = f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}/zipball{branch_part}"
        req = urllib.request.Request(url, headers=self._headers(), method="GET")
        ctx = ssl.create_default_context()
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                raw_zip = resp.read()
        except urllib.error.HTTPError as exc:
            raise ValueError(f"下载云端仓库压缩包失败（HTTP {exc.code}），请确认网络与仓库访问权限") from exc
        except urllib.error.URLError as exc:
            raise ValueError(f"无法连接 GitHub 下载云端项目：{exc.reason}") from exc

        dest_dir.mkdir(parents=True, exist_ok=True)
        extracted = 0
        dest_resolved = dest_dir.resolve()
        with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                parts = Path(member.filename).parts
                if len(parts) <= 1:
                    continue
                rel_path = Path(*parts[1:])
                target = (dest_dir / rel_path).resolve()
                if dest_resolved not in target.parents and target != dest_resolved:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src_f, open(target, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)
                extracted += 1
        return extracted

    # ---------- Single Dedicated Private Workspace Repo (Zero /user/repos Scan!) ----------
    def ensure_workspace_repo(
        self,
        owner_login: str,
        repo_name: str = WORKSPACE_REPO_NAME,
        private: bool = True,
    ) -> Dict[str, object]:
        """Get or create the single dedicated private `hachimitex-workspace` repo.

        NEVER calls `/user/repos` GET — only reads/creates `<owner>/hachimitex-workspace`.
        """
        owner = (owner_login or "").strip()
        target = (repo_name or WORKSPACE_REPO_NAME).strip()
        if owner:
            existing = self.get_repo(owner, target)
            if existing:
                existing["created"] = False
                return existing

        status, data = _http_json(
            f"{self.api_base}/user/repos",
            method="POST",
            headers=self._headers(),
            json_body={
                "name": target,
                "private": bool(private),
                "description": f"{HACHIMITEX_DESC_TAG} — Dedicated Cloud Paper Workspace",
                "auto_init": True,
            },
        )
        if status in (200, 201):
            repo = self._normalize_repo(data)
            repo["created"] = True
            self._set_topics_best_effort(repo["owner"] or owner, repo["name"])
            return repo
        if status == 422 and owner:
            existing = self.get_repo(owner, target)
            if existing:
                existing["created"] = False
                return existing
        if status == 401:
            raise ValueError("GitHub 登录凭据已过期，请重新登录")
        if status == 403:
            raise ValueError("当前 GitHub Token 缺少 `repo` 权限，请重新授权登录")
        raise ValueError(f"初始化专用云端论文库 {target} 失败：{data.get('message') or f'HTTP {status}'}")

    def list_workspace_papers(
        self,
        owner: str,
        repo_name: str = WORKSPACE_REPO_NAME,
        branch: str = "main",
    ) -> List[Dict[str, object]]:
        """List paper subfolders inside ONLY `<owner>/hachimitex-workspace` (never scans other repos)."""
        ref = (branch or "main").strip()
        tree_url = f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo_name)}/git/trees/{urllib.parse.quote(ref)}?recursive=1"
        status, data = _http_json(tree_url, headers=self._headers(), timeout=18)
        if status in (404, 409):
            # 409 = empty repo with no commits yet
            return []
        if status == 401:
            raise ValueError("GitHub 登录凭据已过期，请重新登录")
        if status >= 400:
            raise ValueError(f"读取云端论文空间失败：{data.get('message') or status}")

        tree_items = data.get("tree") if isinstance(data.get("tree"), list) else []
        manifest_meta: Dict[str, Dict[str, object]] = {}
        has_manifest = any(
            isinstance(it, dict) and str(it.get("path") or "") == WORKSPACE_MANIFEST_FILE
            for it in tree_items
        )
        if has_manifest:
            m_url = f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo_name)}/contents/{WORKSPACE_MANIFEST_FILE}?ref={urllib.parse.quote(ref)}"
            ms, mdata = _http_json(m_url, headers=self._headers(), timeout=12)
            if ms == 200 and isinstance(mdata.get("content"), str):
                try:
                    raw_txt = base64.b64decode(mdata["content"]).decode("utf-8", errors="replace")
                    parsed = json.loads(raw_txt)
                    if isinstance(parsed, dict) and isinstance(parsed.get("papers"), dict):
                        manifest_meta = parsed["papers"]
                except Exception:
                    pass

        by_folder: Dict[str, List[str]] = {}
        for it in tree_items:
            if not isinstance(it, dict) or it.get("type") != "blob":
                continue
            rel = str(it.get("path") or "")
            if "/" not in rel:
                continue
            top, rest = rel.split("/", 1)
            if not top or top.startswith(".") or top == "_build":
                continue
            by_folder.setdefault(top, []).append(rest)

        papers: List[Dict[str, object]] = []
        for folder, files in sorted(by_folder.items()):
            meta = manifest_meta.get(folder) if isinstance(manifest_meta.get(folder), dict) else {}
            tex_files = [f for f in files if f.lower().endswith(".tex")]
            main_file = str(meta.get("main_file") or "")
            if not main_file or main_file not in files:
                if "main.tex" in tex_files:
                    main_file = "main.tex"
                elif tex_files:
                    main_file = sorted(tex_files)[0]
                else:
                    main_file = "main.tex"
            papers.append(
                {
                    "folder": folder,
                    "name": str(meta.get("name") or folder),
                    "main_file": main_file,
                    "file_count": len(files),
                    "has_tex": bool(tex_files),
                    "updated_at": str(meta.get("updated_at") or ""),
                }
            )
        return papers

    def download_workspace_subfolder(
        self,
        owner: str,
        repo_name: str,
        ref: str,
        folder: str,
        dest_dir: Path,
        timeout: int = 60,
    ) -> int:
        """Extract ONLY a single paper subfolder from `<owner>/hachimitex-workspace` zipball (zero-Git fallback)."""
        branch_part = f"/{urllib.parse.quote(ref)}" if ref else ""
        url = f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo_name)}/zipball{branch_part}"
        req = urllib.request.Request(url, headers=self._headers(), method="GET")
        ctx = ssl.create_default_context()
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                raw_zip = resp.read()
        except urllib.error.HTTPError as exc:
            raise ValueError(f"下载云端论文包失败（HTTP {exc.code}）") from exc
        except urllib.error.URLError as exc:
            raise ValueError(f"无法连接 GitHub 下载云端论文：{exc.reason}") from exc

        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_resolved = dest_dir.resolve()
        extracted = 0
        with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                parts = Path(member.filename).parts
                if len(parts) <= 2 or parts[1] != folder:
                    continue
                rel_path = Path(*parts[2:])
                target = (dest_dir / rel_path).resolve()
                if dest_resolved not in target.parents and target != dest_resolved:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src_f, open(target, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)
                extracted += 1
        return extracted

    def list_workspace_paper_files(
        self,
        owner: str,
        repo_name: str = WORKSPACE_REPO_NAME,
        branch: str = "main",
        folder: str = "",
    ) -> List[Dict[str, object]]:
        """List importable files inside a single paper folder of `<owner>/hachimitex-workspace`."""
        clean_folder = (folder or "").strip().strip("/")
        if not clean_folder:
            raise ValueError("缺少云端论文目录名")
        ref = (branch or "main").strip()
        tree_url = (
            f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo_name)}"
            f"/git/trees/{urllib.parse.quote(ref)}?recursive=1"
        )
        status, data = _http_json(tree_url, headers=self._headers(), timeout=18)
        if status == 401:
            raise ValueError("GitHub 登录凭据已过期，请重新登录")
        if status in (404, 409):
            return []
        if status >= 400:
            raise ValueError(f"读取云端论文文件列表失败：{data.get('message') or status}")

        prefix = f"{clean_folder}/"
        ignore_exts = {
            ".aux", ".log", ".out", ".toc", ".nav", ".snm", ".bbl", ".blg",
            ".fls", ".fdb_latexmk", ".gz", ".synctex", ".xdv", ".dvi", ".lof", ".lot",
        }
        tree_items = data.get("tree") if isinstance(data.get("tree"), list) else []
        out: List[Dict[str, object]] = []
        for it in tree_items:
            if not isinstance(it, dict) or it.get("type") != "blob":
                continue
            full_path = str(it.get("path") or "")
            if not full_path.startswith(prefix):
                continue
            rel = full_path[len(prefix) :]
            if not rel:
                continue
            parts = Path(rel).parts
            if any(part.startswith(".") or part == "_build" for part in parts):
                continue
            ext = Path(rel).suffix.lower()
            if ext in ignore_exts:
                continue
            if ext == ".bib":
                kind = "bib"
            elif ext == ".tex":
                kind = "tex"
            elif ext in {".cls", ".sty", ".bst", ".def", ".cfg"}:
                kind = "style"
            elif ext in {".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg", ".webp"}:
                kind = "image"
            else:
                kind = "other"
            out.append(
                {
                    "path": rel,
                    "name": Path(rel).name,
                    "ext": ext,
                    "size": int(it.get("size") or 0),
                    "kind": kind,
                }
            )
        # Prioritize .bib, style files, .tex, figures
        rank = {"bib": 0, "style": 1, "tex": 2, "image": 3, "other": 4}
        out.sort(key=lambda x: (rank.get(str(x["kind"]), 9), str(x["path"]).lower()))
        return out

    def download_repo_file_bytes(
        self,
        owner: str,
        repo_name: str,
        branch: str,
        repo_path: str,
        timeout: int = 30,
    ) -> bytes:
        """Download a single file's raw bytes from a GitHub repo via Contents API (with Git Blob fallback)."""
        clean_path = (repo_path or "").strip().lstrip("/")
        if not clean_path or ".." in Path(clean_path).parts:
            raise ValueError("非法云端文件路径")
        quoted_path = "/".join(urllib.parse.quote(seg, safe="") for seg in clean_path.split("/"))
        ref = (branch or "main").strip()
        url = (
            f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo_name)}"
            f"/contents/{quoted_path}?ref={urllib.parse.quote(ref)}"
        )
        status, data = _http_json(url, headers=self._headers(), timeout=timeout)
        if status == 401:
            raise ValueError("GitHub 登录凭据已过期，请重新登录")
        if status == 404:
            raise ValueError(f"云端未找到文件：{clean_path}")
        if status >= 400:
            raise ValueError(f"下载云端文件失败：{data.get('message') or f'HTTP {status}'}")

        if isinstance(data.get("content"), str) and str(data.get("encoding") or "base64").lower() == "base64":
            return base64.b64decode(data["content"])

        sha = str(data.get("sha") or "").strip()
        if sha:
            blob_url = (
                f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo_name)}"
                f"/git/blobs/{urllib.parse.quote(sha)}"
            )
            bs, bdata = _http_json(blob_url, headers=self._headers(), timeout=timeout)
            if bs == 200 and isinstance(bdata.get("content"), str):
                return base64.b64decode(bdata["content"])
        raise ValueError(f"无法读取云端文件内容：{clean_path}")

    def _set_topics_best_effort(self, owner: str, name: str, extra_topics: Optional[List[str]] = None) -> None:
        if not owner or not name:
            return
        names = [HACHIMITEX_TOPIC, "latex"]
        for t in (extra_topics or []):
            if t and t not in names:
                names.append(t)
        url = f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(name)}/topics"
        try:
            _http_json(
                url,
                method="PUT",
                headers=self._headers(),
                json_body={"names": names},
                timeout=10,
            )
        except Exception:
            pass

    # ---------- Single-Paper Collaboration APIs (Zero /user/repos Scan!) ----------
    def list_collaborators(self, owner: str, repo: str) -> List[Dict[str, object]]:
        url = f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}/collaborators?affiliation=all&per_page=100"
        status, data = _http_json(url, headers=self._headers(), timeout=15)
        if status == 401:
            raise ValueError("GitHub 登录凭据已过期，请重新登录")
        if status == 403:
            # Non-admin collaborators may not have permission to list all collaborators
            return []
        if status >= 400:
            raise ValueError(f"读取协作者列表失败：{data.get('message') or status}")
        raw_items = data.get("items") if isinstance(data.get("items"), list) else []
        out: List[Dict[str, object]] = []
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            perms = it.get("permissions") if isinstance(it.get("permissions"), dict) else {}
            role = str(it.get("role_name") or "")
            if perms.get("admin") or role == "admin":
                perm_code = "admin"
                perm_zh = "管理者"
            elif perms.get("push") or role in ("write", "maintain"):
                perm_code = "push"
                perm_zh = "共同编辑"
            else:
                perm_code = "pull"
                perm_zh = "仅审阅"
            out.append(
                {
                    "login": str(it.get("login") or ""),
                    "avatar_url": str(it.get("avatar_url") or ""),
                    "html_url": str(it.get("html_url") or ""),
                    "permission": perm_code,
                    "permission_zh": perm_zh,
                }
            )
        return out

    def list_repo_invitations(self, owner: str, repo: str) -> List[Dict[str, object]]:
        url = f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}/invitations?per_page=100"
        status, data = _http_json(url, headers=self._headers(), timeout=15)
        if status in (403, 404):
            return []
        if status == 401:
            raise ValueError("GitHub 登录凭据已过期，请重新登录")
        if status >= 400:
            return []
        raw_items = data.get("items") if isinstance(data.get("items"), list) else []
        out: List[Dict[str, object]] = []
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            inv = it.get("invitee") if isinstance(it.get("invitee"), dict) else {}
            perm = str(it.get("permissions") or "write").lower()
            perm_zh = "共同编辑" if perm in ("write", "push", "admin", "maintain") else "仅审阅"
            out.append(
                {
                    "id": it.get("id"),
                    "login": str(inv.get("login") or ""),
                    "avatar_url": str(inv.get("avatar_url") or ""),
                    "permission": "push" if perm in ("write", "push") else ("pull" if perm in ("read", "pull") else perm),
                    "permission_zh": perm_zh,
                    "created_at": str(it.get("created_at") or ""),
                    "html_url": str(it.get("html_url") or ""),
                }
            )
        return out

    def invite_collaborator(
        self,
        owner: str,
        repo: str,
        username: str,
        permission: str = "push",
    ) -> Dict[str, object]:
        clean_user = (username or "").strip().lstrip("@")
        if not clean_user or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", clean_user):
            raise ValueError("请输入有效的 GitHub 用户名（如 alice-math）")
        perm = "pull" if str(permission or "").strip().lower() in ("pull", "read") else "push"
        url = (
            f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}"
            f"/collaborators/{urllib.parse.quote(clean_user)}"
        )
        status, data = _http_json(
            url,
            method="PUT",
            headers=self._headers(),
            json_body={"permission": perm},
            timeout=15,
        )
        if status == 201:
            return {
                "ok": True,
                "status": "invited",
                "username": clean_user,
                "permission": perm,
                "invitation_id": data.get("id"),
                "message": f"已向 @{clean_user} 发送协作邀请（{'共同编辑' if perm == 'push' else '仅审阅'}）",
            }
        if status == 204:
            return {
                "ok": True,
                "status": "already_collaborator",
                "username": clean_user,
                "permission": perm,
                "message": f"@{clean_user} 已是该论文协作者（权限已更新）",
            }
        if status == 401:
            raise ValueError("GitHub 登录凭据已过期，请重新登录")
        if status == 403:
            raise ValueError("只有该协作仓库的创建者/管理员可以邀请协作者")
        if status == 404:
            raise ValueError(f"未找到 GitHub 用户 @{clean_user}，或无权操作仓库 {owner}/{repo}")
        if status == 422:
            msg = str(data.get("message") or "无法邀请该用户（可能是仓库拥有者本人）")
            raise ValueError(f"邀请失败：{msg}")
        raise ValueError(f"邀请 @{clean_user} 失败：{data.get('message') or f'HTTP {status}'}")

    def remove_collaborator(self, owner: str, repo: str, username: str) -> Dict[str, object]:
        clean_user = (username or "").strip().lstrip("@")
        if not clean_user:
            raise ValueError("缺少协作者用户名")
        url = (
            f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}"
            f"/collaborators/{urllib.parse.quote(clean_user)}"
        )
        status, data = _http_json(url, method="DELETE", headers=self._headers(), timeout=15)
        if status in (200, 204):
            return {"ok": True, "username": clean_user, "message": f"已移除协作者 @{clean_user}"}
        if status == 403:
            raise ValueError("只有仓库管理员可以移除协作者")
        raise ValueError(f"移除协作者失败：{data.get('message') or f'HTTP {status}'}")

    def cancel_repo_invitation(self, owner: str, repo: str, invitation_id: int) -> Dict[str, object]:
        url = (
            f"{self.api_base}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}"
            f"/invitations/{int(invitation_id)}"
        )
        status, data = _http_json(url, method="DELETE", headers=self._headers(), timeout=15)
        if status in (200, 204):
            return {"ok": True, "invitation_id": int(invitation_id), "message": "已撤回该协作邀请"}
        raise ValueError(f"撤回邀请失败：{data.get('message') or f'HTTP {status}'}")

    def list_my_invitations(self) -> List[Dict[str, object]]:
        """List ONLY pending repository invitations addressed to the signed-in user (zero /user/repos scan)."""
        url = f"{self.api_base}/user/repository_invitations?per_page=50"
        status, data = _http_json(url, headers=self._headers(), timeout=15)
        if status == 401:
            raise ValueError("GitHub 登录凭据已过期，请重新登录")
        if status >= 400:
            raise ValueError(f"获取协作邀请失败：{data.get('message') or status}")
        raw_items = data.get("items") if isinstance(data.get("items"), list) else []
        out: List[Dict[str, object]] = []
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            repo_raw = it.get("repository") if isinstance(it.get("repository"), dict) else {}
            inviter = it.get("inviter") if isinstance(it.get("inviter"), dict) else {}
            norm_repo = self._normalize_repo(repo_raw) if repo_raw else {}
            perm = str(it.get("permissions") or "write").lower()
            out.append(
                {
                    "id": it.get("id"),
                    "repo_name": norm_repo.get("name") or str(repo_raw.get("name") or ""),
                    "repo_full_name": norm_repo.get("full_name") or str(repo_raw.get("full_name") or ""),
                    "repo_owner": norm_repo.get("owner") or "",
                    "clone_url": norm_repo.get("clone_url") or str(repo_raw.get("clone_url") or ""),
                    "html_url": norm_repo.get("html_url") or str(repo_raw.get("html_url") or ""),
                    "default_branch": norm_repo.get("default_branch") or "main",
                    "private": bool(repo_raw.get("private", True)),
                    "description": str(repo_raw.get("description") or ""),
                    "inviter_login": str(inviter.get("login") or ""),
                    "inviter_avatar": str(inviter.get("avatar_url") or ""),
                    "permission": "push" if perm in ("write", "push", "admin", "maintain") else "pull",
                    "permission_zh": "共同编辑" if perm in ("write", "push", "admin", "maintain") else "仅审阅",
                    "created_at": str(it.get("created_at") or ""),
                    "is_hachimitex": bool(norm_repo.get("is_hachimitex")),
                }
            )
        return out

    def accept_invitation(self, invitation_id: int) -> Dict[str, object]:
        url = f"{self.api_base}/user/repository_invitations/{int(invitation_id)}"
        status, data = _http_json(url, method="PATCH", headers=self._headers(), timeout=15)
        if status in (200, 204):
            return {"ok": True, "invitation_id": int(invitation_id)}
        if status == 404:
            raise ValueError("该协作邀请已失效或已被处理")
        raise ValueError(f"接受协作邀请失败：{data.get('message') or f'HTTP {status}'}")

    def decline_invitation(self, invitation_id: int) -> Dict[str, object]:
        url = f"{self.api_base}/user/repository_invitations/{int(invitation_id)}"
        status, data = _http_json(url, method="DELETE", headers=self._headers(), timeout=15)
        if status in (200, 204):
            return {"ok": True, "invitation_id": int(invitation_id)}
        raise ValueError(f"忽略协作邀请失败：{data.get('message') or f'HTTP {status}'}")

    def create_sync_repo(
        self,
        desired_name: str,
        private: bool = True,
        project_display_name: str = "",
        owner_login: str = "",
        auto_dedup: bool = True,
    ) -> Dict[str, object]:
        """Create a GitHub sync repository (private by default) and tag it with `hachimitex`.

        If `desired_name` already exists on the user's account:
        - If the existing repo is empty (`size == 0`), reuses it cleanly.
        - Otherwise, when `auto_dedup=True`, appends `-2`, `-3`, ... until a free name succeeds.
        """
        base_name = sanitize_repo_name(desired_name, prefix="")
        desc = f"{HACHIMITEX_DESC_TAG}: {project_display_name}" if project_display_name else f"{HACHIMITEX_DESC_TAG} LaTeX Studio"
        desc = desc[:200]

        attempts = [base_name] + ([f"{base_name}-{i}" for i in range(2, 7)] if auto_dedup else [])
        last_err = ""

        for idx, cand_name in enumerate(attempts):
            status, data = _http_json(
                f"{self.api_base}/user/repos",
                method="POST",
                headers=self._headers(),
                json_body={
                    "name": cand_name,
                    "private": bool(private),
                    "description": desc,
                    "auto_init": False,
                },
            )
            if status in (200, 201):
                repo = self._normalize_repo(data)
                repo["reused"] = False
                self._set_topics_best_effort(repo["owner"] or owner_login, repo["name"])
                repo["is_hachimitex"] = True
                return repo

            if status == 401:
                raise ValueError("GitHub 登录凭据已过期，请重新登录")
            if status == 403:
                raise ValueError("当前 GitHub Token 缺少 `repo` 建库权限，请重新授权登录并勾选 repo 权限")

            # 422 Unprocessable Entity -> typically "name already exists on this account"
            if status == 422:
                if idx == 0 and owner_login:
                    existing = self.get_repo(owner_login, cand_name)
                    if existing and int(existing.get("size", 1)) == 0:
                        existing["reused"] = True
                        self._set_topics_best_effort(owner_login, cand_name)
                        return existing
                last_err = str(data.get("message") or "仓库名已存在")
                continue

            raise ValueError(f"创建 GitHub 仓库失败：{data.get('message') or f'HTTP {status}'}")

        raise ValueError(f"创建 GitHub 仓库失败：{last_err or '同名仓库已存在，请换一个仓库名'}")
