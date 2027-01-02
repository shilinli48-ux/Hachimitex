"""GitHub-Backed Paper Collaboration, Safe Merge & Visual Conflict Resolution for Hachimitex.

Design principles (Privacy-First & Zero-Server):
1. Personal papers stay inside the private `hachimitex-workspace` repo. Sharing a paper creates
   an isolated private collaboration repo (`hachimitex-collab-<slug>`) for ONLY that paper,
   never exposing any other papers or scanning unrelated user repositories.
2. Co-author invitations use GitHub Collaborators & `/user/repository_invitations` APIs directly
   with the existing `repo read:user` OAuth session (no extra servers, no re-authorization).
3. Background remote update checks run read-only `git fetch` (zero commit pollution).
4. Smart 3-way merge auto-merges non-overlapping edits and `.hachimitex/comments.json`, and
   surfaces same-line conflicts as structured hunks for visual chunk-by-chunk resolution
   (never dumping raw `<<<<<<< HEAD` markers into the editor).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .github_sync import (
    GITHUB_API_BASE,
    HACHIMITEX_COLLAB_TOPIC,
    GitHubClient,
    parse_github_owner_repo,
    sanitize_repo_name,
)
from .sync import LATEX_GITIGNORE, WorkspaceStore, find_git_bin

COMMENTS_REL_PATH = ".hachimitex/comments.json"
CONFLICT_START_RE = re.compile(r"^<{7}(?:\s+(.*))?$")
CONFLICT_SEP_RE = re.compile(r"^={7}$")
CONFLICT_END_RE = re.compile(r"^>{7}(?:\s+(.*))?$")


def merge_comments_json_texts(ours_text: str, theirs_text: str) -> str:
    """Deterministically union-merge two `.hachimitex/comments.json` blobs by comment ID (LWW + tombstones)."""
    def _load(txt: str) -> Tuple[Dict[str, Dict[str, object]], Dict[str, float]]:
        comments: Dict[str, Dict[str, object]] = {}
        deleted: Dict[str, float] = {}
        if not (txt or "").strip():
            return comments, deleted
        try:
            obj = json.loads(txt)
        except json.JSONDecodeError:
            return comments, deleted
        if not isinstance(obj, dict):
            return comments, deleted
        if isinstance(obj.get("deleted"), dict):
            for k, v in obj["deleted"].items():
                deleted[str(k)] = float(v or 0)
        if isinstance(obj.get("comments"), list):
            for it in obj["comments"]:
                if isinstance(it, dict) and it.get("id"):
                    comments[str(it["id"])] = dict(it)
        return comments, deleted

    c_ours, d_ours = _load(ours_text)
    c_theirs, d_theirs = _load(theirs_text)

    merged_deleted: Dict[str, float] = dict(d_ours)
    for k, ts in d_theirs.items():
        merged_deleted[k] = max(merged_deleted.get(k, 0.0), ts)

    merged_comments: Dict[str, Dict[str, object]] = {}
    all_ids = set(c_ours.keys()) | set(c_theirs.keys())
    for cid in all_ids:
        a = c_ours.get(cid)
        b = c_theirs.get(cid)
        if a and b:
            ts_a = float(a.get("updated_at") or a.get("created_at") or 0)
            ts_b = float(b.get("updated_at") or b.get("created_at") or 0)
            winner = a if ts_a >= ts_b else b
        else:
            winner = a or b
        assert winner is not None
        win_ts = float(winner.get("updated_at") or winner.get("created_at") or 0)
        if cid in merged_deleted and merged_deleted[cid] >= win_ts:
            continue
        merged_comments[cid] = winner

    ordered = sorted(
        merged_comments.values(),
        key=lambda x: (bool(x.get("resolved")), -float(x.get("created_at") or 0)),
    )
    return json.dumps({"version": 1, "comments": ordered, "deleted": merged_deleted}, ensure_ascii=False, indent=2) + "\n"


def parse_conflict_hunks(content: str) -> Dict[str, object]:
    """Parse standard Git conflict markers (`<<<<<<<` / `=======` / `>>>>>>>`) into structured segments & hunks."""
    lines = content.splitlines()
    segments: List[Dict[str, object]] = []
    conflicts: List[Dict[str, object]] = []
    common_buf: List[str] = []

    def flush_common() -> None:
        if common_buf:
            segments.append({"kind": "common", "lines": list(common_buf)})
            common_buf.clear()

    i = 0
    n = len(lines)
    while i < n:
        m_start = CONFLICT_START_RE.match(lines[i])
        if not m_start:
            common_buf.append(lines[i])
            i += 1
            continue

        # Look ahead for matching ======= and >>>>>>>
        ours_label = (m_start.group(1) or "我的版本").strip()
        j = i + 1
        sep_idx = -1
        end_idx = -1
        theirs_label = "合作者版本"
        while j < n:
            if sep_idx == -1 and CONFLICT_SEP_RE.match(lines[j]):
                sep_idx = j
            elif sep_idx != -1:
                m_end = CONFLICT_END_RE.match(lines[j])
                if m_end:
                    end_idx = j
                    theirs_label = (m_end.group(1) or "合作者版本").strip()
                    break
            j += 1

        if sep_idx == -1 or end_idx == -1:
            common_buf.append(lines[i])
            i += 1
            continue

        flush_common()
        ours_lines = lines[i + 1 : sep_idx]
        theirs_lines = lines[sep_idx + 1 : end_idx]
        cid = len(conflicts)
        hunk = {
            "id": cid,
            "start_line": i + 1,
            "ours_label": ours_label,
            "theirs_label": theirs_label,
            "ours_lines": ours_lines,
            "theirs_lines": theirs_lines,
            "ours": "\n".join(ours_lines),
            "theirs": "\n".join(theirs_lines),
        }
        conflicts.append(hunk)
        segments.append({"kind": "conflict", "id": cid, **hunk})
        i = end_idx + 1

    flush_common()
    return {
        "has_conflicts": len(conflicts) > 0,
        "conflict_count": len(conflicts),
        "segments": segments,
        "conflicts": conflicts,
        "ends_with_newline": content.endswith("\n"),
    }


def _ensure_git_identity(store: WorkspaceStore, repo_dir: Path) -> None:
    gh_st = store.get_github_status(include_gh_cli=False)
    fallback_name = str(gh_st.get("name") or gh_st.get("login") or "Hachimitex Author")
    fallback_email = str(gh_st.get("email") or "author@hachimitex.local")
    if store._run_git(repo_dir, ["config", "user.name"]).returncode != 0:
        store._run_git(repo_dir, ["config", "user.name", fallback_name])
    if store._run_git(repo_dir, ["config", "user.email"]).returncode != 0:
        store._run_git(repo_dir, ["config", "user.email", fallback_email])


def _get_unmerged_files(store: WorkspaceStore, repo_dir: Path) -> List[str]:
    proc = store._run_git(repo_dir, ["diff", "--name-only", "--diff-filter=U"])
    if proc.returncode != 0:
        return []
    return [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]


def _auto_resolve_comments_conflict(store: WorkspaceStore, repo_dir: Path) -> bool:
    """If `.hachimitex/comments.json` (root or subfolder) is conflicted during merge, auto-merge via JSON union."""
    unmerged = _get_unmerged_files(store, repo_dir)
    resolved_any = False
    for rel in unmerged:
        if rel != COMMENTS_REL_PATH and not rel.endswith("/" + COMMENTS_REL_PATH):
            continue
        ours_p = store._run_git(repo_dir, ["show", f":2:{rel}"])
        theirs_p = store._run_git(repo_dir, ["show", f":3:{rel}"])
        ours_txt = ours_p.stdout if ours_p.returncode == 0 else ""
        theirs_txt = theirs_p.stdout if theirs_p.returncode == 0 else ""
        merged = merge_comments_json_texts(ours_txt, theirs_txt)
        target = repo_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(merged, encoding="utf-8")
        store._run_git(repo_dir, ["add", "--", rel])
        resolved_any = True
    return resolved_any


def _copy_paper_to_standalone_dir(store: WorkspaceStore, src_dir: Path, slug: str) -> Path:
    base = sanitize_repo_name(slug or "paper", prefix="")
    dest_dir = store.projects_dir / f"{base}-collab"
    idx = 2
    while dest_dir.exists():
        dest_dir = store.projects_dir / f"{base}-collab-{idx}"
        idx += 1
    dest_dir.mkdir(parents=True, exist_ok=True)
    for rel, fp in store._collect_sync_files(src_dir):
        dst = dest_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(fp, dst)
    # Also preserve synced comments file if present
    src_cmt = src_dir / COMMENTS_REL_PATH
    if src_cmt.is_file():
        dst_cmt = dest_dir / COMMENTS_REL_PATH
        dst_cmt.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_cmt, dst_cmt)
    return dest_dir


def share_project_as_collab_repo(
    store: WorkspaceStore,
    project_id: str,
    repo_name: str = "",
    invite_usernames: Optional[List[str]] = None,
    permission: str = "push",
    api_base: str = GITHUB_API_BASE,
) -> Dict[str, object]:
    """Create an isolated private GitHub repo for ONLY this paper (never exposing `hachimitex-workspace`),
    push its files & comments, and optionally invite initial co-authors.
    """
    proj = store.get_project(project_id)
    if not proj:
        raise ValueError("项目不存在")
    token, _ = store.resolve_github_token()
    gh_st = store.get_github_status(include_gh_cli=False)
    if not token or not gh_st.get("logged_in"):
        raise ValueError("请先登录 GitHub 账号后再开启论文共享协作")
    if not find_git_bin():
        raise ValueError("共享协作需要本机安装 Git（Windows 可运行 winget install Git.Git）")

    proj_dir = Path(str(proj["path"]))
    st = store.git_status(project_id)
    client = GitHubClient(token, api_base=api_base)
    owner_login = str(gh_st.get("login") or "").strip()

    created_new = False
    repo_info: Optional[Dict[str, object]] = None
    target_owner = ""
    target_repo = ""

    # If ALREADY a standalone GitHub repo (not inside personal hachimitex-workspace), reuse it directly!
    if st.get("is_repo") and not st.get("is_workspace") and st.get("is_github_remote"):
        parsed = parse_github_owner_repo(str(st.get("remote_url") or ""))
        if parsed:
            target_owner, target_repo = parsed
            repo_info = client.get_repo(target_owner, target_repo) or {
                "owner": target_owner,
                "name": target_repo,
                "full_name": f"{target_owner}/{target_repo}",
                "clone_url": str(st.get("remote_url") or ""),
                "html_url": str(st.get("remote_html_url") or f"https://github.com/{target_owner}/{target_repo}"),
                "private": True,
            }
    else:
        slug = sanitize_repo_name(str(proj.get("name") or ""), str(proj.get("id") or ""), prefix="")
        desired = (repo_name or "").strip() or f"hachimitex-collab-{slug}"
        repo_info = client.create_sync_repo(
            desired_name=desired,
            private=True,
            project_display_name=f"Collaborative Paper: {proj['name']}",
            owner_login=owner_login,
            auto_dedup=True,
        )
        target_owner = str(repo_info.get("owner") or owner_login)
        target_repo = str(repo_info.get("name") or desired)
        client._set_topics_best_effort(target_owner, target_repo, extra_topics=[HACHIMITEX_COLLAB_TOPIC])
        clone_url = str(repo_info.get("clone_url") or "")
        if not clone_url:
            raise ValueError("协作仓库创建成功但未返回 clone_url")

        # If project lived inside shared personal `hachimitex-workspace`, split ONLY this paper into its own folder!
        if st.get("is_workspace"):
            new_dir = _copy_paper_to_standalone_dir(store, proj_dir, slug)
            with store._conn() as conn:
                conn.execute(
                    "UPDATE projects SET path = ?, updated_at = ? WHERE id = ?",
                    (str(new_dir.resolve()), time.time(), project_id),
                )
                conn.commit()
            proj_dir = new_dir

        # Ensure .gitignore excludes build clutter while allowing .hachimitex/comments.json
        gi = proj_dir / ".gitignore"
        if not gi.exists():
            gi.write_text(LATEX_GITIGNORE, encoding="utf-8")

        store.git_init_or_bind(project_id, remote_url=clone_url, branch="main")
        # Export existing comments into .hachimitex/comments.json if any exist
        if store.list_comments(project_id, sync_from_disk=False):
            store.export_comments_json(project_id)
        store.git_commit_and_push(project_id, message=f"Initial shared paper: {proj['name']}")
        created_new = True

    # Invite any requested initial collaborators
    invite_results: List[Dict[str, object]] = []
    for raw_u in (invite_usernames or []):
        uname = str(raw_u or "").strip().lstrip("@")
        if not uname:
            continue
        try:
            ires = client.invite_collaborator(target_owner, target_repo, uname, permission=permission)
            invite_results.append(ires)
        except Exception as exc:
            invite_results.append({"ok": False, "username": uname, "error": str(exc)})

    full_name = f"{target_owner}/{target_repo}"
    msg = (
        f"已为本篇论文创建专属私有协作库 {full_name}（个人空间 hachimitex-workspace 保持完全隔离）"
        if created_new
        else f"当前论文已处于共享协作库 {full_name}"
    )
    return {
        "ok": True,
        "created_new": created_new,
        "repo": repo_info,
        "owner": target_owner,
        "repo_name": target_repo,
        "full_name": full_name,
        "project": store.get_project(project_id),
        "status": store.git_status(project_id),
        "invites": invite_results,
        "message": msg,
    }


def check_remote_updates(
    store: WorkspaceStore,
    project_id: str,
    do_fetch: bool = True,
) -> Dict[str, object]:
    """Lightweight read-only remote update check via `git fetch` (never mutates working tree or commits)."""
    proj = store.get_project(project_id)
    if not proj:
        raise ValueError("项目不存在")
    st = store.git_status(project_id)
    if not st.get("git_available") or not st.get("is_repo"):
        return {
            "ok": True,
            "has_remote": False,
            "is_collab": False,
            "ahead": 0,
            "behind": 0,
            "remote_commits": [],
            "changed_files": [],
            "latest_author": "",
            "has_conflicts": False,
            "conflict_files": [],
        }

    remote_url = str(st.get("remote_url") or "")
    branch = str(st.get("branch") or "main")
    proj_dir = Path(str(proj["path"]))
    ws_folder = store._workspace_folder_of(proj_dir)
    git_cwd = store.workspace_repo_dir if ws_folder else proj_dir

    if not remote_url:
        return {
            "ok": True,
            "has_remote": False,
            "is_collab": False,
            "branch": branch,
            "ahead": 0,
            "behind": 0,
            "remote_commits": [],
            "changed_files": [],
            "latest_author": "",
            "has_conflicts": bool(st.get("has_conflicts")),
            "conflict_files": st.get("conflict_files") or [],
        }

    fetch_error = ""
    if do_fetch:
        fp = store._run_git(
            git_cwd,
            ["fetch", "origin", branch],
            timeout=25,
            remote_url=remote_url,
            use_github_auth=True,
        )
        if fp.returncode != 0:
            fetch_error = (fp.stderr or fp.stdout).strip()[:220]

    # Determine remote tracking ref
    remote_ref = f"origin/{branch}"
    probe_ref = store._run_git(git_cwd, ["rev-parse", "--verify", remote_ref])
    if probe_ref.returncode != 0:
        remote_ref = "FETCH_HEAD"
        if store._run_git(git_cwd, ["rev-parse", "--verify", remote_ref]).returncode != 0:
            return {
                "ok": True,
                "has_remote": True,
                "is_collab": bool(st.get("is_collab")),
                "branch": branch,
                "ahead": 0,
                "behind": 0,
                "remote_commits": [],
                "changed_files": [],
                "latest_author": "",
                "fetch_error": fetch_error,
                "has_conflicts": bool(st.get("has_conflicts")),
                "conflict_files": st.get("conflict_files") or [],
            }

    ahead = 0
    behind = 0
    cnt_p = store._run_git(git_cwd, ["rev-list", "--left-right", "--count", f"HEAD...{remote_ref}"])
    if cnt_p.returncode == 0 and cnt_p.stdout.strip():
        parts = cnt_p.stdout.strip().split()
        if len(parts) == 2:
            try:
                ahead = int(parts[0])
                behind = int(parts[1])
            except ValueError:
                pass

    remote_commits: List[Dict[str, object]] = []
    changed_files: List[str] = []
    if behind > 0:
        log_args = ["log", f"HEAD..{remote_ref}", "--format=%H\x1f%h\x1f%an\x1f%ae\x1f%s\x1f%cr", "--name-only"]
        if ws_folder:
            log_args.extend(["--", ws_folder])
        lp = store._run_git(git_cwd, log_args)
        if lp.returncode == 0:
            cur: Optional[Dict[str, object]] = None
            seen_files: set[str] = set()
            for ln in (lp.stdout or "").splitlines():
                if "\x1f" in ln:
                    p = ln.split("\x1f", 5)
                    if len(p) == 6:
                        cur = {
                            "sha": p[0],
                            "short": p[1],
                            "hash": p[1],
                            "author": p[2],
                            "email": p[3],
                            "message": p[4],
                            "ago": p[5],
                            "files": [],
                        }
                        remote_commits.append(cur)
                elif cur is not None and ln.strip():
                    fname = ln.strip()
                    if ws_folder and fname.startswith(ws_folder + "/"):
                        fname = fname[len(ws_folder) + 1 :]
                    flist = cur["files"]
                    if isinstance(flist, list) and fname not in flist:
                        flist.append(fname)
                    if fname not in seen_files and fname != COMMENTS_REL_PATH:
                        seen_files.add(fname)
                        changed_files.append(fname)

    # For workspace repos, only count commits touching THIS paper folder as behind
    effective_behind = len(remote_commits) if ws_folder else behind
    latest_author = str(remote_commits[0]["author"]) if remote_commits else ""
    unmerged = _get_unmerged_files(store, git_cwd)

    return {
        "ok": True,
        "has_remote": True,
        "is_collab": bool(st.get("is_collab")),
        "is_workspace": bool(st.get("is_workspace")),
        "branch": branch,
        "owner": st.get("github_owner") or "",
        "repo": st.get("github_repo") or "",
        "remote_html_url": st.get("remote_html_url") or "",
        "ahead": ahead,
        "behind": effective_behind,
        "remote_commits": remote_commits[:15],
        "changed_files": changed_files[:20],
        "latest_author": latest_author,
        "fetch_error": fetch_error,
        "has_conflicts": bool(unmerged),
        "conflict_files": unmerged[:20],
    }


def get_merge_conflicts(store: WorkspaceStore, project_id: str) -> Dict[str, object]:
    """Return structured conflict hunks for all currently unmerged files in the project."""
    proj = store.get_project(project_id)
    if not proj:
        raise ValueError("项目不存在")
    proj_dir = Path(str(proj["path"]))
    ws_folder = store._workspace_folder_of(proj_dir)
    git_cwd = store.workspace_repo_dir if ws_folder else proj_dir

    unmerged = _get_unmerged_files(store, git_cwd)
    files_out: List[Dict[str, object]] = []
    for rel in unmerged:
        fp = git_cwd / rel
        if not fp.is_file():
            continue
        raw_bytes = fp.read_bytes()
        is_binary = b"\x00" in raw_bytes[:4096]
        if is_binary:
            files_out.append(
                {
                    "path": rel,
                    "is_binary": True,
                    "conflict_count": 1,
                    "segments": [],
                    "conflicts": [],
                }
            )
            continue
        text = raw_bytes.decode("utf-8", errors="replace")
        parsed = parse_conflict_hunks(text)
        files_out.append(
            {
                "path": rel,
                "is_binary": False,
                "raw_text": text,
                **parsed,
            }
        )

    return {
        "ok": True,
        "has_conflicts": len(files_out) > 0,
        "file_count": len(files_out),
        "files": files_out,
    }


def collab_pull_smart(store: WorkspaceStore, project_id: str) -> Dict[str, object]:
    """Smart collaborative pull with zero-conflict auto-merge, automatic comments JSON merge,
    and structured visual conflict hunks when the exact same lines were modified concurrently.
    """
    proj = store.get_project(project_id)
    if not proj:
        raise ValueError("项目不存在")
    st = store.git_status(project_id)
    if not st.get("is_repo"):
        raise ValueError("当前项目尚未初始化 Git 仓库")
    remote_url = str(st.get("remote_url") or "")
    if not remote_url:
        raise ValueError("当前项目尚未绑定远程仓库")

    proj_dir = Path(str(proj["path"]))
    ws_folder = store._workspace_folder_of(proj_dir)
    git_cwd = store.workspace_repo_dir if ws_folder else proj_dir
    branch = str(st.get("branch") or "main")

    # If already paused in a conflict state, return current conflict hunks immediately
    existing_unmerged = _get_unmerged_files(store, git_cwd)
    if existing_unmerged:
        return {
            "ok": True,
            "status": "conflicts",
            "conflicts": get_merge_conflicts(store, project_id),
            "message": f"有 {len(existing_unmerged)} 个文件存在待解决的合并冲突",
        }

    store.create_snapshot(project_id, "协同拉取前自动备份")
    # Export local comments so they participate cleanly in merge
    if store.list_comments(project_id, sync_from_disk=False) or (proj_dir / COMMENTS_REL_PATH).is_file():
        store.export_comments_json(project_id)

    rem_info = check_remote_updates(store, project_id, do_fetch=True)
    if rem_info.get("fetch_error"):
        raise ValueError(f"拉取远端更新失败：{rem_info['fetch_error']}")

    behind = int(rem_info.get("behind") or 0)
    remote_commits = rem_info.get("remote_commits") or []
    remote_changed = list(rem_info.get("changed_files") or [])

    if behind == 0:
        cmt_sync = store.sync_comments_from_disk(project_id)
        return {
            "ok": True,
            "status": "up_to_date",
            "behind": 0,
            "changed_files": [],
            "incoming_commits": [],
            "comments_sync": cmt_sync,
            "status_info": store.git_status(project_id),
            "message": "当前已是最新版本，无合作者新改动",
        }

    _ensure_git_identity(store, git_cwd)

    # Inspect dirty working tree files
    st_proc = store._run_git(git_cwd, ["status", "--porcelain"])
    dirty_paths: List[str] = []
    for ln in (st_proc.stdout or "").splitlines():
        if len(ln) >= 4:
            p = ln[3:].strip()
            if " -> " in p:
                p = p.split(" -> ", 1)[1].strip()
            dirty_paths.append(p)

    # Determine whether local dirty files overlap with remote changed files
    remote_changed_full = set()
    for cf in remote_changed:
        remote_changed_full.add(f"{ws_folder}/{cf}" if ws_folder else cf)
    remote_changed_full.add(f"{ws_folder}/{COMMENTS_REL_PATH}" if ws_folder else COMMENTS_REL_PATH)

    used_stash = False
    has_overlap = any(dp in remote_changed_full for dp in dirty_paths)
    if dirty_paths:
        if has_overlap:
            # Auto-commit local work so Git performs an exact 3-way merge without losing edits
            store._run_git(git_cwd, ["add", "-A"])
            if store._run_git(git_cwd, ["diff", "--cached", "--quiet"]).returncode != 0:
                cm = store._run_git(git_cwd, ["commit", "-m", "本地修改（合并合作者改动前自动保存）"])
                if cm.returncode != 0:
                    raise ValueError(f"合并前保存本地修改失败：{(cm.stderr or cm.stdout).strip()[:240]}")
        else:
            sp = store._run_git(git_cwd, ["stash", "push", "-u", "-m", "hachimitex-collab-pull"])
            if sp.returncode == 0 and "No local changes" not in (sp.stdout or ""):
                used_stash = True

    remote_ref = f"origin/{branch}"
    if store._run_git(git_cwd, ["rev-parse", "--verify", remote_ref]).returncode != 0:
        remote_ref = "FETCH_HEAD"

    merge_p = store._run_git(git_cwd, ["merge", "--no-edit", remote_ref], timeout=45)

    if merge_p.returncode != 0:
        # First auto-resolve `.hachimitex/comments.json` so users NEVER see JSON conflicts!
        _auto_resolve_comments_conflict(store, git_cwd)
        remaining = _get_unmerged_files(store, git_cwd)
        if not remaining:
            # All conflicts were comments.json and are now auto-merged!
            fin = store._run_git(git_cwd, ["commit", "--no-edit"])
            if fin.returncode != 0:
                fin2 = store._run_git(git_cwd, ["commit", "-m", "合并合作者修改与批注"])
                if fin2.returncode != 0:
                    raise ValueError(f"完成批注自动合并失败：{(fin2.stderr or fin2.stdout).strip()[:240]}")
        else:
            conflicts_payload = get_merge_conflicts(store, project_id)
            return {
                "ok": True,
                "status": "conflicts",
                "behind": behind,
                "changed_files": remote_changed,
                "incoming_commits": remote_commits,
                "conflicts": conflicts_payload,
                "message": f"检测到 {len(remaining)} 个文件在同一段落有冲突，请在可视化合并面板中逐块选择",
            }

    if used_stash:
        pop_p = store._run_git(git_cwd, ["stash", "pop"])
        if pop_p.returncode != 0:
            # Rare fallback: stash pop produced conflict -> surface in same visual conflict UI!
            _auto_resolve_comments_conflict(store, git_cwd)
            rem_unmerged = _get_unmerged_files(store, git_cwd)
            if rem_unmerged:
                return {
                    "ok": True,
                    "status": "conflicts",
                    "behind": behind,
                    "changed_files": remote_changed,
                    "incoming_commits": remote_commits,
                    "conflicts": get_merge_conflicts(store, project_id),
                    "message": "暂存的本地修改与远端更新存在冲突，请在可视化合并面板中解决",
                }

    cmt_sync = store.sync_comments_from_disk(project_id)
    store.touch_project(project_id)
    author_hint = f"（来自 @{rem_info['latest_author']}）" if rem_info.get("latest_author") else ""
    return {
        "ok": True,
        "status": "merged",
        "behind": behind,
        "changed_files": remote_changed,
        "incoming_commits": remote_commits,
        "comments_sync": cmt_sync,
        "status_info": store.git_status(project_id),
        "message": f"已无感合并 {behind} 条合作者更新{author_hint}",
    }


def resolve_merge_conflicts(
    store: WorkspaceStore,
    project_id: str,
    resolutions: Dict[str, str],
    binary_choices: Optional[Dict[str, str]] = None,
) -> Dict[str, object]:
    """Apply visually resolved file contents, finish the merge commit, and sync comments."""
    proj = store.get_project(project_id)
    if not proj:
        raise ValueError("项目不存在")
    proj_dir = Path(str(proj["path"]))
    ws_folder = store._workspace_folder_of(proj_dir)
    git_cwd = store.workspace_repo_dir if ws_folder else proj_dir

    unmerged = _get_unmerged_files(store, git_cwd)
    if not unmerged:
        return {"ok": True, "resolved_files": [], "message": "当前没有待解决的冲突", "status": store.git_status(project_id)}

    _auto_resolve_comments_conflict(store, git_cwd)
    unmerged = _get_unmerged_files(store, git_cwd)

    git_root = git_cwd.resolve()
    resolved_files: List[str] = []
    b_choices = binary_choices or {}

    for rel in unmerged:
        target = (git_cwd / rel).resolve()
        if git_root not in target.parents and target != git_root:
            raise ValueError(f"非法文件路径：{rel}")

        if rel in b_choices:
            side = "--theirs" if str(b_choices[rel]).lower() == "theirs" else "--ours"
            co = store._run_git(git_cwd, ["checkout", side, "--", rel])
            if co.returncode != 0:
                raise ValueError(f"选择二进制文件版本失败：{rel}")
            store._run_git(git_cwd, ["add", "--", rel])
            resolved_files.append(rel)
            continue

        if rel not in resolutions:
            raise ValueError(f"文件 {rel} 尚未提供合并结果")

        new_content = str(resolutions[rel])
        for ln in new_content.splitlines():
            if CONFLICT_START_RE.match(ln) or CONFLICT_END_RE.match(ln):
                raise ValueError(f"文件 {rel} 中仍残留冲突标记，请完成全部冲突块选择")

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(new_content, encoding="utf-8")
        add_p = store._run_git(git_cwd, ["add", "--", rel])
        if add_p.returncode != 0:
            raise ValueError(f"暂存已解决文件失败（{rel}）：{add_p.stderr.strip()}")
        resolved_files.append(rel)

    still_unmerged = _get_unmerged_files(store, git_cwd)
    if still_unmerged:
        raise ValueError(f"仍有未解决冲突的文件：{', '.join(still_unmerged)}")

    _ensure_git_identity(store, git_cwd)
    # Only commit if MERGE_HEAD exists (merge in progress) or staged changes exist
    merge_head = (git_cwd / ".git" / "MERGE_HEAD").exists()
    if merge_head or store._run_git(git_cwd, ["diff", "--cached", "--quiet"]).returncode != 0:
        cm = store._run_git(git_cwd, ["commit", "-m", "合并合作者修改（Hachimitex 可视化合并）"])
        if cm.returncode != 0:
            raise ValueError(f"提交合并结果失败：{(cm.stderr or cm.stdout).strip()[:260]}")

    cmt_sync = store.sync_comments_from_disk(project_id)
    store.create_snapshot(project_id, "可视化冲突合并完成")
    store.touch_project(project_id)
    return {
        "ok": True,
        "resolved_files": resolved_files,
        "comments_sync": cmt_sync,
        "status": store.git_status(project_id),
        "message": f"已成功合并 {len(resolved_files)} 个冲突文件",
    }


def abort_merge(store: WorkspaceStore, project_id: str) -> Dict[str, object]:
    """Safely abort an in-progress merge so the working tree returns to pre-merge clean state."""
    proj = store.get_project(project_id)
    if not proj:
        raise ValueError("项目不存在")
    proj_dir = Path(str(proj["path"]))
    ws_folder = store._workspace_folder_of(proj_dir)
    git_cwd = store.workspace_repo_dir if ws_folder else proj_dir

    if (git_cwd / ".git" / "MERGE_HEAD").exists():
        ab = store._run_git(git_cwd, ["merge", "--abort"])
        if ab.returncode != 0:
            raise ValueError(f"取消合并失败：{(ab.stderr or ab.stdout).strip()[:240]}")
    else:
        # If conflict came from stash pop, reset unmerged index safely
        store._run_git(git_cwd, ["reset", "--merge"])
    store.sync_comments_from_disk(project_id)
    return {"ok": True, "status": store.git_status(project_id), "message": "已取消本次合并，恢复合并前状态"}


def get_project_collab_info(
    store: WorkspaceStore,
    project_id: str,
    fetch_remote: bool = False,
    api_base: str = GITHUB_API_BASE,
) -> Dict[str, object]:
    """Aggregate collaboration status, collaborators, outgoing invitations, and recent commits for a project."""
    proj = store.get_project(project_id)
    if not proj:
        raise ValueError("项目不存在")
    st = store.git_status(project_id)
    gh_st = store.get_github_status(include_gh_cli=False)
    token, _ = store.resolve_github_token()

    slug = sanitize_repo_name(str(proj.get("name") or ""), str(proj.get("id") or ""), prefix="")
    suggested_collab_repo = f"hachimitex-collab-{slug}"
    owner = str(st.get("github_owner") or "")
    repo = str(st.get("github_repo") or "")
    is_collab = bool(st.get("is_collab"))
    is_workspace = bool(st.get("is_workspace"))

    collaborators: List[Dict[str, object]] = []
    sent_invitations: List[Dict[str, object]] = []
    collab_api_note = ""
    if is_collab and owner and repo and token and gh_st.get("logged_in"):
        client = GitHubClient(token, api_base=api_base)
        try:
            collaborators = client.list_collaborators(owner, repo)
        except Exception as exc:
            collab_api_note = str(exc)
        try:
            sent_invitations = client.list_repo_invitations(owner, repo)
        except Exception:
            pass

    recent_commits = store.git_list_commits(project_id, limit=12, include_files=True) if st.get("is_repo") else []
    remote_updates = check_remote_updates(store, project_id, do_fetch=fetch_remote) if st.get("is_repo") else {
        "ok": True,
        "has_remote": False,
        "ahead": 0,
        "behind": 0,
        "remote_commits": [],
        "changed_files": [],
        "latest_author": "",
        "has_conflicts": False,
        "conflict_files": [],
    }

    return {
        "ok": True,
        "project_id": project_id,
        "project_name": proj["name"],
        "git_available": bool(st.get("git_available")),
        "github_logged_in": bool(gh_st.get("logged_in")),
        "github_login": str(gh_st.get("login") or ""),
        "is_collab": is_collab,
        "is_workspace": is_workspace,
        "is_github_remote": bool(st.get("is_github_remote")),
        "owner": owner,
        "repo": repo,
        "full_name": f"{owner}/{repo}" if owner and repo else "",
        "remote_url": str(st.get("remote_url") or ""),
        "remote_html_url": str(st.get("remote_html_url") or ""),
        "branch": str(st.get("branch") or "main"),
        "dirty_count": int(st.get("dirty_count") or 0),
        "suggested_collab_repo": suggested_collab_repo,
        "collaborators": collaborators,
        "sent_invitations": sent_invitations,
        "collab_api_note": collab_api_note,
        "recent_commits": recent_commits,
        "remote_updates": remote_updates,
        "has_conflicts": bool(st.get("has_conflicts") or remote_updates.get("has_conflicts")),
        "conflict_files": list(st.get("conflict_files") or remote_updates.get("conflict_files") or []),
    }


def accept_invitation_and_open(
    store: WorkspaceStore,
    invitation_id: int,
    clone_url: str,
    repo_name: str,
    display_name: str = "",
    owner: str = "",
    default_branch: str = "",
    api_base: str = GITHUB_API_BASE,
) -> Dict[str, object]:
    """Accept a GitHub collaboration invitation, clone the paper locally, and import synced comments."""
    token, _ = store.resolve_github_token()
    if not token:
        raise ValueError("请先登录 GitHub 账号")
    client = GitHubClient(token, api_base=api_base)
    client.accept_invitation(int(invitation_id))

    clone_res = store.github_clone_repo(
        clone_url=clone_url,
        repo_name=repo_name,
        display_name=display_name or repo_name,
        owner=owner,
        default_branch=default_branch,
        api_base=api_base,
    )
    proj = clone_res.get("project")
    cmt_sync = {"imported": 0, "updated": 0, "deleted": 0}
    if isinstance(proj, dict) and proj.get("id"):
        cmt_sync = store.sync_comments_from_disk(str(proj["id"]))
    clone_res["comments_sync"] = cmt_sync
    clone_res["message"] = f"已接受协作邀请并打开论文「{display_name or repo_name}」"
    return clone_res
