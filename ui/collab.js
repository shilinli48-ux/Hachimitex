/* Hachimitex GitHub Collaboration & Visual Conflict Merge Controller (v0.6.0)
 * - Single-paper isolated private collaboration repo (never exposes personal hachimitex-workspace)
 * - Invite / manage co-authors & accept incoming GitHub invitations (zero /user/repos scan)
 * - Low-frequency background remote update detection + 1-click Smart Pull & Recompile
 * - Visual chunk-by-chunk conflict merger (never dumps raw <<<<<<< HEAD into the editor)
 * - Collaborator commit timeline with 1-click latexdiff PDF comparison
 */

(function () {
  const App = window.HachimitexApp;
  if (!App) return;

  const {
    state,
    $,
    api,
    showToast,
    escapeHtml,
    openModal,
    closeModal,
    selectProject,
    loadFile,
    saveCurrentFile,
    runCompile,
    refreshProjects,
    renderFileList,
    renderPdfPane,
    refreshGitStatus,
    refreshSnapshots,
  } = App;

  const colState = {
    activeTab: "project", // "project" | "invites"
    info: null,
    invitations: [],
    remoteStatus: null,
    pollingTimer: null,
    checkingRemote: false,
    pulling: false,
    // Conflict resolver state
    conflictData: null, // { files: [...] }
    activeConflictFileIdx: 0,
    // fileRel -> Map(hunkId -> "ours" | "theirs" | "both_ours" | "both_theirs")
    hunkChoices: new Map(),
    // fileRel -> "ours" | "theirs" (for binary files)
    binaryChoices: new Map(),
  };

  /* ---------- Topbar Indicator & Update Pill ---------- */
  function updateCollabTopbarUI() {
    const dot = $("collabDot");
    const btn = $("btnCollab");
    const pill = $("btnCollabUpdatePill");
    const pillLbl = $("collabUpdatePillLabel");
    const invBadge = $("collabInviteCount");

    const invCount = (colState.invitations || []).length;
    if (invBadge) {
      invBadge.textContent = String(invCount);
      invBadge.classList.toggle("hidden", invCount === 0);
    }

    const rem = colState.remoteStatus;
    const behind = rem ? Number(rem.behind || 0) : 0;
    const hasConflicts = Boolean(
      (rem && rem.has_conflicts) ||
      (state.currentGitStatus && state.currentGitStatus.has_conflicts)
    );
    const isCollab = Boolean(state.currentGitStatus && state.currentGitStatus.is_collab);

    if (dot) {
      if (hasConflicts) {
        dot.className = "status-dot dot-badge dot-err";
      } else if (behind > 0 || invCount > 0) {
        dot.className = "status-dot dot-badge dot-amber";
      } else if (isCollab) {
        dot.className = "status-dot dot-badge dot-ok";
      } else {
        dot.className = "status-dot dot-badge dot-muted";
      }
    }

    if (btn) {
      if (hasConflicts) {
        btn.dataset.tip = "合并冲突待处理";
      } else if (behind > 0) {
        const who = rem && rem.latest_author ? `@${rem.latest_author}` : "合作者";
        btn.dataset.tip = `${who} 有 ${behind} 条更新`;
      } else if (invCount > 0) {
        btn.dataset.tip = `收到 ${invCount} 条协作邀请`;
      } else if (isCollab) {
        btn.dataset.tip = "共享协作中";
      } else {
        btn.dataset.tip = "共享与协同";
      }
    }

    if (pill && pillLbl) {
      if (hasConflicts) {
        pill.classList.remove("hidden");
        pill.classList.add("is-conflict");
        pillLbl.textContent = "解决合并冲突";
        pill.dataset.tip = "打开可视化冲突合并面板";
      } else if (behind > 0) {
        pill.classList.remove("hidden");
        pill.classList.remove("is-conflict");
        const who = rem && rem.latest_author ? rem.latest_author : "合作者";
        pillLbl.textContent = `↓ ${who} (${behind})`;
        const filesHint = (rem.changed_files || []).slice(0, 3).join("、");
        pill.dataset.tip = filesHint
          ? `合作者更新了 ${filesHint}，点击合并并重编`
          : "合作者推送了新改动，点击合并并重编";
      } else {
        pill.classList.add("hidden");
        pill.classList.remove("is-conflict");
      }
    }
  }

  /* ---------- Background Lightweight Checks ---------- */
  async function refreshIncomingInvitations({ silent = true } = {}) {
    if (!state.github || !state.github.logged_in) {
      colState.invitations = [];
      updateCollabTopbarUI();
      renderInvitesTab();
      return;
    }
    try {
      const res = await api("GET", "/api/collab/invitations");
      colState.invitations = res.invitations || [];
      updateCollabTopbarUI();
      renderInvitesTab();
    } catch (err) {
      if (!silent) showToast(`刷新协作邀请失败：${err.message}`, 3600);
    }
  }

  async function checkRemoteUpdates({ silent = true } = {}) {
    if (!state.currentProject || colState.checkingRemote || colState.pulling) return null;
    const st = state.currentGitStatus;
    if (!st || !st.is_repo || !st.remote_url) {
      colState.remoteStatus = null;
      updateCollabTopbarUI();
      return null;
    }
    colState.checkingRemote = true;
    try {
      const prevBehind = colState.remoteStatus ? Number(colState.remoteStatus.behind || 0) : 0;
      const res = await api(
        "GET",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/collab/check-updates?fetch=1`
      );
      if (!state.currentProject) return null;
      colState.remoteStatus = res;
      updateCollabTopbarUI();
      if (!silent && res.behind > 0) {
        const who = res.latest_author ? `@${res.latest_author}` : "合作者";
        showToast(`发现 ${res.behind} 条来自 ${who} 的更新`, 3200);
      } else if (silent && res.behind > prevBehind && res.behind > 0) {
        const who = res.latest_author ? `@${res.latest_author}` : "合作者";
        const fHint = (res.changed_files || []).slice(0, 2).join("、");
        showToast(`↓ ${who} 更新了 ${fHint || "论文"}，点击顶栏即可合并重编`, 3800);
      }
      return res;
    } catch {
      return null;
    } finally {
      colState.checkingRemote = false;
    }
  }

  function startBackgroundPolling() {
    if (colState.pollingTimer) clearInterval(colState.pollingTimer);
    colState.pollingTimer = setInterval(() => {
      if (document.hidden) return;
      if (state.currentProject && state.currentGitStatus && state.currentGitStatus.is_repo && state.currentGitStatus.remote_url) {
        checkRemoteUpdates({ silent: true });
      }
      if (state.github && state.github.logged_in) {
        refreshIncomingInvitations({ silent: true });
      }
    }, 45000);
  }

  /* ---------- Modal Navigation ---------- */
  function switchCollabTab(tabName) {
    colState.activeTab = tabName === "invites" ? "invites" : "project";
    document.querySelectorAll("#collabModalTabs .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.coltab === colState.activeTab);
    });
    if ($("collabTab-project")) $("collabTab-project").classList.toggle("hidden", colState.activeTab !== "project");
    if ($("collabTab-invites")) $("collabTab-invites").classList.toggle("hidden", colState.activeTab !== "invites");
    if (colState.activeTab === "invites") {
      refreshIncomingInvitations({ silent: false });
    }
  }

  async function openCollabModal(defaultTab = "") {
    const targetTab = defaultTab || (colState.invitations.length > 0 && !state.currentProject ? "invites" : "project");
    switchCollabTab(targetTab);
    openModal("modalCollab");
    await Promise.all([
      refreshProjectCollabInfo({ fetchRemote: true }),
      refreshIncomingInvitations({ silent: true }),
    ]);
  }

  async function refreshProjectCollabInfo({ fetchRemote = false } = {}) {
    const loginGuard = $("collabLoginGuard");
    const noProjGuard = $("collabNoProjGuard");
    const setupBox = $("collabSetupBox");
    const activeBox = $("collabActiveBox");

    if (!state.github || !state.github.logged_in) {
      if (loginGuard) loginGuard.classList.remove("hidden");
      if (noProjGuard) noProjGuard.classList.add("hidden");
      if (setupBox) setupBox.classList.add("hidden");
      if (activeBox) activeBox.classList.add("hidden");
      return;
    }
    if (loginGuard) loginGuard.classList.add("hidden");

    if (!state.currentProject) {
      if (noProjGuard) noProjGuard.classList.remove("hidden");
      if (setupBox) setupBox.classList.add("hidden");
      if (activeBox) activeBox.classList.add("hidden");
      return;
    }
    if (noProjGuard) noProjGuard.classList.add("hidden");

    try {
      const info = await api(
        "GET",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/collab/info?fetch=${fetchRemote ? "1" : "0"}`
      );
      colState.info = info;
      if (info.remote_updates) {
        colState.remoteStatus = info.remote_updates;
      }
      updateCollabTopbarUI();
      renderProjectCollabTab(info);
    } catch (err) {
      showToast(`加载协作状态失败：${err.message}`, 3600);
    }
  }

  function renderProjectCollabTab(info) {
    const setupBox = $("collabSetupBox");
    const activeBox = $("collabActiveBox");
    if (!info) return;

    if (!info.is_collab) {
      if (setupBox) setupBox.classList.remove("hidden");
      if (activeBox) activeBox.classList.add("hidden");
      const nameInp = $("collabRepoNameInput");
      if (nameInp && !nameInp.value.trim()) {
        nameInp.value = info.suggested_collab_repo || "";
      }
      const noteEl = $("collabSetupPrivacyNote");
      if (noteEl) {
        noteEl.textContent = info.is_workspace
          ? "当前论文位于个人空间 hachimitex-workspace。开启共享会为本篇论文单独创建私有协作库，个人空间内的其他论文绝不对外暴露。"
          : "开启共享会为本篇论文单独创建私有 GitHub 协作库，仅受邀合作者可见；批注通过 .hachimitex/comments.json 同步，不污染 .tex 源码。";
      }
      return;
    }

    if (setupBox) setupBox.classList.add("hidden");
    if (activeBox) activeBox.classList.remove("hidden");

    // Repo summary bar
    const slugEl = $("collabRepoSlug");
    if (slugEl) {
      const label = info.full_name || info.remote_url || "协作仓库";
      slugEl.innerHTML = info.remote_html_url
        ? `<a class="gh-repo-link" href="${escapeHtml(info.remote_html_url)}" target="_blank" rel="noopener">${escapeHtml(label)}</a>`
        : escapeHtml(label);
    }
    const dirtyBadge = $("collabDirtyBadge");
    if (dirtyBadge) {
      const d = Number(info.dirty_count || 0);
      dirtyBadge.className = `badge ${d > 0 ? "badge-warn" : "badge-ok"}`;
      dirtyBadge.textContent = d > 0 ? `本地 ${d} 处未推` : "已同步";
    }

    // Incoming updates / conflicts banner
    const banner = $("collabIncomingBanner");
    const rem = info.remote_updates || {};
    const behind = Number(rem.behind || 0);
    if (banner) {
      if (info.has_conflicts) {
        banner.className = "collab-banner collab-banner-err";
        banner.innerHTML = `
          <div>
            <strong>检测到 ${(info.conflict_files || []).length} 个文件存在合并冲突</strong>
            <div class="collab-banner-sub">${escapeHtml((info.conflict_files || []).join("、"))}</div>
          </div>
          <button id="btnBannerOpenConflicts" type="button" class="btn btn-xs btn-primary">可视化合并</button>
        `;
        banner.classList.remove("hidden");
        const bBtn = $("btnBannerOpenConflicts");
        if (bBtn) bBtn.addEventListener("click", () => openConflictMergeModal());
      } else if (behind > 0) {
        const who = rem.latest_author ? `@${rem.latest_author}` : "合作者";
        const filesTxt = (rem.changed_files || []).slice(0, 4).join("、");
        banner.className = "collab-banner collab-banner-info";
        banner.innerHTML = `
          <div>
            <strong>发现 ${behind} 条合作者新改动（${escapeHtml(who)}）</strong>
            <div class="collab-banner-sub">${filesTxt ? `涉及文件：${escapeHtml(filesTxt)}` : "点击右侧一键合并并重新编译 PDF"}</div>
          </div>
          <button id="btnBannerSmartPull" type="button" class="btn btn-xs btn-primary">合并并重编</button>
        `;
        banner.classList.remove("hidden");
        const pBtn = $("btnBannerSmartPull");
        if (pBtn) pBtn.addEventListener("click", () => runCollabSmartPull({ recompile: true }));
      } else {
        banner.classList.add("hidden");
      }
    }

    // Collaborators list
    const memBox = $("collabMembersList");
    if (memBox) {
      const members = info.collaborators || [];
      const me = (info.github_login || "").toLowerCase();
      if (members.length === 0) {
        memBox.innerHTML = `<div class="muted-hint">${
          info.collab_api_note ? escapeHtml(info.collab_api_note) : "暂无其他协作者，输入对方 GitHub 用户名即可发出邀请。"
        }</div>`;
      } else {
        memBox.innerHTML = members
          .map((m) => {
            const isSelf = (m.login || "").toLowerCase() === me;
            const initial = (m.login || "?").slice(0, 1).toUpperCase();
            return `<div class="collab-member-row">
              <div class="collab-member-left">
                ${
                  m.avatar_url
                    ? `<img class="collab-avatar" src="${escapeHtml(m.avatar_url)}" alt="" />`
                    : `<span class="collab-avatar collab-avatar-fallback">${escapeHtml(initial)}</span>`
                }
                <span class="collab-member-login">@${escapeHtml(m.login)}</span>
                <span class="badge ${m.permission === "admin" ? "badge-ok" : "badge-muted"}">${escapeHtml(m.permission_zh || m.permission)}</span>
                ${isSelf ? `<span class="badge badge-muted">我</span>` : ""}
              </div>
              ${
                !isSelf && m.permission !== "admin"
                  ? `<button type="button" class="btn btn-xs btn-subtle btn-rm-collab" data-user="${escapeHtml(m.login)}">移除</button>`
                  : ""
              }
            </div>`;
          })
          .join("");
        memBox.querySelectorAll(".btn-rm-collab").forEach((b) => {
          b.addEventListener("click", () => removeCollaborator(b.dataset.user));
        });
      }
    }

    // Outgoing pending invitations
    const sentBox = $("collabSentInvitesList");
    if (sentBox) {
      const sent = info.sent_invitations || [];
      if (sent.length === 0) {
        sentBox.classList.add("hidden");
        sentBox.innerHTML = "";
      } else {
        sentBox.classList.remove("hidden");
        sentBox.innerHTML =
          `<div class="collab-sub-label">待对方接受的邀请 (${sent.length})</div>` +
          sent
            .map(
              (inv) => `<div class="collab-member-row">
                <div class="collab-member-left">
                  <span class="collab-member-login">@${escapeHtml(inv.login)}</span>
                  <span class="badge badge-warn">待接受 · ${escapeHtml(inv.permission_zh || "")}</span>
                </div>
                <button type="button" class="btn btn-xs btn-subtle btn-cancel-inv" data-id="${escapeHtml(String(inv.id))}">撤回</button>
              </div>`
            )
            .join("");
        sentBox.querySelectorAll(".btn-cancel-inv").forEach((b) => {
          b.addEventListener("click", () => cancelSentInvitation(Number(b.dataset.id)));
        });
      }
    }

    // Recent commits timeline with 1-click latexdiff PDF
    const cmtBox = $("collabCommitsList");
    if (cmtBox) {
      const commits = info.recent_commits || [];
      if (commits.length === 0) {
        cmtBox.innerHTML = `<div class="muted-hint">暂无协作提交记录。</div>`;
      } else {
        cmtBox.innerHTML = commits
          .map((c) => {
            const texFiles = (c.files || []).filter((f) => f.endsWith(".tex"));
            const targetTex = texFiles[0] || (state.currentProject && state.currentProject.main_file) || "main.tex";
            const filePills = (c.files || [])
              .filter((f) => !f.startsWith(".hachimitex/"))
              .slice(0, 3)
              .map((f) => `<code>${escapeHtml(f)}</code>`)
              .join(" ");
            return `<div class="collab-commit-row">
              <div class="collab-commit-main">
                <div class="collab-commit-title">${escapeHtml(c.message || "")}</div>
                <div class="collab-commit-meta">
                  <strong>${escapeHtml(c.author || "Author")}</strong> · <code>${escapeHtml(c.short || c.hash || "")}</code> · ${escapeHtml(c.ago || "")}
                  ${filePills ? ` · ${filePills}` : ""}
                </div>
              </div>
              <button type="button" class="btn btn-xs btn-tinted btn-commit-ldiff" data-sha="${escapeHtml(c.sha || c.short || "")}" data-file="${escapeHtml(targetTex)}" data-author="${escapeHtml(c.author || "")}">对比 PDF</button>
            </div>`;
          })
          .join("");
        cmtBox.querySelectorAll(".btn-commit-ldiff").forEach((b) => {
          b.addEventListener("click", () => generateCommitLatexdiffPdf(b.dataset.sha, b.dataset.file, b.dataset.author, b));
        });
      }
    }
  }

  function renderInvitesTab() {
    const box = $("collabMyInvitesList");
    if (!box) return;
    if (!state.github || !state.github.logged_in) {
      box.innerHTML = `<div class="muted-hint">请先登录 GitHub 账号以查看合作者发来的论文协作邀请。</div>`;
      return;
    }
    const list = colState.invitations || [];
    if (list.length === 0) {
      box.innerHTML = `<div class="muted-hint">暂无待处理的协作邀请。你也可以在下方直接输入合作者的仓库名（如 <code>alice/hachimitex-collab-paper</code>）加入已有协作论文。</div>`;
      return;
    }
    box.innerHTML = list
      .map(
        (inv) => `<div class="collab-invite-card">
          <div class="collab-invite-info">
            <div class="collab-invite-title">${escapeHtml(inv.repo_full_name || inv.repo_name)}</div>
            <div class="collab-invite-meta">
              来自 <strong>@${escapeHtml(inv.inviter_login || "合作者")}</strong> ·
              <span class="badge badge-ok">${escapeHtml(inv.permission_zh || "共同编辑")}</span>
              ${inv.private ? `<span class="badge badge-muted">私有库</span>` : ""}
            </div>
            ${inv.description ? `<div class="collab-invite-desc">${escapeHtml(inv.description)}</div>` : ""}
          </div>
          <div class="collab-invite-actions">
            <button type="button" class="btn btn-xs btn-primary btn-accept-inv" data-id="${escapeHtml(String(inv.id))}">接受并打开</button>
            <button type="button" class="btn btn-xs btn-subtle btn-decline-inv" data-id="${escapeHtml(String(inv.id))}">忽略</button>
          </div>
        </div>`
      )
      .join("");

    box.querySelectorAll(".btn-accept-inv").forEach((b) => {
      b.addEventListener("click", () => {
        const inv = list.find((x) => String(x.id) === b.dataset.id);
        if (inv) acceptInvitation(inv, b);
      });
    });
    box.querySelectorAll(".btn-decline-inv").forEach((b) => {
      b.addEventListener("click", () => declineInvitation(Number(b.dataset.id)));
    });
  }

  /* ---------- Actions: Share, Invite, Remove, Accept ---------- */
  async function startShareProject() {
    if (!state.currentProject) return;
    const btn = $("btnCollabShareNow");
    const origTxt = btn ? btn.textContent : "";
    if (btn) {
      btn.disabled = true;
      btn.textContent = "正在创建私有协作库…";
    }
    try {
      if (state.dirty) await saveCurrentFile(true);
      const repoName = ($("collabRepoNameInput") && $("collabRepoNameInput").value.trim()) || "";
      const initUsers = ($("collabInitInviteInput") && $("collabInitInviteInput").value.trim()) || "";
      const perm = ($("collabInitPerm") && $("collabInitPerm").value) || "push";
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/collab/share`, {
        repo_name: repoName,
        invite_usernames: initUsers,
        permission: perm,
      });
      await refreshProjects();
      await refreshGitStatus();
      await refreshProjectCollabInfo({ fetchRemote: false });
      const invOk = (res.invites || []).filter((i) => i.ok).length;
      const invFail = (res.invites || []).filter((i) => !i.ok);
      let msg = res.message || "已开启论文共享协作";
      if (invOk > 0) msg += `，并已邀请 ${invOk} 位合作者`;
      showToast(msg, 4200);
      if (invFail.length > 0) {
        showToast(`部分邀请未成功：${invFail.map((f) => `${f.username}: ${f.error}`).join("；")}`, 4800);
      }
    } catch (err) {
      showToast(`开启协作失败：${err.message}`, 4500);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = origTxt;
      }
    }
  }

  async function sendCollaboratorInvite() {
    if (!state.currentProject) return;
    const inp = $("collabInviteUserInput");
    const username = (inp && inp.value.trim()) || "";
    if (!username) return showToast("请输入合作者的 GitHub 用户名");
    const perm = ($("collabInvitePerm") && $("collabInvitePerm").value) || "push";
    const btn = $("btnCollabSendInvite");
    if (btn) btn.disabled = true;
    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/collab/invite`, {
        username,
        permission: perm,
      });
      if (inp) inp.value = "";
      showToast(res.message || "协作邀请已发送", 3400);
      await refreshProjectCollabInfo({ fetchRemote: false });
    } catch (err) {
      showToast(err.message, 4200);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function removeCollaborator(username) {
    if (!state.currentProject || !username) return;
    if (!confirm(`确定将 @${username} 从本篇论文的协作者中移除吗？`)) return;
    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/collab/remove-collaborator`, {
        username,
      });
      showToast(res.message || `已移除 @${username}`);
      await refreshProjectCollabInfo({ fetchRemote: false });
    } catch (err) {
      showToast(err.message, 3800);
    }
  }

  async function cancelSentInvitation(invId) {
    if (!state.currentProject || !invId) return;
    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/collab/cancel-invitation`, {
        invitation_id: invId,
      });
      showToast(res.message || "已撤回邀请");
      await refreshProjectCollabInfo({ fetchRemote: false });
    } catch (err) {
      showToast(err.message, 3800);
    }
  }

  async function acceptInvitation(inv, btn) {
    if (btn) {
      btn.disabled = true;
      btn.textContent = "克隆中…";
    }
    try {
      const res = await api("POST", "/api/collab/invitations/accept", {
        invitation_id: inv.id,
        clone_url: inv.clone_url,
        repo_name: inv.repo_name,
        display_name: inv.repo_name,
        owner: inv.repo_owner,
        default_branch: inv.default_branch,
      });
      await refreshProjects();
      await refreshIncomingInvitations({ silent: true });
      closeModal("modalCollab");
      if (res.project && res.project.id) {
        await selectProject(res.project.id);
        runCompile().catch(() => {});
      }
      showToast(res.message || "已加入协作论文并开始编译", 3800);
    } catch (err) {
      showToast(`接受邀请失败：${err.message}`, 4500);
      if (btn) {
        btn.disabled = false;
        btn.textContent = "接受并打开";
      }
    }
  }

  async function declineInvitation(invId) {
    try {
      await api("POST", "/api/collab/invitations/decline", { invitation_id: invId });
      showToast("已忽略该协作邀请");
      await refreshIncomingInvitations({ silent: true });
    } catch (err) {
      showToast(err.message, 3600);
    }
  }

  async function joinCollabBySlug() {
    const inp = $("collabJoinRepoInput");
    const raw = (inp && inp.value.trim()) || "";
    if (!raw) return showToast("请输入协作仓库名（如 alice/hachimitex-collab-paper）");
    const btn = $("btnCollabJoinBySlug");
    if (btn) btn.disabled = true;
    try {
      const res = await api("POST", "/api/github/import-url", { repo_url: raw });
      if (inp) inp.value = "";
      await refreshProjects();
      closeModal("modalCollab");
      if (res.project && res.project.id) {
        await selectProject(res.project.id);
        runCompile().catch(() => {});
      }
      showToast(res.message || "已打开协作论文", 3600);
    } catch (err) {
      showToast(`打开失败：${err.message}`, 4200);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  /* ---------- Smart Pull & Auto Recompile ---------- */
  async function runCollabSmartPull({ recompile = true, closeCollab = false } = {}) {
    if (!state.currentProject || colState.pulling) return null;
    colState.pulling = true;
    const pullBtn = $("btnCollabSmartPull");
    if (pullBtn) pullBtn.disabled = true;
    try {
      if (state.dirty) await saveCurrentFile(true);
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/collab/pull`, {});
      if (res.status === "conflicts") {
        if (closeCollab) closeModal("modalCollab");
        openConflictMergeModal(res.conflicts);
        showToast(res.message || "检测到同段落冲突，请逐块选择合并", 4200);
        return res;
      }

      // Reload project files & current file & comments
      const filesData = await api("GET", `/api/projects/${encodeURIComponent(state.currentProject.id)}/files`);
      state.files = filesData.files || [];
      renderFileList();
      if (state.currentFile && state.files.some((f) => f.path === state.currentFile)) {
        await loadFile(state.currentFile);
      }
      await refreshGitStatus();
      await refreshSnapshots().catch(() => {});
      if (window.HachimitexPro && typeof window.HachimitexPro.refreshComments === "function") {
        window.HachimitexPro.refreshComments();
      }
      colState.remoteStatus = await checkRemoteUpdates({ silent: true });
      updateCollabTopbarUI();
      if ($("modalCollab") && !$("modalCollab").classList.contains("hidden")) {
        await refreshProjectCollabInfo({ fetchRemote: false });
      }
      if (closeCollab) closeModal("modalCollab");

      if (res.status === "merged") {
        showToast(res.message || "已合并合作者更新，正在自动编译 PDF…", 3600);
        if (recompile) {
          runCompile().catch(() => {});
        }
      } else {
        showToast(res.message || "当前已是最新版本");
      }
      return res;
    } catch (err) {
      showToast(`拉取合并失败：${err.message}`, 4500);
      return null;
    } finally {
      colState.pulling = false;
      if (pullBtn) pullBtn.disabled = false;
    }
  }

  async function runCollabQuickPush() {
    if (!state.currentProject) return;
    const btn = $("btnCollabQuickPush");
    if (btn) btn.disabled = true;
    try {
      if (state.dirty) await saveCurrentFile(true);
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/git/push`, {
        message: `Update ${state.currentFile || "paper"} via Hachimitex`,
      });
      await refreshGitStatus();
      await refreshProjectCollabInfo({ fetchRemote: true });
      showToast(res.message || "已推送到协作仓库", 3200);
    } catch (err) {
      showToast(err.message, 4600);
      await checkRemoteUpdates({ silent: true });
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  /* ---------- Collaborator Commit One-Click latexdiff PDF ---------- */
  async function generateCommitLatexdiffPdf(sha, relFile, author, btn) {
    if (!state.currentProject || !sha) return;
    const origTxt = btn ? btn.textContent : "";
    if (btn) {
      btn.disabled = true;
      btn.textContent = "生成中…";
    }
    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/latexdiff-pdf`, {
        source_kind: "git",
        ref_id: `${sha}~1`,
        target_ref: sha,
        file: relFile || state.currentProject.main_file,
      });
      const b = res.build;
      if (!b || !b.has_pdf) {
        showToast(`生成对比 PDF 失败：${res.error || (b && b.error) || "请查看编译日志"}`, 4500);
        return;
      }
      state.activeDiffBuild = b;
      closeModal("modalCollab");
      const label = `${author || "合作者"} · ${sha.slice(0, 7)}`;
      renderPdfPane(b, { isDiff: true, diffLabel: label, stamp: Date.now(), resetScroll: true });
      showToast(`已生成 ${label} 的红删蓝增改动对比 PDF`, 3800);
    } catch (err) {
      showToast(`生成对比 PDF 失败：${err.message}`, 4200);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = origTxt;
      }
    }
  }

  /* ---------- Visual Chunk-by-Chunk Conflict Resolver ---------- */
  async function openConflictMergeModal(preloadedConflicts = null) {
    if (!state.currentProject) return;
    try {
      const data =
        preloadedConflicts ||
        (await api("GET", `/api/projects/${encodeURIComponent(state.currentProject.id)}/collab/conflicts`));
      if (!data || !data.has_conflicts || !(data.files || []).length) {
        showToast("当前没有待解决的合并冲突");
        return;
      }
      colState.conflictData = data;
      colState.activeConflictFileIdx = 0;
      colState.hunkChoices = new Map();
      colState.binaryChoices = new Map();
      for (const f of data.files) {
        if (!f.is_binary) {
          colState.hunkChoices.set(f.path, new Map());
        }
      }
      closeModal("modalCollab");
      openModal("modalConflictMerge");
      renderConflictModal();
    } catch (err) {
      showToast(`读取冲突列表失败：${err.message}`, 4200);
    }
  }

  function countConflictProgress() {
    const data = colState.conflictData;
    if (!data || !data.files) return { total: 0, resolved: 0 };
    let total = 0;
    let resolved = 0;
    for (const f of data.files) {
      if (f.is_binary) {
        total += 1;
        if (colState.binaryChoices.has(f.path)) resolved += 1;
      } else {
        const cnt = (f.conflicts || []).length;
        total += cnt;
        const map = colState.hunkChoices.get(f.path);
        if (map) resolved += map.size;
      }
    }
    return { total, resolved };
  }

  function buildResolvedFileText(fileObj) {
    const choices = colState.hunkChoices.get(fileObj.path) || new Map();
    const outLines = [];
    for (const seg of fileObj.segments || []) {
      if (seg.kind === "common") {
        outLines.push(...(seg.lines || []));
      } else if (seg.kind === "conflict") {
        const pick = choices.get(seg.id);
        if (pick === "ours") {
          outLines.push(...(seg.ours_lines || []));
        } else if (pick === "theirs") {
          outLines.push(...(seg.theirs_lines || []));
        } else if (pick === "both_ours") {
          outLines.push(...(seg.ours_lines || []), ...(seg.theirs_lines || []));
        } else if (pick === "both_theirs") {
          outLines.push(...(seg.theirs_lines || []), ...(seg.ours_lines || []));
        }
      }
    }
    return outLines.join("\n") + (fileObj.ends_with_newline ? "\n" : "");
  }

  function renderConflictModal() {
    const data = colState.conflictData;
    if (!data || !data.files || !data.files.length) return;
    const files = data.files;
    const idx = Math.max(0, Math.min(colState.activeConflictFileIdx, files.length - 1));
    colState.activeConflictFileIdx = idx;
    const curFile = files[idx];

    const { total, resolved } = countConflictProgress();
    const progEl = $("conflictProgressBadge");
    if (progEl) {
      progEl.className = `badge ${resolved === total && total > 0 ? "badge-ok" : "badge-warn"}`;
      progEl.textContent = `已选 ${resolved} / ${total} 处`;
    }
    const applyBtn = $("btnApplyMergeResolve");
    if (applyBtn) {
      applyBtn.disabled = total === 0 || resolved < total;
    }

    // File switcher pills
    const tabsEl = $("conflictFileTabs");
    if (tabsEl) {
      tabsEl.innerHTML = files
        .map((f, i) => {
          const fTotal = f.is_binary ? 1 : (f.conflicts || []).length;
          const fDone = f.is_binary
            ? colState.binaryChoices.has(f.path)
              ? 1
              : 0
            : (colState.hunkChoices.get(f.path) || new Map()).size;
          const doneCls = fDone >= fTotal ? "is-done" : "";
          return `<button type="button" class="conflict-file-pill ${i === idx ? "active" : ""} ${doneCls}" data-idx="${i}">
            <span>${escapeHtml(f.path)}</span>
            <span class="conflict-pill-cnt">${fDone}/${fTotal}</span>
          </button>`;
        })
        .join("");
      tabsEl.querySelectorAll(".conflict-file-pill").forEach((b) => {
        b.addEventListener("click", () => {
          colState.activeConflictFileIdx = Number(b.dataset.idx);
          renderConflictModal();
        });
      });
    }

    // Render body for current conflicted file
    const bodyEl = $("conflictHunksBody");
    if (!bodyEl) return;

    if (curFile.is_binary) {
      const pick = colState.binaryChoices.get(curFile.path) || "";
      bodyEl.innerHTML = `<div class="conflict-hunk-card">
        <div class="conflict-hunk-head">
          <span>二进制资源文件冲突：<code>${escapeHtml(curFile.path)}</code></span>
          <span class="badge ${pick ? "badge-ok" : "badge-warn"}">${pick ? (pick === "ours" ? "已选：我的版本" : "已选：合作者版本") : "请选择保留哪一版"}</span>
        </div>
        <div class="conflict-actions-row">
          <button type="button" class="btn btn-xs ${pick === "ours" ? "btn-primary" : "btn-subtle"} btn-bin-pick" data-side="ours">保留我的文件</button>
          <button type="button" class="btn btn-xs ${pick === "theirs" ? "btn-primary" : "btn-subtle"} btn-bin-pick" data-side="theirs">采纳合作者文件</button>
        </div>
      </div>`;
      bodyEl.querySelectorAll(".btn-bin-pick").forEach((b) => {
        b.addEventListener("click", () => {
          colState.binaryChoices.set(curFile.path, b.dataset.side);
          renderConflictModal();
        });
      });
      return;
    }

    const choices = colState.hunkChoices.get(curFile.path) || new Map();
    const hunks = curFile.conflicts || [];
    const pickLabel = {
      ours: "保留我的",
      theirs: "采纳合作者",
      both_ours: "合并（我在前）",
      both_theirs: "合并（对方在前）",
    };

    bodyEl.innerHTML = hunks
      .map((h) => {
        const picked = choices.get(h.id) || "";
        const oursCode = h.ours ? escapeHtml(h.ours) : `<span class="muted-hint">（此块为空）</span>`;
        const theirsCode = h.theirs ? escapeHtml(h.theirs) : `<span class="muted-hint">（此块为空）</span>`;
        return `<div class="conflict-hunk-card ${picked ? "is-resolved" : ""}">
          <div class="conflict-hunk-head">
            <span>冲突块 #${h.id + 1} · L${h.start_line}</span>
            <span class="badge ${picked ? "badge-ok" : "badge-warn"}">${picked ? `✓ ${pickLabel[picked]}` : "待选择"}</span>
          </div>
          <div class="conflict-sides-grid">
            <div class="conflict-side conflict-side-ours ${picked === "ours" || picked === "both_ours" || picked === "both_theirs" ? "selected" : ""}">
              <div class="conflict-side-label">我的版本（本地）</div>
              <pre class="conflict-code">${oursCode}</pre>
            </div>
            <div class="conflict-side conflict-side-theirs ${picked === "theirs" || picked === "both_ours" || picked === "both_theirs" ? "selected" : ""}">
              <div class="conflict-side-label">合作者版本（远端）</div>
              <pre class="conflict-code">${theirsCode}</pre>
            </div>
          </div>
          <div class="conflict-actions-row">
            <button type="button" class="btn btn-xs ${picked === "ours" ? "btn-primary" : "btn-subtle"} btn-hunk-pick" data-hid="${h.id}" data-pick="ours">保留我的</button>
            <button type="button" class="btn btn-xs ${picked === "theirs" ? "btn-primary" : "btn-subtle"} btn-hunk-pick" data-hid="${h.id}" data-pick="theirs">采纳合作者</button>
            <button type="button" class="btn btn-xs ${picked === "both_ours" ? "btn-primary" : "btn-subtle"} btn-hunk-pick" data-hid="${h.id}" data-pick="both_ours">合并（我在前）</button>
            <button type="button" class="btn btn-xs ${picked === "both_theirs" ? "btn-primary" : "btn-subtle"} btn-hunk-pick" data-hid="${h.id}" data-pick="both_theirs">合并（对方在前）</button>
          </div>
        </div>`;
      })
      .join("");

    bodyEl.querySelectorAll(".btn-hunk-pick").forEach((b) => {
      b.addEventListener("click", () => {
        choices.set(Number(b.dataset.hid), b.dataset.pick);
        colState.hunkChoices.set(curFile.path, choices);
        renderConflictModal();
      });
    });
  }

  function applyBulkConflictChoice(side) {
    const data = colState.conflictData;
    if (!data || !data.files) return;
    const curFile = data.files[colState.activeConflictFileIdx];
    if (!curFile) return;
    if (curFile.is_binary) {
      colState.binaryChoices.set(curFile.path, side);
    } else {
      const map = colState.hunkChoices.get(curFile.path) || new Map();
      for (const h of curFile.conflicts || []) {
        map.set(h.id, side);
      }
      colState.hunkChoices.set(curFile.path, map);
    }
    renderConflictModal();
  }

  async function submitConflictResolution() {
    if (!state.currentProject || !colState.conflictData) return;
    const { total, resolved } = countConflictProgress();
    if (resolved < total) return showToast("请先为所有冲突块选择合并方式");

    const btn = $("btnApplyMergeResolve");
    const origTxt = btn ? btn.textContent : "";
    if (btn) {
      btn.disabled = true;
      btn.textContent = "正在合并并编译…";
    }
    try {
      const resolutions = {};
      const binaryChoices = {};
      for (const f of colState.conflictData.files) {
        if (f.is_binary) {
          binaryChoices[f.path] = colState.binaryChoices.get(f.path) || "ours";
        } else {
          resolutions[f.path] = buildResolvedFileText(f);
        }
      }
      const res = await api(
        "POST",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/collab/resolve-conflicts`,
        { resolutions, binary_choices: binaryChoices }
      );
      closeModal("modalConflictMerge");
      colState.conflictData = null;

      // Reload active file, file tree, comments, and auto-compile!
      const filesData = await api("GET", `/api/projects/${encodeURIComponent(state.currentProject.id)}/files`);
      state.files = filesData.files || [];
      renderFileList();
      if (state.currentFile && state.files.some((f) => f.path === state.currentFile)) {
        await loadFile(state.currentFile);
      }
      await refreshGitStatus();
      await refreshSnapshots().catch(() => {});
      if (window.HachimitexPro && typeof window.HachimitexPro.refreshComments === "function") {
        window.HachimitexPro.refreshComments();
      }
      colState.remoteStatus = await checkRemoteUpdates({ silent: true });
      updateCollabTopbarUI();
      showToast(`${res.message || "冲突已解决"}，正在重新编译 PDF…`, 3600);
      runCompile().catch(() => {});
    } catch (err) {
      showToast(`提交合并失败：${err.message}`, 4500);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = origTxt;
      }
    }
  }

  async function abortActiveMerge() {
    if (!state.currentProject) return;
    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/collab/abort-merge`, {});
      closeModal("modalConflictMerge");
      colState.conflictData = null;
      if (state.currentFile) await loadFile(state.currentFile);
      await refreshGitStatus();
      colState.remoteStatus = await checkRemoteUpdates({ silent: true });
      updateCollabTopbarUI();
      showToast(res.message || "已取消本次合并");
    } catch (err) {
      showToast(`取消合并失败：${err.message}`, 4200);
    }
  }

  /* ---------- Event Bindings ---------- */
  function bindCollabEvents() {
    if ($("btnCollab")) $("btnCollab").addEventListener("click", () => openCollabModal());
    if ($("btnCollabUpdatePill")) {
      $("btnCollabUpdatePill").addEventListener("click", () => {
        const hasConf = Boolean(
          (colState.remoteStatus && colState.remoteStatus.has_conflicts) ||
          (state.currentGitStatus && state.currentGitStatus.has_conflicts)
        );
        if (hasConf) {
          openConflictMergeModal();
        } else {
          runCollabSmartPull({ recompile: true });
        }
      });
    }

    document.querySelectorAll("#collabModalTabs .seg-btn").forEach((b) => {
      b.addEventListener("click", () => switchCollabTab(b.dataset.coltab));
    });

    if ($("btnCollabGoLogin")) {
      $("btnCollabGoLogin").addEventListener("click", () => {
        closeModal("modalCollab");
        if ($("btnCloudSync")) $("btnCloudSync").click();
      });
    }
    if ($("btnCollabShareNow")) $("btnCollabShareNow").addEventListener("click", startShareProject);
    if ($("btnCollabSendInvite")) $("btnCollabSendInvite").addEventListener("click", sendCollaboratorInvite);
    if ($("collabInviteUserInput")) {
      $("collabInviteUserInput").addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          sendCollaboratorInvite();
        }
      });
    }
    if ($("btnCollabSmartPull")) $("btnCollabSmartPull").addEventListener("click", () => runCollabSmartPull({ recompile: true }));
    if ($("btnCollabQuickPush")) $("btnCollabQuickPush").addEventListener("click", runCollabQuickPush);
    if ($("btnCollabCopySlug")) {
      $("btnCollabCopySlug").addEventListener("click", async () => {
        const slug = colState.info && colState.info.full_name;
        if (!slug) return;
        try {
          await navigator.clipboard.writeText(slug);
          showToast(`已复制协作仓库地址：${slug}`);
        } catch {
          showToast(`协作仓库：${slug}`);
        }
      });
    }

    if ($("btnRefreshMyInvites")) $("btnRefreshMyInvites").addEventListener("click", () => refreshIncomingInvitations({ silent: false }));
    if ($("btnCollabJoinBySlug")) $("btnCollabJoinBySlug").addEventListener("click", joinCollabBySlug);
    if ($("collabJoinRepoInput")) {
      $("collabJoinRepoInput").addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          joinCollabBySlug();
        }
      });
    }

    // Conflict Merge Modal bindings
    if ($("btnConflictAllOurs")) $("btnConflictAllOurs").addEventListener("click", () => applyBulkConflictChoice("ours"));
    if ($("btnConflictAllTheirs")) $("btnConflictAllTheirs").addEventListener("click", () => applyBulkConflictChoice("theirs"));
    if ($("btnApplyMergeResolve")) $("btnApplyMergeResolve").addEventListener("click", submitConflictResolution);
    if ($("btnAbortMerge")) $("btnAbortMerge").addEventListener("click", abortActiveMerge);

    startBackgroundPolling();
    setTimeout(() => {
      refreshIncomingInvitations({ silent: true });
      if (state.currentProject) checkRemoteUpdates({ silent: true });
    }, 2400);
  }

  bindCollabEvents();

  window.HachimitexCollab = {
    openCollabModal,
    openConflictMergeModal,
    runSmartPull: runCollabSmartPull,
    checkRemoteUpdates,
    refreshIncomingInvitations,
    onProjectChanged: () => {
      colState.info = null;
      colState.remoteStatus = null;
      updateCollabTopbarUI();
      if (state.currentProject && state.currentGitStatus && state.currentGitStatus.has_conflicts) {
        openConflictMergeModal();
      } else {
        setTimeout(() => checkRemoteUpdates({ silent: true }), 800);
      }
    },
    onGitHubChanged: () => {
      refreshIncomingInvitations({ silent: true });
      updateCollabTopbarUI();
    },
  };
})();
