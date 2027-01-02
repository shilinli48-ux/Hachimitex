/* Hachimitex — Desktop IDE Controller */

const IS_MAC = /Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent || "");
const MOD_PRIMARY = IS_MAC ? "⌘" : "Ctrl+";
const MOD_ALT = IS_MAC ? "⌥" : "Alt+";
let EDITOR_LINE_HEIGHT = 21;
const EDITOR_PAD_TOP = 14;

function adaptShortcuts(text) {
  if (IS_MAC || !text) return text;
  return String(text)
    .replace(/⇧⌘/g, "Ctrl+Shift+")
    .replace(/⇧/g, "Shift+")
    .replace(/⌘\+/g, "Ctrl+")
    .replace(/⌘/g, "Ctrl+")
    .replace(/⌥\+/g, "Alt+")
    .replace(/⌥/g, "Alt+");
}

const ICONS = {
  fileTex: `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M4 2h5.5L13 5.5V13.5a.8.8 0 0 1-.8.8H4a.8.8 0 0 1-.8-.8V2.8A.8.8 0 0 1 4 2Z"/><path d="M9.5 2v3.5H13M5.5 8.5h5M5.5 11h3.5"/></svg>`,
  fileBib: `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3.2A1.2 1.2 0 0 1 4.2 2H13v11H4.2A1.2 1.2 0 0 0 3 14.2V3.2Z"/><path d="M3 13a1.2 1.2 0 0 1 1.2-1.2H13"/></svg>`,
  fileAsset: `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><rect x="2.5" y="3" width="11" height="10" rx="1.6"/><circle cx="6" cy="6.3" r="1"/><path d="m2.5 11 3-3 2.5 2.5 2-2 3.5 3.5"/></svg>`,
  chevron: `<svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M3 4.5 6 7.5 9 4.5"/></svg>`,
  title: `<svg viewBox="0 0 14 14" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M2.5 3.5h9M7 3.5v7.5"/></svg>`,
  abstract: `<svg viewBox="0 0 14 14" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"><path d="M2.5 4h9M2.5 7h9M2.5 10h6"/></svg>`,
  translate: `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 4h7M6 2.5V4M8 4c-.6 2.7-2.4 5-5 6.2M4.3 6.2c.9 1.5 2.2 2.8 3.8 3.6"/><path d="m9.2 13.5 2.3-6 2.3 6M9.9 11.7h3.2"/></svg>`,
};

const state = {
  projects: [],
  currentProject: null,
  currentFile: "main.tex",
  files: [],
  settings: null,
  templates: [],
  analysis: null,
  lastBuild: null,
  lastGoodBuild: null,
  lastGoodBuildProjectId: null,
  lastCompileLog: "",
  activeDiffBuild: null,
  autoCompileEnabled: false,
  autoCompileTimer: null,
  buildStamp: 0,
  previewMode: "rendered", // rendered | native
  zoom: 100,
  dirty: false,
  compiling: false,
  pendingAiReplacement: null,
  editorFlashLine: null,
  editorFlashTimer: null,
  bibInfo: null,
  bibSearchResults: [],
  bibSearching: false,
  outline: [],
  outlineMode: "sections",
  mathIndex: null,
  foldedProofs: new Map(),
  foldSeq: 0,
  lastBracketMatch: null,
  hasPandoc: false,
  collapsedOutlineIds: new Set(),
  lastParaTranslation: null,
  paraTransHistory: [],
  translatingPara: false,
  paraTransRenderMath: true,
  paraTransExpanded: false,
  layoutMode: "split-lr",
  pdfChannel: null,
  popoutWin: null,
  github: null,
  ghWorkspaceRepo: null,
  ghWorkspacePapers: [],
  ghRepos: [],
  currentGitStatus: null,
  ghWebPollTimer: null,
  ghWebOAuthState: "",
  ghWebAuthorizeUrl: "",
  editorHistory: new Map(),
  autoSyncing: false,
  findState: { open: false, query: "", caseSensitive: false, regex: false, matches: [], activeIdx: -1 },
  acState: { open: false, items: [], activeIdx: 0, replaceStart: 0, replaceEnd: 0, kind: "" },
  editorPrefs: { fontSize: 13, tabSize: 2, syntaxHighlight: true, autocomplete: true, mathSnippets: true },
  activeHelpTab: "guide",
  appVersion: "0.9.0",
  updateInfo: null,
  checkingUpdate: false,
  applyingUpdate: false,
  updateAppliedPendingRestart: false,
  fetchedModelsByProvider: {},
};

const $ = (id) => document.getElementById(id);

async function api(method, url, body = null) {
  const opts = { method, headers: {} };
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(url, opts);
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
  return data;
}

let toastTimer = null;
function showToast(msg, ms = 2800) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), ms);
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/* ---------- Bootstrap ---------- */
function startWindowHeartbeat() {
  // Keep Windows standalone browser-mode server alive even if msedge.exe hands off the window to an existing Edge process.
  setInterval(() => {
    fetch("/api/ping", { cache: "no-store" }).catch(() => {});
  }, 8000);
  window.addEventListener("pagehide", () => {
    try {
      if (navigator.sendBeacon) navigator.sendBeacon("/api/window-closed", "{}");
    } catch {}
  });
}

async function init() {
  startWindowHeartbeat();
  setupPdfBroadcastChannel();
  bindEvents();
  try {
    applyLayoutMode(localStorage.getItem("hachimitex_layout_mode") || "split-lr", { silent: true });
  } catch {
    applyLayoutMode("split-lr", { silent: true });
  }
  const status = await api("GET", "/api/status");
  state.appVersion = status.version || "0.9.0";
  if ($("settingsVersionText")) $("settingsVersionText").textContent = `v${state.appVersion}`;
  if ($("updateCurrentVer")) $("updateCurrentVer").textContent = `v${state.appVersion}`;
  state.settings = status.settings;
  state.engines = status.engines || {};
  state.hasPdfRender = Boolean(status.pdfrender);
  state.hasPandoc = Boolean(status.pandoc);
  state.templates = status.templates || [];
  renderEnvBadges(state.engines, state.hasPdfRender);
  applySettingsToUI(state.settings);
  populateTemplateDropdown();

  await refreshProjects();
  if (state.projects.length > 0) {
    await selectProject(state.projects[0].id);
    // Run initial compile automatically so the user immediately sees the compiled PDF!
    await runCompile();
  } else {
    updateEmptyWorkspaceState();
  }
  // Auto-discover cloud GitHub papers in the background (Overleaf-style seamless cross-device access)
  if (state.github && state.github.logged_in) {
    refreshGitHubRepos({ silent: true, notifyCloudPapers: true }).catch(() => {});
  }
  // Quietly check for new versions in background (zero startup slowdown; subtle pill only shows if newer)
  setTimeout(() => runCheckUpdate({ silent: true }).catch(() => {}), 4000);
}

function renderEnvBadges(engines, hasPdfRender) {
  const hasFullTex = Boolean(engines.xelatex || engines.pdflatex || engines.lualatex);
  const hasTectonic = Boolean(engines.tectonic);
  const isBundledTec = Boolean(engines.tectonic_bundled);
  const hasSyncTex = Boolean(engines.synctex || engines.synctex_builtin);

  const items = [
    { label: "XeLaTeX", on: Boolean(engines.xelatex) },
    { label: "pdfLaTeX", on: Boolean(engines.pdflatex) },
    { label: "LuaLaTeX", on: Boolean(engines.lualatex) },
    { label: isBundledTec ? "Tectonic(内置)" : "Tectonic", on: hasTectonic },
    { label: "BibTeX", on: Boolean(engines.bibtex || hasTectonic) },
    { label: "SyncTeX", on: hasSyncTex },
    { label: "Git", on: Boolean(engines.git) },
    { label: IS_MAC ? "PDFKit" : "PyMuPDF", on: Boolean(hasPdfRender) },
  ];
  $("envBadges").innerHTML = items
    .map((it) => `<span class="env-badge ${it.on ? "" : "off"}">${escapeHtml(it.label)}</span>`)
    .join("");

  const notice = $("envTexNotice");
  if (notice) {
    if (!hasFullTex && !hasTectonic) {
      notice.className = "env-tex-notice warn";
      notice.textContent = "未检测到 TeX 编译器，请点击下方按钮查看 1 分钟安装引导。";
      const envSec = document.querySelector('.sidebar-section[data-section="env"]');
      if (envSec) envSec.classList.remove("collapsed");
    } else if (!hasFullTex && hasTectonic) {
      notice.className = "env-tex-notice ok";
      notice.textContent = "已就绪：使用内置 Tectonic 开箱编译（首次编译需联网缓存宏包）。";
    } else {
      notice.className = "env-tex-notice hidden";
      notice.textContent = "";
    }
  }
}

function renderModelDropdownForProvider(providerId, selectedModel = "", customModelsList = null) {
  const sel = $("llmModelSelect");
  const customInput = $("llmModel");
  if (!sel || !customInput) return;

  const llm = (state.settings && state.settings.llm) || {};
  const prof = (llm.profiles && llm.profiles[providerId]) || {};
  const models =
    Array.isArray(customModelsList) && customModelsList.length
      ? customModelsList
      : Array.isArray(state.fetchedModelsByProvider[providerId]) && state.fetchedModelsByProvider[providerId].length
        ? state.fetchedModelsByProvider[providerId]
        : Array.isArray(prof.models)
          ? prof.models
          : [];

  const targetModel = (selectedModel || prof.model || prof.default_model || "").trim();
  const optionsHtml = models
    .map((m) => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.label || m.id)}</option>`)
    .join("");
  sel.innerHTML = `${optionsHtml}<option value="__custom__">手动输入其他模型名…</option>`;

  const hasExact = targetModel && models.some((m) => m.id === targetModel);
  if (hasExact) {
    sel.value = targetModel;
    customInput.value = targetModel;
    customInput.classList.add("hidden");
  } else if (targetModel && providerId !== "demo") {
    sel.value = "__custom__";
    customInput.value = targetModel;
    customInput.classList.remove("hidden");
  } else if (models.length > 0) {
    sel.value = models[0].id;
    customInput.value = models[0].id;
    customInput.classList.add("hidden");
  } else {
    sel.value = "__custom__";
    customInput.value = "";
    customInput.classList.toggle("hidden", providerId === "demo");
  }
  customInput.placeholder = prof.default_model ? `输入模型 ID（如 ${prof.default_model}）` : "输入自定义模型 ID";
}

function getSelectedLlmModel() {
  const sel = $("llmModelSelect");
  const customInput = $("llmModel");
  if (!sel) return customInput ? customInput.value.trim() : "";
  if (sel.value === "__custom__") return customInput ? customInput.value.trim() : "";
  return sel.value.trim();
}

function populateProviderFields(providerId) {
  const llm = (state.settings && state.settings.llm) || {};
  const profiles = llm.profiles || {};
  const prof = profiles[providerId] || {};

  const isDemo = providerId === "demo";
  if ($("llmModelRow")) $("llmModelRow").classList.toggle("hidden", isDemo);
  if ($("llmBaseUrlRow")) $("llmBaseUrlRow").classList.toggle("hidden", isDemo);

  renderModelDropdownForProvider(providerId, prof.model || "");
  $("llmBaseUrl").value = prof.base_url || "";
  $("llmBaseUrl").placeholder = prof.default_base_url || "https://your-proxy.example.com/v1";
  $("llmApiKey").value = "";
  $("llmApiKey").type = "password";
  if ($("btnToggleApiKeyVis")) $("btnToggleApiKeyVis").textContent = "显示";

  const needsKey = prof.needs_key !== false;
  $("apiKeyRow").classList.toggle("hidden", !needsKey);
  const badge = $("apiKeyStatusBadge");
  const clearBtn = $("btnClearApiKey");
  if (prof.has_key) {
    const storeTxt =
      prof.key_storage === "keychain"
        ? "钥匙串已加密保存"
        : prof.key_storage === "dpapi"
          ? "Windows DPAPI 已加密"
          : "已保存在本机";
    badge.className = "badge badge-ok";
    badge.textContent = `${storeTxt} (${prof.key_preview || "••••"})`;
    $("llmApiKey").placeholder = "已保存（留空保持不变，输入新 Key 将覆盖）";
    clearBtn.classList.remove("hidden");
  } else {
    badge.className = "badge badge-muted";
    badge.textContent = "未配置";
    $("llmApiKey").placeholder = providerId === "gemini" ? "AIza..." : providerId === "claude" ? "sk-ant-..." : "sk-...";
    clearBtn.classList.add("hidden");
  }
  const testRes = $("apiTestResult");
  if (testRes) {
    testRes.classList.add("hidden");
    testRes.textContent = "";
  }
}

function applySettingsToUI(s) {
  if (!s) return;
  const llm = s.llm || {};
  const comp = s.compiler || {};

  $("chkAutoPkg").checked = comp.auto_packages !== false;
  if ($("lblAutoPkg")) {
    $("lblAutoPkg").dataset.tip = $("chkAutoPkg").checked ? "自动补宏包：开" : "自动补宏包：关";
  }
  $("engineSelect").value = comp.engine || "auto";

  const profiles = llm.profiles || {};
  const curProf = profiles[llm.provider] || {};
  const provLabel = curProf.name || llm.provider || "离线演示";
  const hasKey = Boolean(llm.has_key || curProf.has_key);
  const hasCustomUrl = Boolean((llm.base_url || curProf.base_url || "").trim());
  const activeKey =
    llm.provider === "ollama" ||
    (llm.provider === "custom" ? hasKey && hasCustomUrl : llm.provider !== "demo" && hasKey);
  $("apiDot").className = `status-dot dot-badge ${activeKey ? "dot-ok" : "dot-amber"}`;
  const secTag =
    activeKey && llm.key_storage === "keychain"
      ? "（钥匙串）"
      : activeKey && llm.key_storage === "dpapi"
        ? "（DPAPI）"
        : "";
  $("btnApiSettings").dataset.tip = `大模型 API · ${provLabel}${secTag}`;

  // Populate API modal
  $("llmProvider").value = llm.provider || "demo";
  populateProviderFields(llm.provider || "demo");
  $("targetLangSelect").value = comp.target_lang || "auto";
  if ($("prefTargetLang")) $("prefTargetLang").value = comp.target_lang || "auto";
  if ($("paraTransLang")) $("paraTransLang").value = comp.target_lang || "auto";

  if (s.github) {
    state.github = s.github;
    renderGitHubAccountUI();
  }

  const sync = s.sync || {};
  if ($("chkAutoSyncCompile")) $("chkAutoSyncCompile").checked = sync.auto_sync_on_compile !== false;
  if ($("chkAutoPullOpen")) $("chkAutoPullOpen").checked = sync.auto_pull_on_open !== false;
  if (window.HachimitexAgent && typeof window.HachimitexAgent.refreshContextState === "function") {
    window.HachimitexAgent.refreshContextState();
  }
}

function populateTemplateDropdown() {
  $("newProjTemplate").innerHTML = state.templates
    .map((t) => `<option value="${escapeHtml(t.id)}">${escapeHtml(t.name)}</option>`)
    .join("");
}

/* ---------- Projects & Files (Overleaf-Style Single Workspace Cloud + Local Switcher) ---------- */
function renderProjectSelector() {
  const sel = $("projectSelect");
  if (!sel) return;
  const localProjs = state.projects || [];
  const wsPapers = state.ghWorkspacePapers || [];
  const syncedIds = new Set(wsPapers.filter((p) => p.local_project_id).map((p) => p.local_project_id));
  const cloudOnlyPapers = wsPapers.filter((p) => !p.local_project_id);

  let html = "";
  if (cloudOnlyPapers.length > 0) {
    if (localProjs.length > 0) {
      html += `<optgroup label="本机论文">`;
      html += localProjs
        .map((p) => {
          const prefix = syncedIds.has(p.id) ? "☁ " : "";
          return `<option value="${escapeHtml(p.id)}">${escapeHtml(prefix + p.name)}</option>`;
        })
        .join("");
      html += `</optgroup>`;
    } else {
      html += `<option value="" disabled selected>选择云端论文或新建…</option>`;
    }
    html += `<optgroup label="☁ 云端论文空间（点选直接打开）">`;
    html += cloudOnlyPapers
      .map((p) => `<option value="ws::${escapeHtml(p.folder)}">☁ ${escapeHtml(p.name || p.folder)}（云端）</option>`)
      .join("");
    html += `</optgroup>`;
  } else if (localProjs.length === 0) {
    html = `<option value="" disabled selected>暂无项目</option>`;
  } else {
    html = localProjs
      .map((p) => {
        const prefix = syncedIds.has(p.id) ? "☁ " : "";
        return `<option value="${escapeHtml(p.id)}">${escapeHtml(prefix + p.name)}</option>`;
      })
      .join("");
  }

  sel.innerHTML = html;
  if (state.currentProject && localProjs.some((p) => p.id === state.currentProject.id)) {
    sel.value = state.currentProject.id;
  }

  const dot = $("cloudNewDot");
  if (dot) {
    dot.classList.toggle("hidden", cloudOnlyPapers.length === 0);
  }
  if ($("btnProjectHub")) {
    $("btnProjectHub").dataset.tip =
      cloudOnlyPapers.length > 0
        ? `我的论文库（云端空间有 ${cloudOnlyPapers.length} 篇待打开论文）|⌘O`
        : "我的论文库（本机 + 专属云端空间）|⌘O";
  }
}

async function openWorkspacePaperDirectly(paper) {
  if (!paper || !paper.folder) return;
  showToast(`正在从云端空间同步打开 ${paper.name || paper.folder}…`, 8000);
  const res = await api("POST", "/api/github/workspace/open", {
    folder: paper.folder,
    name: paper.name || paper.folder,
  });
  await refreshProjects();
  await refreshGitHubRepos({ silent: true });
  closeModal("modalProjectHub");
  closeModal("modalSync");
  await selectProject(res.project.id);
  showToast(res.message || `已打开云端论文 ${paper.name || paper.folder}`, 3600);
  await runCompile();
}

async function importStandaloneRepoByUrl(rawUrl, btnEl = null) {
  const url = (rawUrl || "").trim();
  if (!url) {
    showToast("请输入 Git 仓库地址（例如 https://github.com/user/fast-slow 或 user/fast-slow）", 3400);
    return;
  }
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = "导入中…";
  }
  try {
    const res = await api("POST", "/api/github/import-url", { repo_url: url });
    await refreshProjects();
    closeModal("modalProjectHub");
    closeModal("modalSync");
    await selectProject(res.project.id);
    showToast(res.message || `已导入独立仓库 ${res.project.name}`, 3600);
    await runCompile();
  } catch (err) {
    showToast(err.message, 4500);
  } finally {
    if (btnEl) {
      btnEl.disabled = false;
      btnEl.textContent = "导入并打开";
    }
  }
}

async function openProjectHubModal(tabName = "papers") {
  state.activeProjHubTab = tabName || state.activeProjHubTab || "papers";
  if (state.activeProjHubTab === "all_gh") state.activeProjHubTab = "cloud_only";
  document.querySelectorAll("#projHubTabs .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.hubtab === state.activeProjHubTab);
  });
  if ($("projHubSearch")) $("projHubSearch").value = "";
  openModal("modalProjectHub");
  renderProjectHubList();
  if (state.github && state.github.logged_in) {
    await refreshGitHubRepos({ silent: true });
    renderProjectHubList();
  }
}

function renderProjectHubList() {
  const listEl = $("projHubList");
  const bannerEl = $("projHubLoginBanner");
  const footerEl = $("projHubFooterInfo");
  if (!listEl) return;

  const signedIn = Boolean(state.github && state.github.logged_in);
  if (bannerEl) bannerEl.classList.toggle("hidden", signedIn);

  const tab = state.activeProjHubTab || "papers";
  const kw = ($("projHubSearch") ? $("projHubSearch").value : "").trim().toLowerCase();
  const localProjs = state.projects || [];
  const wsPapers = state.ghWorkspacePapers || [];
  const wsRepo = state.ghWorkspaceRepo;
  const wsFullName = (wsRepo && wsRepo.full_name) || (signedIn ? `${state.github.login}/hachimitex-workspace` : "hachimitex-workspace");

  const wsByLocalId = new Map();
  for (const p of wsPapers) {
    if (p.local_project_id) wsByLocalId.set(p.local_project_id, p);
  }
  const cloudOnlyPapers = wsPapers.filter((p) => !p.local_project_id);

  let html = "";

  if (tab === "papers") {
    const rows = [];
    // 1. Un-downloaded papers from single dedicated workspace repo FIRST
    for (const wp of cloudOnlyPapers) {
      if (kw && !`${wp.name} ${wp.folder} ${wp.main_file}`.toLowerCase().includes(kw)) continue;
      rows.push({ kind: "cloud", paper: wp });
    }
    // 2. All local projects
    for (const p of localProjs) {
      const linked = wsByLocalId.get(p.id) || null;
      if (kw && !`${p.name} ${p.id} ${linked ? linked.folder : ""}`.toLowerCase().includes(kw)) continue;
      rows.push({ kind: "local", proj: p, ws: linked });
    }

    if (rows.length === 0) {
      html = kw
        ? `<div class="muted-hint">未找到匹配的论文项目。</div>`
        : `<div class="muted-hint" style="padding:26px 12px;text-align:center;">论文库目前为空，点击上方「+ 新建空白」或「模板广场」开始你的第一篇论文。</div>`;
    } else {
      html = rows
        .map((item) => {
          if (item.kind === "cloud") {
            const wp = item.paper;
            const dateStr = wp.updated_at ? new Date(wp.updated_at).toLocaleDateString() : "";
            return `
              <div class="proj-hub-row is-cloud-new">
                <div class="proj-hub-info">
                  <div class="proj-hub-title-row">
                    <span class="proj-hub-name">☁ ${escapeHtml(wp.name || wp.folder)}</span>
                    <span class="api-badge-accent">专属云端空间</span>
                    <span class="badge badge-muted">${wp.file_count || 0} 个文件</span>
                  </div>
                  <div class="proj-hub-sub">${escapeHtml(wsFullName)}/${escapeHtml(wp.folder)} · ${escapeHtml(wp.main_file || "main.tex")}${dateStr ? ` · ${escapeHtml(dateStr)}` : ""}</div>
                </div>
                <div class="proj-hub-actions">
                  <button type="button" class="btn btn-xs btn-primary btn-hub-open-ws" data-folder="${escapeHtml(wp.folder)}">直接打开</button>
                </div>
              </div>`;
          }
          const p = item.proj;
          const wp = item.ws;
          const isCur = Boolean(state.currentProject && state.currentProject.id === p.id);
          const syncBadge = wp
            ? `<span class="badge badge-ok">☁ 云端空间 · ${escapeHtml(wp.folder)}</span>`
            : `<span class="badge badge-muted">本机项目</span>`;
          const curBadge = isCur ? `<span class="api-badge-accent">当前打开</span>` : "";
          const syncAction =
            !wp && signedIn
              ? `<button type="button" class="btn btn-xs btn-subtle btn-hub-add-ws" data-pid="${escapeHtml(p.id)}">加入云端</button>`
              : "";
          return `
            <div class="proj-hub-row ${isCur ? "is-active" : ""}">
              <div class="proj-hub-info">
                <div class="proj-hub-title-row">
                  <span class="proj-hub-name">${escapeHtml(p.name)}</span>
                  ${syncBadge}
                  ${curBadge}
                </div>
                <div class="proj-hub-sub">${escapeHtml(p.main_file || "main.tex")} · ${escapeHtml(wp ? `${wsFullName}/${wp.folder}` : p.path || "")}</div>
              </div>
              <div class="proj-hub-actions">
                ${syncAction}
                <button type="button" class="btn btn-xs ${isCur ? "btn-subtle" : "btn-tinted"} btn-hub-open-local" data-pid="${escapeHtml(p.id)}">${isCur ? "当前" : "打开"}</button>
                <button type="button" class="btn btn-xs btn-subtle btn-hub-del" data-pid="${escapeHtml(p.id)}" data-pname="${escapeHtml(p.name)}" title="从论文库移除">移除</button>
              </div>
            </div>`;
        })
        .join("");
    }
  } else {
    // cloud_only tab -> dedicated hachimitex-workspace paper folders
    const list = wsPapers.filter(
      (wp) => !kw || `${wp.name} ${wp.folder} ${wp.main_file}`.toLowerCase().includes(kw)
    );
    if (!signedIn) {
      html = `<div class="muted-hint">请先点击上方「GitHub 一键登录」，系统将自动连接你的私有空间 <code>hachimitex-workspace</code>（绝不扫描你其他代码库）。</div>`;
    } else if (list.length === 0) {
      html = `<div class="muted-hint">你的专属云端空间 <code>${escapeHtml(wsFullName)}</code> 目前还是空的！切回「全部论文」点击任意本地论文旁的「加入云端」，或点「+ 新建论文」即可自动同步上云。</div>`;
    } else {
      html = list
        .map((wp) => {
          const dateStr = wp.updated_at ? new Date(wp.updated_at).toLocaleDateString() : "";
          const actionBtn = wp.local_project_id
            ? `<button type="button" class="btn btn-xs btn-tinted btn-hub-open-local" data-pid="${escapeHtml(wp.local_project_id)}">打开本地</button>`
            : `<button type="button" class="btn btn-xs btn-primary btn-hub-open-ws" data-folder="${escapeHtml(wp.folder)}">直接打开</button>`;
          return `
            <div class="proj-hub-row ${wp.local_project_id ? "" : "is-cloud-new"}">
              <div class="proj-hub-info">
                <div class="proj-hub-title-row">
                  <span class="proj-hub-name">☁ ${escapeHtml(wp.name || wp.folder)}</span>
                  <span class="badge ${wp.local_project_id ? "badge-ok" : "badge-muted"}">${wp.local_project_id ? "已同步本机" : "云端未下载"}</span>
                  <span class="badge badge-muted">${wp.file_count || 0} 个文件</span>
                </div>
                <div class="proj-hub-sub">${escapeHtml(wsFullName)}/${escapeHtml(wp.folder)} · ${escapeHtml(wp.main_file || "main.tex")}${dateStr ? ` · ${escapeHtml(dateStr)}` : ""}</div>
              </div>
              <div class="proj-hub-actions">${actionBtn}</div>
            </div>`;
        })
        .join("");
    }
  }

  listEl.innerHTML = html;
  if (footerEl) {
    footerEl.textContent = signedIn
      ? `专属私有空间：${wsFullName}（仅访问此单库）· 云端 ${wsPapers.length} 篇论文 · 本机 ${localProjs.length} 个项目`
      : "提示：登录 GitHub 后仅访问专属私有库 hachimitex-workspace，绝不扫描其他仓库。";
  }

  listEl.querySelectorAll(".btn-hub-open-local").forEach((btn) => {
    btn.addEventListener("click", async () => {
      closeModal("modalProjectHub");
      await selectProject(btn.dataset.pid);
      await runCompile();
    });
  });

  listEl.querySelectorAll(".btn-hub-del").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pid = btn.dataset.pid;
      const pname = btn.dataset.pname || pid;
      if (!window.confirm(`确定从论文库移除「${pname}」吗？（不会删除你手动打开的外部文件夹，也不会删除 GitHub 云端备份）`)) {
        return;
      }
      try {
        await api("POST", `/api/projects/${encodeURIComponent(pid)}/delete`, { delete_files: true });
        await refreshProjects();
        if (state.github && state.github.logged_in) {
          await refreshGitHubRepos({ silent: true });
        }
        if (state.currentProject && state.currentProject.id === pid) {
          if (state.projects.length > 0) {
            await selectProject(state.projects[0].id);
            await runCompile();
          } else {
            state.currentProject = null;
            updateEmptyWorkspaceState();
          }
        }
        renderProjectHubList();
        showToast(`已移除「${pname}」`);
      } catch (err) {
        showToast(`移除失败：${err.message}`, 3600);
      }
    });
  });

  listEl.querySelectorAll(".btn-hub-add-ws").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pid = btn.dataset.pid;
      btn.disabled = true;
      btn.textContent = "同步上云…";
      try {
        if (state.currentProject && state.currentProject.id === pid && state.dirty) {
          await saveCurrentFile(true);
        }
        const res = await api("POST", `/api/projects/${encodeURIComponent(pid)}/github/add-to-workspace`, {});
        await Promise.all([refreshProjects(), refreshGitHubRepos({ silent: true })]);
        if (state.currentProject && state.currentProject.id === pid) {
          await refreshGitStatus();
        }
        renderProjectHubList();
        showToast(`✅ ${res.message}`, 3600);
      } catch (err) {
        showToast(err.message, 4200);
        btn.disabled = false;
        btn.textContent = "加入云端";
      }
    });
  });

  listEl.querySelectorAll(".btn-hub-open-ws").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const folder = btn.dataset.folder;
      const paper = (state.ghWorkspacePapers || []).find((p) => p.folder === folder);
      if (!paper) return;
      btn.disabled = true;
      btn.textContent = "同步打开中…";
      try {
        await openWorkspacePaperDirectly(paper);
      } catch (err) {
        showToast(err.message, 4500);
        btn.disabled = false;
        btn.textContent = "直接打开";
      }
    });
  });
}

function updateEmptyWorkspaceState() {
  const isEmpty = !state.projects || state.projects.length === 0;
  const overlay = $("workspaceEmptyOverlay");
  if (overlay) overlay.classList.toggle("hidden", !isEmpty);
  if (isEmpty) {
    state.currentProject = null;
    state.files = [];
    state.dirty = false;
    if ($("codeEditor")) $("codeEditor").value = "";
    if ($("currentFileLabel")) $("currentFileLabel").textContent = "—";
    if ($("fileList")) $("fileList").innerHTML = "";
    if ($("outlineTree")) $("outlineTree").innerHTML = `<div class="muted-hint">新建或打开项目后显示大纲</div>`;
    if ($("outlineBadge")) $("outlineBadge").textContent = "0";
    if ($("buildRibbon")) $("buildRibbon").innerHTML = `<span class="ribbon-main">暂无打开的项目</span>`;
    if ($("srcPages")) {
      $("srcPages").innerHTML = `<div class="empty-state"><div class="empty-title">准备编译 PDF</div></div>`;
    }
    updateLineNumbers();
    updateTopbarSyncIndicator();
  }
}

async function createBlankProject() {
  const raw = window.prompt("新建空白论文名称：", "未命名论文");
  if (raw === null) return;
  const name = raw.trim() || "未命名论文";
  const loggedIn = Boolean(state.github && state.github.logged_in);
  try {
    const res = await api("POST", "/api/projects/create", {
      name,
      template_id: "blank_article",
      sync_to_workspace: loggedIn,
    });
    closeModal("modalProjectHub");
    await refreshProjects();
    if (loggedIn) await refreshGitHubRepos({ silent: true });
    await selectProject(res.project.id);
    showToast(res.workspace_note ? `✅ ${res.workspace_note}` : `已新建空白论文：${res.project.name}`, 3200);
    await runCompile();
  } catch (err) {
    showToast(`新建失败：${err.message}`, 4000);
  }
}

async function refreshProjects() {
  const data = await api("GET", "/api/projects");
  state.projects = data.projects || [];
  renderProjectSelector();
  updateEmptyWorkspaceState();
}

async function selectProject(projectId) {
  closeAutocomplete();
  if ($("workspaceEmptyOverlay")) $("workspaceEmptyOverlay").classList.add("hidden");
  const prevPid = state.currentProject ? state.currentProject.id : null;
  const data = await api("GET", `/api/projects/${encodeURIComponent(projectId)}/files`);
  state.currentProject = data.project;
  state.files = data.files || [];
  if (prevPid !== projectId) {
    state.lastGoodBuild = null;
    state.lastGoodBuildProjectId = null;
    state.lastCompileLog = "";
    state.activeDiffBuild = null;
  }
  $("projectSelect").value = projectId;
  renderFileList();
  const mainFile = state.currentProject.main_file || "main.tex";
  const target = state.files.find((f) => f.path === mainFile) || state.files.find((f) => f.editable);
  if (target) {
    await loadFile(target.path);
  }
  refreshProjectBibInfo().catch(() => {});
  await refreshGitStatus().catch(() => {});
  if (window.HachimitexPro && typeof window.HachimitexPro.onProjectChanged === "function") {
    window.HachimitexPro.onProjectChanged();
  }
  if (window.HachimitexCollab && typeof window.HachimitexCollab.onProjectChanged === "function") {
    window.HachimitexCollab.onProjectChanged();
  }

  if (window.HachimitexAgent && typeof window.HachimitexAgent.onProjectChanged === "function") {
    window.HachimitexAgent.onProjectChanged(projectId);
  }

  // Optional auto-pull when switching/opening a Git-bound project with a clean working tree
  const autoPullOn = $("chkAutoPullOpen")
    ? $("chkAutoPullOpen").checked
    : !(state.settings && state.settings.sync && state.settings.sync.auto_pull_on_open === false);
  const st = state.currentGitStatus;
  if (autoPullOn && st && st.is_repo && st.remote_url && st.dirty_count === 0) {
    autoPullOnProjectOpen(projectId);
  }
}

async function autoPullOnProjectOpen(projectId) {
  if (state.autoSyncing) return;
  state.autoSyncing = true;
  updateTopbarSyncIndicator();
  try {
    const beforeHash = state.currentGitStatus && state.currentGitStatus.last_commit && state.currentGitStatus.last_commit.hash;
    const res = await api("POST", `/api/projects/${encodeURIComponent(projectId)}/git/pull`, {});
    if (!state.currentProject || state.currentProject.id !== projectId) return;
    const afterHash = res.status && res.status.last_commit && res.status.last_commit.hash;
    state.currentGitStatus = res.status || state.currentGitStatus;
    if (afterHash && afterHash !== beforeHash) {
      await loadFile(state.currentFile);
      showToast("已自动从 GitHub 拉取最新改动", 2600);
      await runCompile();
    }
  } catch (err) {
    // Non-intrusive when offline or remote empty
    console.warn("auto-pull skipped:", err.message);
  } finally {
    state.autoSyncing = false;
    updateTopbarSyncIndicator();
  }
}

async function autoPushAfterCompile(projectId) {
  if (state.autoSyncing || !state.currentProject || state.currentProject.id !== projectId) return;
  const autoSyncOn = $("chkAutoSyncCompile")
    ? $("chkAutoSyncCompile").checked
    : !(state.settings && state.settings.sync && state.settings.sync.auto_sync_on_compile === false);
  if (!autoSyncOn) return;

  try {
    const st = await api("GET", `/api/projects/${encodeURIComponent(projectId)}/git/status`);
    state.currentGitStatus = st;
    if (!st || !st.is_repo || !st.remote_url) return;
    // Skip if working tree is clean and already has at least one pushed commit
    if (st.dirty_count === 0 && st.last_commit) return;

    state.autoSyncing = true;
    updateTopbarSyncIndicator();
    const ts = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const res = await api("POST", `/api/projects/${encodeURIComponent(projectId)}/git/push`, {
      message: `Auto-sync on compile (${ts})`,
    });
    if (state.currentProject && state.currentProject.id === projectId) {
      state.currentGitStatus = res.status || state.currentGitStatus;
      updateRibbonSyncTag();
    }
  } catch (err) {
    console.warn("auto-push after compile failed:", err.message);
    showToast(`后台自动同步未完成：${err.message}`, 3600);
  } finally {
    state.autoSyncing = false;
    updateTopbarSyncIndicator();
  }
}

function renderFileList() {
  const mainFile = (state.currentProject && state.currentProject.main_file) || "main.tex";
  const imgExts = new Set([".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"]);
  $("fileList").innerHTML = state.files
    .map((f) => {
      const icon = f.ext === ".tex" ? ICONS.fileTex : f.ext === ".bib" ? ICONS.fileBib : ICONS.fileAsset;
      const isMain = f.path === mainFile;
      return `
      <li class="file-item ${f.path === state.currentFile ? "active" : ""}" data-path="${escapeHtml(f.path)}" data-ext="${escapeHtml(f.ext || "")}" data-editable="${f.editable ? "1" : "0"}" title="左键打开 · 右键管理（设为主文件 / 重命名 / 删除）">
        <span class="file-item-left">${icon}<span>${escapeHtml(f.path)}</span>${isMain ? `<span class="file-main-badge">主</span>` : ""}</span>
        <span class="file-ext">${escapeHtml(f.ext)}</span>
      </li>`;
    })
    .join("");
  document.querySelectorAll(".file-item").forEach((el) => {
    el.addEventListener("click", () => {
      const p = el.dataset.path;
      const fileObj = state.files.find((x) => x.path === p);
      if (fileObj && fileObj.editable) {
        loadFile(p);
      } else if (fileObj && imgExts.has((fileObj.ext || "").toLowerCase()) && window.HachimitexPro) {
        window.HachimitexPro.openImagePreview(p);
      } else {
        showToast("该文件为非文本资源，编译时会自动引用（右键可在文件管理器中显示）");
      }
    });
    el.addEventListener("contextmenu", (e) => {
      if (window.HachimitexPro && typeof window.HachimitexPro.openFileContextMenu === "function") {
        window.HachimitexPro.openFileContextMenu(e, el.dataset.path);
      }
    });
  });
}

async function loadFile(relPath) {
  if (!state.currentProject) return;
  const data = await api(
    "GET",
    `/api/projects/${encodeURIComponent(state.currentProject.id)}/file?path=${encodeURIComponent(relPath)}`
  );
  state.foldedProofs.clear();
  state.currentFile = relPath;
  $("currentFileLabel").textContent = relPath;
  $("codeEditor").value = data.content;
  state.dirty = false;
  $("saveStatus").textContent = "已保存";
  updateFoldBadgeUI();
  initEditorHistoryForCurrentFile(data.content);
  updateLineNumbers();
  renderFileList();
  window.HachimitexV07?.updateBeamerToolbar?.();
  if (relPath.endsWith(".tex")) {
    await runAnalyze();
    if (window.HachimitexMathStudio && typeof window.HachimitexMathStudio.refreshMathIndex === "function") {
      window.HachimitexMathStudio.refreshMathIndex();
    }
  }
}

/* ---------- Safe Reversible Proof Folding (Disk & SyncTeX Always Expand Cleanly) ---------- */
const FOLD_MARKER_RE = /%%% ▸ \[已折叠 ([^\]]+?) · (\d+) 行 · 双击展开\] #(F\d+) %%%/g;

function expandFoldsInText(raw) {
  if (!raw || !state.foldedProofs || state.foldedProofs.size === 0) return raw;
  return raw.replace(FOLD_MARKER_RE, (full, _hdr, _cnt, fid) => {
    const entry = state.foldedProofs.get(fid);
    return entry ? entry.origText : full;
  });
}

function updateFoldBadgeUI() {
  const btn = document.querySelector('#editorFormatBar [data-fmt="fold_proofs"]');
  const cnt = state.foldedProofs ? state.foldedProofs.size : 0;
  if (btn) {
    btn.classList.toggle("active", cnt > 0);
    btn.dataset.tip = cnt > 0 ? `展开已折叠证明 (${cnt})` : "折叠所有证明块";
  }
}

function toggleFoldProofs() {
  const editor = $("codeEditor");
  if (!editor || !state.currentFile.endsWith(".tex")) {
    return showToast("仅支持在 .tex 文件中折叠证明块");
  }
  if (state.foldedProofs.size > 0) {
    recordEditorHistory({ force: true, kind: "pre_unfold" });
    editor.value = expandFoldsInText(editor.value);
    state.foldedProofs.clear();
    updateFoldBadgeUI();
    updateLineNumbers();
    updateCursorPos();
    showToast("已展开全部证明块", 1800);
    return;
  }

  const src = editor.value;
  const re = /\\begin\{proof\}(?:\[([^\]]*)\])?[\s\S]*?\\end\{proof\}/g;
  let folded = 0;
  const nextVal = src.replace(re, (match, optTitle) => {
    const lineCount = match.split("\n").length;
    if (lineCount < 3) return match;
    state.foldSeq += 1;
    const fid = `F${state.foldSeq}`;
    const hdr = (optTitle || "proof").trim();
    state.foldedProofs.set(fid, { origText: match, header: hdr, lineCount });
    folded += 1;
    return `%%% ▸ [已折叠 ${hdr} · ${lineCount} 行 · 双击展开] #${fid} %%%`;
  });

  if (folded === 0) {
    return showToast("当前文件中没有可折叠的 \\begin{proof}...\\end{proof} 块", 2200);
  }
  recordEditorHistory({ force: true, kind: "pre_fold" });
  editor.value = nextVal;
  updateFoldBadgeUI();
  updateLineNumbers();
  updateCursorPos();
  showToast(`已折叠 ${folded} 段证明（双击任意折叠行可单独展开，保存与编译自动完整还原）`, 3200);
}

function tryExpandFoldAtCaret() {
  const editor = $("codeEditor");
  if (!editor || state.foldedProofs.size === 0) return false;
  const pos = editor.selectionStart;
  const lineStart = editor.value.lastIndexOf("\n", pos - 1) + 1;
  const nl = editor.value.indexOf("\n", pos);
  const lineEnd = nl === -1 ? editor.value.length : nl;
  const lineText = editor.value.slice(lineStart, lineEnd);
  const m = lineText.match(/%%% ▸ \[已折叠 [^\]]+? · \d+ 行 · 双击展开\] #(F\d+) %%%/);
  if (!m) return false;
  const fid = m[1];
  const entry = state.foldedProofs.get(fid);
  if (!entry) return false;
  recordEditorHistory({ force: true, kind: "unfold_one" });
  editor.value = editor.value.slice(0, lineStart) + entry.origText + editor.value.slice(lineEnd);
  state.foldedProofs.delete(fid);
  editor.setSelectionRange(lineStart, lineStart);
  updateFoldBadgeUI();
  updateLineNumbers();
  updateCursorPos();
  showToast(`已展开 ${entry.header}（${entry.lineCount} 行）`, 1800);
  return true;
}

async function saveCurrentFile(silent = false) {
  if (!state.currentProject) return;
  const content = expandFoldsInText($("codeEditor").value);
  await api("PUT", `/api/projects/${encodeURIComponent(state.currentProject.id)}/file`, {
    path: state.currentFile,
    content,
  });
  state.dirty = false;
  $("saveStatus").textContent = "已保存";
  const hist = getCurrentHistoryEntry();
  if (hist) hist.savedValue = $("codeEditor").value;
  if (!silent) showToast(`已保存 ${state.currentFile}`);
}

/* ---------- Per-File Undo / Redo History Engine (⌘Z / ⇧⌘Z / Ctrl+Z / Ctrl+Y) ---------- */
const MAX_HISTORY_STEPS = 200;

function currentHistoryKey() {
  const pid = state.currentProject ? state.currentProject.id : "_";
  return `${pid}::${state.currentFile || "main.tex"}`;
}

function getCurrentHistoryEntry() {
  return state.editorHistory.get(currentHistoryKey()) || null;
}

function captureEditorSnapshot() {
  const editor = $("codeEditor");
  return {
    value: editor.value,
    selectionStart: editor.selectionStart,
    selectionEnd: editor.selectionEnd,
    scrollTop: editor.scrollTop,
  };
}

function initEditorHistoryForCurrentFile(initialContent) {
  const key = currentHistoryKey();
  const existing = state.editorHistory.get(key);
  if (existing && existing.stack[existing.index] && existing.stack[existing.index].value === initialContent) {
    existing.savedValue = initialContent;
    updateUndoRedoButtons();
    return;
  }
  state.editorHistory.set(key, {
    stack: [{ value: initialContent, selectionStart: 0, selectionEnd: 0, scrollTop: 0 }],
    index: 0,
    lastKind: "init",
    lastTs: Date.now(),
    savedValue: initialContent,
  });
  updateUndoRedoButtons();
}

function recordEditorHistory({ force = false, kind = "edit" } = {}) {
  const key = currentHistoryKey();
  let entry = state.editorHistory.get(key);
  const snap = captureEditorSnapshot();
  const now = Date.now();

  if (!entry) {
    entry = {
      stack: [snap],
      index: 0,
      lastKind: kind,
      lastTs: now,
      savedValue: snap.value,
    };
    state.editorHistory.set(key, entry);
    updateUndoRedoButtons();
    return;
  }

  const cur = entry.stack[entry.index];
  if (cur && cur.value === snap.value) {
    cur.selectionStart = snap.selectionStart;
    cur.selectionEnd = snap.selectionEnd;
    cur.scrollTop = snap.scrollTop;
    updateUndoRedoButtons();
    return;
  }

  // Discard redo branch whenever a new edit happens after undo
  if (entry.index < entry.stack.length - 1) {
    entry.stack.length = entry.index + 1;
  }

  const prevVal = cur ? cur.value : "";
  const deltaLen = Math.abs(snap.value.length - prevVal.length);
  const addedNewline = snap.value.length > prevVal.length && snap.value.slice(Math.max(0, snap.selectionStart - 1), snap.selectionStart) === "\n";
  const canCoalesce =
    !force &&
    entry.index > 0 &&
    (kind === "insert" || kind === "delete") &&
    entry.lastKind === kind &&
    now - entry.lastTs < 650 &&
    deltaLen <= 2 &&
    !addedNewline;

  if (canCoalesce) {
    entry.stack[entry.index] = snap;
  } else {
    entry.stack.push(snap);
    if (entry.stack.length > MAX_HISTORY_STEPS) {
      entry.stack.shift();
    }
    entry.index = entry.stack.length - 1;
  }
  entry.lastKind = kind;
  entry.lastTs = now;
  updateUndoRedoButtons();
}

function updateUndoRedoButtons() {
  const entry = getCurrentHistoryEntry();
  const canUndo = Boolean(entry && entry.index > 0);
  const canRedo = Boolean(entry && entry.index < entry.stack.length - 1);
  if ($("btnUndo")) $("btnUndo").disabled = !canUndo;
  if ($("btnRedo")) $("btnRedo").disabled = !canRedo;
}

function applyHistorySnapshot(snap, entry) {
  const editor = $("codeEditor");
  editor.value = snap.value;
  editor.focus();
  editor.setSelectionRange(snap.selectionStart, snap.selectionEnd);
  editor.scrollTop = snap.scrollTop;
  $("lineGutter").scrollTop = snap.scrollTop;
  if ($("editorHighlight")) {
    $("editorHighlight").scrollTop = snap.scrollTop;
    $("editorHighlight").scrollLeft = editor.scrollLeft;
  }

  const isDirty = snap.value !== entry.savedValue;
  state.dirty = isDirty;
  $("saveStatus").textContent = isDirty ? "未保存" : "已保存";
  updateLineNumbers();
  updateCursorPos();
  positionEditorLineFlash();
  scheduleAnalyze();
  updateUndoRedoButtons();
}

function isAnyModalOpen() {
  return Boolean(document.querySelector(".modal-backdrop:not(.hidden)"));
}

function performEditorUndo() {
  const active = document.activeElement;
  if (active && active !== $("codeEditor") && (active.tagName === "INPUT" || active.tagName === "TEXTAREA")) {
    try {
      document.execCommand("undo");
    } catch {}
    return;
  }
  if (isAnyModalOpen()) return;
  const entry = getCurrentHistoryEntry();
  if (!entry || entry.index <= 0) return;
  entry.index -= 1;
  entry.lastKind = "undo";
  entry.lastTs = 0;
  applyHistorySnapshot(entry.stack[entry.index], entry);
}

function performEditorRedo() {
  const active = document.activeElement;
  if (active && active !== $("codeEditor") && (active.tagName === "INPUT" || active.tagName === "TEXTAREA")) {
    try {
      document.execCommand("redo");
    } catch {}
    return;
  }
  if (isAnyModalOpen()) return;
  const entry = getCurrentHistoryEntry();
  if (!entry || entry.index >= entry.stack.length - 1) return;
  entry.index += 1;
  entry.lastKind = "redo";
  entry.lastTs = 0;
  applyHistorySnapshot(entry.stack[entry.index], entry);
}

window.__hachimitexUndo = performEditorUndo;
window.__hachimitexRedo = performEditorRedo;

/* ---------- Editor Utilities, Syntax Highlight, Word Count, Find & Autocomplete ---------- */
function updateLineNumbers() {
  const editor = $("codeEditor");
  const lines = editor.value.split("\n").length;
  let buf = "";
  for (let i = 1; i <= lines; i++) buf += i + "\n";
  $("lineGutter").textContent = buf;
  if (state.findState.open && state.findState.query) {
    computeFindMatches(false);
  } else {
    renderEditorHighlight();
  }
  scheduleWordCount();
}

function highlightLatexSegment(seg, isBib) {
  if (!seg) return "";
  if (isBib) {
    const bibRe = /(%[^\n]*)|(@[a-zA-Z]+)(\s*\{\s*)([^,\s}]+)|(\b[a-zA-Z_-]+\b)(\s*=)|([{}])/g;
    let out = "";
    let last = 0;
    let m;
    while ((m = bibRe.exec(seg)) !== null) {
      if (m.index > last) out += escapeHtml(seg.slice(last, m.index));
      if (m[1]) {
        out += `<span class="hl-comment">${escapeHtml(m[1])}</span>`;
      } else if (m[2]) {
        out += `<span class="hl-bibtype">${escapeHtml(m[2])}</span>${escapeHtml(m[3])}<span class="hl-bibkey">${escapeHtml(m[4])}</span>`;
      } else if (m[5]) {
        out += `<span class="hl-cmd">${escapeHtml(m[5])}</span>${escapeHtml(m[6])}`;
      } else if (m[7]) {
        out += `<span class="hl-brace">${escapeHtml(m[7])}</span>`;
      }
      last = bibRe.lastIndex;
    }
    if (last < seg.length) out += escapeHtml(seg.slice(last));
    return out;
  }

  // Fast single-pass LaTeX tokenizer: comments, math, \begin/\end, headings, refs/cites, commands, braces
  const texRe =
    /((?:^|[^\\])(?:\\\\)*)(%[^\n]*)|(\$\$[\s\S]*?\$\$|\$(?:\\.|[^$\\\n])+\$)|(\\(?:begin|end))(\{[^}\n]*\})|(\\(?:part|chapter|section|subsection|subsubsection|paragraph|title|author|caption)\*?)|(\\(?:cite[a-zA-Z]*|parencite|textcite|autocite|ref|eqref|cref|Cref|autoref|pageref|label))(\{[^}\n]*\})|(\\[a-zA-Z@]+\*?|\\[^a-zA-Z\s])|([{}[\]])/g;
  let out = "";
  let last = 0;
  let m;
  while ((m = texRe.exec(seg)) !== null) {
    if (m.index > last) out += escapeHtml(seg.slice(last, m.index));
    if (m[2] !== undefined) {
      const cmt = m[2];
      if (cmt.startsWith("%%% ▸ [已折叠 ")) {
        out += `${escapeHtml(m[1])}<span class="hl-fold-marker">${escapeHtml(cmt)}</span>`;
      } else {
        out += `${escapeHtml(m[1])}<span class="hl-comment">${escapeHtml(cmt)}</span>`;
      }
    } else if (m[3] !== undefined) {
      out += `<span class="hl-math">${escapeHtml(m[3])}</span>`;
    } else if (m[4] !== undefined) {
      out += `<span class="hl-env">${escapeHtml(m[4])}${escapeHtml(m[5])}</span>`;
    } else if (m[6] !== undefined) {
      out += `<span class="hl-heading">${escapeHtml(m[6])}</span>`;
    } else if (m[7] !== undefined) {
      out += `<span class="hl-ref">${escapeHtml(m[7])}${escapeHtml(m[8])}</span>`;
    } else if (m[9] !== undefined) {
      out += `<span class="hl-cmd">${escapeHtml(m[9])}</span>`;
    } else if (m[10] !== undefined) {
      out += `<span class="hl-brace">${escapeHtml(m[10])}</span>`;
    }
    last = texRe.lastIndex;
  }
  if (last < seg.length) out += escapeHtml(seg.slice(last));
  return out;
}

function isEscapedChar(text, idx) {
  let bs = 0;
  let k = idx - 1;
  while (k >= 0 && text[k] === "\\") {
    bs += 1;
    k -= 1;
  }
  return bs % 2 === 1;
}

function findMatchingBracketPair(text, caret) {
  if (!text || caret < 0) return null;
  const opens = { "{": "}", "[": "]", "(": ")" };
  const closes = { "}": "{", "]": "[", ")": "(" };
  const candidates = [caret, caret - 1];

  for (const idx of candidates) {
    if (idx < 0 || idx >= text.length) continue;
    const ch = text[idx];
    if (isEscapedChar(text, idx)) continue;

    if (opens[ch]) {
      const target = opens[ch];
      let depth = 0;
      const limit = Math.min(text.length, idx + 8000);
      for (let i = idx; i < limit; i++) {
        if (isEscapedChar(text, i)) continue;
        if (text[i] === ch) depth++;
        else if (text[i] === target) {
          depth--;
          if (depth === 0) return { a: idx, b: i, ok: true };
        }
      }
      return { a: idx, b: -1, ok: false };
    }
    if (closes[ch]) {
      const target = closes[ch];
      let depth = 0;
      const limit = Math.max(0, idx - 8000);
      for (let i = idx; i >= limit; i--) {
        if (isEscapedChar(text, i)) continue;
        if (text[i] === ch) depth++;
        else if (text[i] === target) {
          depth--;
          if (depth === 0) return { a: i, b: idx, ok: true };
        }
      }
      return { a: idx, b: -1, ok: false };
    }
    if (ch === "$") {
      // Match single $ pair on nearby lines (skip $$ display handled naturally)
      if (text[idx + 1] === "$" || text[idx - 1] === "$") continue;
      // Count unescaped single $ on current paragraph before idx to tell open vs close
      const paraStart = Math.max(0, text.lastIndexOf("\n\n", idx));
      let countBefore = 0;
      for (let i = paraStart; i < idx; i++) {
        if (text[i] === "$" && !isEscapedChar(text, i) && text[i + 1] !== "$" && text[i - 1] !== "$") countBefore++;
      }
      if (countBefore % 2 === 0) {
        const limit = Math.min(text.length, idx + 2500);
        for (let i = idx + 1; i < limit; i++) {
          if (text[i] === "\n" && text[i + 1] === "\n") break;
          if (text[i] === "$" && !isEscapedChar(text, i) && text[i + 1] !== "$" && text[i - 1] !== "$") {
            return { a: idx, b: i, ok: true };
          }
        }
        return { a: idx, b: -1, ok: false };
      } else {
        for (let i = idx - 1; i >= paraStart; i--) {
          if (text[i] === "$" && !isEscapedChar(text, i) && text[i + 1] !== "$" && text[i - 1] !== "$") {
            return { a: i, b: idx, ok: true };
          }
        }
        return { a: idx, b: -1, ok: false };
      }
    }
  }
  return null;
}

function renderEditorHighlight() {
  const pre = $("editorHighlight");
  const editor = $("codeEditor");
  if (!pre || !editor) return;
  const text = editor.value;
  const isBib = state.currentFile.endsWith(".bib");
  const isTex = /\.(tex|cls|sty|dtx)$/i.test(state.currentFile);
  const useSyntax = state.editorPrefs.syntaxHighlight !== false && (isTex || isBib);
  const matches = state.findState.open && state.findState.matches.length > 0 ? state.findState.matches : null;

  const renderSlice = (s) => (useSyntax ? highlightLatexSegment(s, isBib) : escapeHtml(s));

  // Collect overlay spans (find matches + live matching bracket highlights)
  const overlays = [];
  if (matches) {
    for (let i = 0; i < matches.length; i++) {
      const mt = matches[i];
      overlays.push({ start: mt.start, end: mt.end, cls: i === state.findState.activeIdx ? "hl-search active" : "hl-search", tag: "mark" });
    }
  } else if (isTex && editor.selectionStart === editor.selectionEnd) {
    const bp = findMatchingBracketPair(text, editor.selectionStart);
    state.lastBracketMatch = bp;
    if (bp) {
      const bCls = bp.ok ? "hl-bracket-match" : "hl-bracket-mismatch";
      overlays.push({ start: bp.a, end: bp.a + 1, cls: bCls, tag: "span" });
      if (bp.b >= 0 && bp.b !== bp.a) {
        overlays.push({ start: bp.b, end: bp.b + 1, cls: bCls, tag: "span" });
      }
    }
  }

  let html = "";
  if (overlays.length === 0) {
    html = renderSlice(text);
  } else {
    overlays.sort((a, b) => a.start - b.start);
    let cursor = 0;
    for (const ov of overlays) {
      if (ov.start < cursor) continue;
      if (ov.start > cursor) html += renderSlice(text.slice(cursor, ov.start));
      html += `<${ov.tag} class="${ov.cls}">${escapeHtml(text.slice(ov.start, ov.end))}</${ov.tag}>`;
      cursor = ov.end;
    }
    if (cursor < text.length) html += renderSlice(text.slice(cursor));
  }
  // Trailing newline keeps <pre> height identically matched to <textarea>
  pre.innerHTML = html + "\n ";
  pre.scrollTop = editor.scrollTop;
  pre.scrollLeft = editor.scrollLeft;
}

let wordCountTimer = null;
function scheduleWordCount() {
  clearTimeout(wordCountTimer);
  wordCountTimer = setTimeout(updateWordCount, 220);
}

function computeLatexWordCount(raw) {
  let text = raw || "";
  if (state.currentFile.endsWith(".tex")) {
    const bIdx = text.indexOf("\\begin{document}");
    if (bIdx !== -1) {
      const eIdx = text.lastIndexOf("\\end{document}");
      text = text.slice(bIdx + 16, eIdx > bIdx ? eIdx : text.length);
    }
    // Strip unescaped % comments
    text = text.replace(/(^|[^\\])%[^\n]*/g, "$1");
    // Strip display math & equation environments
    text = text.replace(/\\begin\{(equation\*?|align\*?|gather\*?|multline\*?|eqnarray\*?|verbatim\*?|lstlisting|minted|tikzpicture)\}[\s\S]*?\\end\{\1\}/g, " ");
    text = text.replace(/\$\$[\s\S]*?\$\$/g, " ");
    text = text.replace(/\\\[[\s\S]*?\\\]/g, " ");
    text = text.replace(/\$(?:\\.|[^$\\\n])+\$/g, " ");
    // Remove non-prose commands with arguments
    text = text.replace(/\\(?:label|ref|eqref|cref|Cref|autoref|pageref|cite[a-zA-Z]*|parencite|textcite|includegraphics|bibliographystyle|bibliography|input|include|hspace|vspace|begin|end)(?:\[[^\]]*\])*\{[^{}]*\}/g, " ");
    // Unwrap formatting macros keeping readable words inside
    text = text.replace(/\\(?:textbf|textit|emph|texttt|textrm|textsf|underline|textsc|section|subsection|subsubsection|paragraph|caption|title)\*?\{([^{}]*)\}/g, " $1 ");
    // Drop remaining macro names & braces
    text = text.replace(/\\[a-zA-Z@]+\*?/g, " ");
    text = text.replace(/[{}[\]~\\]/g, " ");
  }
  const cjk = (text.match(/[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]/g) || []).length;
  const latin = (text.replace(/[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]/g, " ").match(/[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)*/g) || []).length;
  return { cjk, latin, total: cjk + latin };
}

function updateWordCount() {
  const badge = $("wordCountBadge");
  if (!badge) return;
  const editor = $("codeEditor");
  const { cjk, latin, total } = computeLatexWordCount(editor.value);
  badge.textContent = `${total} 词`;
  badge.dataset.tip = `正文统计：中文 ${cjk} 字 · 英文 ${latin} 词 · 共 ${total} 词（已剔除 LaTeX 宏命令与注释）`;
}

/* ---------- Floating Find & Replace (⌘F / ⌥⌘F / Ctrl+F / Ctrl+H) ---------- */
function openFindBar(withReplace = false) {
  const bar = $("findReplaceBar");
  const editor = $("codeEditor");
  if (!bar) return;
  state.findState.open = true;
  bar.classList.remove("hidden");
  setReplaceRowOpen(withReplace);

  // Pre-fill single-line selection if any
  if (editor.selectionStart !== editor.selectionEnd) {
    const sel = editor.value.slice(editor.selectionStart, editor.selectionEnd);
    if (sel.length <= 160 && !sel.includes("\n")) {
      $("findInput").value = sel;
      state.findState.query = sel;
    }
  }
  $("findInput").focus();
  $("findInput").select();
  computeFindMatches(true);
}

function closeFindBar() {
  const bar = $("findReplaceBar");
  if (!bar || !state.findState.open) return;
  state.findState.open = false;
  state.findState.matches = [];
  state.findState.activeIdx = -1;
  bar.classList.add("hidden");
  renderEditorHighlight();
  $("codeEditor").focus();
}

function setReplaceRowOpen(open) {
  const bar = $("findReplaceBar");
  const row = $("replaceRow");
  if (!bar || !row) return;
  row.classList.toggle("hidden", !open);
  bar.classList.toggle("replace-open", open);
}

function buildFindRegex() {
  const q = state.findState.query;
  if (!q) return null;
  const flags = state.findState.caseSensitive ? "g" : "gi";
  try {
    const pat = state.findState.regex ? q : q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return new RegExp(pat, flags);
  } catch {
    return null;
  }
}

function computeFindMatches(jumpToNearest = false) {
  const editor = $("codeEditor");
  const countEl = $("findMatchCount");
  state.findState.query = $("findInput") ? $("findInput").value : "";
  const re = buildFindRegex();
  const matches = [];
  if (re && state.findState.query) {
    const text = editor.value;
    let m;
    while ((m = re.exec(text)) !== null) {
      if (m[0].length === 0) {
        re.lastIndex += 1;
        continue;
      }
      matches.push({ start: m.index, end: m.index + m[0].length });
      if (matches.length >= 2000) break;
    }
  }
  state.findState.matches = matches;
  if (matches.length === 0) {
    state.findState.activeIdx = -1;
    if (countEl) {
      countEl.textContent = state.findState.query ? "无匹配" : "0/0";
      countEl.classList.toggle("no-match", Boolean(state.findState.query));
    }
    renderEditorHighlight();
    return;
  }

  if (countEl) countEl.classList.remove("no-match");
  if (jumpToNearest || state.findState.activeIdx < 0 || state.findState.activeIdx >= matches.length) {
    const caret = editor.selectionStart;
    const found = matches.findIndex((mt) => mt.start >= caret);
    state.findState.activeIdx = found >= 0 ? found : 0;
  }
  updateFindCounterAndScroll(jumpToNearest);
}

function updateFindCounterAndScroll(scrollIntoView = true) {
  const countEl = $("findMatchCount");
  const matches = state.findState.matches;
  const idx = state.findState.activeIdx;
  if (countEl) {
    countEl.textContent = matches.length ? `${idx + 1}/${matches.length}` : "0/0";
  }
  renderEditorHighlight();
  if (scrollIntoView && idx >= 0 && matches[idx]) {
    const editor = $("codeEditor");
    const mt = matches[idx];
    const lineNum = editor.value.slice(0, mt.start).split("\n").length;
    const lineTop = EDITOR_PAD_TOP + (lineNum - 1) * EDITOR_LINE_HEIGHT;
    const desiredTop = Math.max(0, lineTop - Math.floor(editor.clientHeight * 0.36));
    editor.scrollTop = desiredTop;
    $("lineGutter").scrollTop = desiredTop;
    if ($("editorHighlight")) $("editorHighlight").scrollTop = desiredTop;
  }
}

function navigateFindMatch(delta) {
  const matches = state.findState.matches;
  if (!matches.length) {
    computeFindMatches(true);
    return;
  }
  state.findState.activeIdx = (state.findState.activeIdx + delta + matches.length) % matches.length;
  updateFindCounterAndScroll(true);
}

function replaceCurrentMatch() {
  const matches = state.findState.matches;
  const idx = state.findState.activeIdx;
  if (!matches.length || idx < 0 || !matches[idx]) return;
  const mt = matches[idx];
  const rep = $("replaceInput").value;
  applyTextPatch(mt.start, mt.end, rep);
  computeFindMatches(true);
}

function replaceAllMatches() {
  const re = buildFindRegex();
  if (!re || !state.findState.query) return;
  const editor = $("codeEditor");
  const before = editor.value;
  const rep = $("replaceInput").value;
  let count = 0;
  const after = before.replace(re, () => {
    count += 1;
    return rep;
  });
  if (count === 0) return;
  recordEditorHistory({ force: true, kind: "pre_replace_all" });
  editor.value = after;
  state.dirty = true;
  $("saveStatus").textContent = "未保存";
  recordEditorHistory({ force: true, kind: "replace_all" });
  updateLineNumbers();
  scheduleAnalyze();
  computeFindMatches(false);
  showToast(`已替换 ${count} 处匹配（⌘Z 可一键撤回）`);
}

window.__hachimitexFind = openFindBar;

/* ---------- Context-Aware LaTeX Smart Autocomplete ---------- */
const LATEX_ENV_COMPLETIONS = [
  { name: "equation", detail: "带编号公式" },
  { name: "equation*", detail: "无编号公式" },
  { name: "align", detail: "多行对齐公式" },
  { name: "align*", detail: "无编号对齐公式" },
  { name: "figure", detail: "插图浮动体" },
  { name: "table", detail: "三线表浮动体" },
  { name: "tabular", detail: "表格内容" },
  { name: "itemize", detail: "无序列表" },
  { name: "enumerate", detail: "有序列表" },
  { name: "abstract", detail: "论文摘要" },
  { name: "theorem", detail: "定理环境" },
  { name: "lemma", detail: "引理环境" },
  { name: "proof", detail: "证明环境" },
  { name: "cases", detail: "分段函数" },
  { name: "bmatrix", detail: "方括号矩阵" },
  { name: "pmatrix", detail: "圆括号矩阵" },
  { name: "algorithm", detail: "算法伪代码" },
  { name: "lstlisting", detail: "代码块" },
];

const LATEX_CMD_COMPLETIONS = [
  { label: "\\section{}", insert: "\\section{$}", detail: "一级章节标题" },
  { label: "\\subsection{}", insert: "\\subsection{$}", detail: "二级子章节" },
  { label: "\\subsubsection{}", insert: "\\subsubsection{$}", detail: "三级子章节" },
  { label: "\\paragraph{}", insert: "\\paragraph{$}", detail: "段落小标题" },
  { label: "\\begin{}", insert: "\\begin{$}", detail: "开始环境" },
  { label: "\\cite{}", insert: "\\cite{$}", detail: "引用参考文献" },
  { label: "\\ref{}", insert: "\\ref{$}", detail: "交叉引用图表/章节" },
  { label: "\\eqref{}", insert: "\\eqref{$}", detail: "带括号公式引用" },
  { label: "\\label{}", insert: "\\label{$}", detail: "定义引用标签" },
  { label: "\\textbf{}", insert: "\\textbf{$}", detail: "粗体" },
  { label: "\\textit{}", insert: "\\textit{$}", detail: "斜体" },
  { label: "\\emph{}", insert: "\\emph{$}", detail: "强调" },
  { label: "\\texttt{}", insert: "\\texttt{$}", detail: "等宽代码体" },
  { label: "\\text{}", insert: "\\text{$}", detail: "公式内正体文本" },
  { label: "\\frac{}{}", insert: "\\frac{$}{}", detail: "分式" },
  { label: "\\sum_{}^{}", insert: "\\sum_{$}^{}", detail: "求和符号" },
  { label: "\\int_{}^{}", insert: "\\int_{$}^{}", detail: "积分符号" },
  { label: "\\lim_{}", insert: "\\lim_{$}", detail: "极限" },
  { label: "\\sqrt{}", insert: "\\sqrt{$}", detail: "根号" },
  { label: "\\mathbb{}", insert: "\\mathbb{$}", detail: "黑板粗体 (ℝ/𝔼)" },
  { label: "\\mathcal{}", insert: "\\mathcal{$}", detail: "花体字母 (ℒ/𝒪)" },
  { label: "\\mathrm{}", insert: "\\mathrm{$}", detail: "数学罗马正体" },
  { label: "\\mathbf{}", insert: "\\mathbf{$}", detail: "数学向量粗体" },
  { label: "\\boldsymbol{}", insert: "\\boldsymbol{$}", detail: "希腊字母加粗" },
  { label: "\\hat{}", insert: "\\hat{$}", detail: "顶帽符号" },
  { label: "\\tilde{}", insert: "\\tilde{$}", detail: "波浪帽" },
  { label: "\\overline{}", insert: "\\overline{$}", detail: "上划线" },
  { label: "\\left( ... \\right)", insert: "\\left( $ \\right)", detail: "自适应括号" },
  { label: "\\includegraphics", insert: "\\includegraphics[width=0.85\\linewidth]{$}", detail: "插入图片" },
  { label: "\\caption{}", insert: "\\caption{$}", detail: "图表标题" },
  { label: "\\centering", insert: "\\centering", detail: "居中对齐" },
  { label: "\\usepackage{}", insert: "\\usepackage{$}", detail: "引入宏包" },
  { label: "\\input{}", insert: "\\input{$}", detail: "引入子 .tex 文件" },
  { label: "\\footnote{}", insert: "\\footnote{$}", detail: "脚注" },
  { label: "\\toprule", insert: "\\toprule", detail: "三线表顶线" },
  { label: "\\midrule", insert: "\\midrule", detail: "三线表中线" },
  { label: "\\bottomrule", insert: "\\bottomrule", detail: "三线表底线" },
  { label: "\\alpha", insert: "\\alpha", detail: "α" },
  { label: "\\beta", insert: "\\beta", detail: "β" },
  { label: "\\gamma", insert: "\\gamma", detail: "γ" },
  { label: "\\delta", insert: "\\delta", detail: "δ" },
  { label: "\\epsilon", insert: "\\epsilon", detail: "ϵ" },
  { label: "\\theta", insert: "\\theta", detail: "θ" },
  { label: "\\lambda", insert: "\\lambda", detail: "λ" },
  { label: "\\mu", insert: "\\mu", detail: "μ" },
  { label: "\\sigma", insert: "\\sigma", detail: "σ" },
  { label: "\\omega", insert: "\\omega", detail: "ω" },
  { label: "\\nabla", insert: "\\nabla", detail: "∇ 梯度" },
  { label: "\\partial", insert: "\\partial", detail: "∂ 偏导" },
  { label: "\\infty", insert: "\\infty", detail: "∞ 无穷" },
  { label: "\\approx", insert: "\\approx", detail: "≈ 约等于" },
  { label: "\\leq", insert: "\\leq", detail: "≤ 小于等于" },
  { label: "\\geq", insert: "\\geq", detail: "≥ 大于等于" },
  { label: "\\neq", insert: "\\neq", detail: "≠ 不等于" },
  { label: "\\times", insert: "\\times", detail: "× 乘号" },
  { label: "\\cdot", insert: "\\cdot", detail: "· 点乘" },
  { label: "\\dots", insert: "\\dots", detail: "… 省略号" },
  { label: "\\in", insert: "\\in", detail: "∈ 属于" },
  { label: "\\subset", insert: "\\subset", detail: "⊂ 子集" },
  { label: "\\forall", insert: "\\forall", detail: "∀ 任意" },
  { label: "\\exists", insert: "\\exists", detail: "∃ 存在" },
];

let cachedMonoCharW = null;
function measureMonoCharWidth() {
  if (cachedMonoCharW) return cachedMonoCharW;
  const span = document.createElement("span");
  span.style.cssText =
    "position:fixed;visibility:hidden;font-family:var(--font-mono);font-size:var(--editor-font-size);white-space:pre;letter-spacing:0;";
  span.textContent = "0123456789";
  document.body.appendChild(span);
  cachedMonoCharW = span.getBoundingClientRect().width / 10 || 7.8;
  span.remove();
  return cachedMonoCharW;
}

function collectDocumentLabels(text) {
  const out = [];
  const seen = new Set();
  const lines = text.split("\n");
  for (let i = 0; i < lines.length; i++) {
    const re = /\\label\{([^}\n]+)\}/g;
    let m;
    while ((m = re.exec(lines[i])) !== null) {
      const key = m[1].trim();
      if (key && !seen.has(key)) {
        seen.add(key);
        out.push({ key, line: i + 1 });
      }
    }
  }
  return out;
}

function closeAutocomplete() {
  if (!state.acState.open) return;
  state.acState.open = false;
  state.acState.items = [];
  if ($("acPopup")) $("acPopup").classList.add("hidden");
}

function updateAutocomplete() {
  if (state.editorPrefs.autocomplete === false) return closeAutocomplete();
  if (!state.currentFile.endsWith(".tex")) return closeAutocomplete();
  const editor = $("codeEditor");
  if (document.activeElement !== editor || editor.selectionStart !== editor.selectionEnd) {
    return closeAutocomplete();
  }

  const pos = editor.selectionStart;
  const lineStart = editor.value.lastIndexOf("\n", pos - 1) + 1;
  const before = editor.value.slice(lineStart, pos);

  let items = [];
  let replaceStart = pos;
  let kind = "";

  // 1. \cite{...} -> BibTeX keys
  const mCite = before.match(/\\(?:cite[a-zA-Z]*|parencite|textcite|autocite)(?:\[[^\]]*\])*\{[^{}]*?([a-zA-Z0-9_.:-]*)$/);
  if (mCite) {
    const prefix = (mCite[1] || "").toLowerCase();
    replaceStart = pos - mCite[1].length;
    kind = "bib";
    const entries = (state.bibInfo && state.bibInfo.entries) || [];
    items = entries
      .filter((e) => !prefix || `${e.key} ${e.title} ${e.author}`.toLowerCase().includes(prefix))
      .slice(0, 12)
      .map((e) => ({
        kind: "BIB",
        label: e.key,
        insert: e.key,
        detail: `${e.year ? `[${e.year}] ` : ""}${e.title || e.author || ""}`,
      }));
  }

  // 2. \ref{...} / \eqref{...} -> cross-file project \label{} keys with theorem/equation previews
  if (!kind) {
    const mRef = before.match(/\\(?:ref|eqref|cref|Cref|autoref|pageref)\{([^{}\s]*)$/);
    if (mRef) {
      const prefix = (mRef[1] || "").toLowerCase();
      replaceStart = pos - mRef[1].length;
      kind = "ref";
      const kindMap = {
        equation: "EQ", theorem: "THM", thm: "THM", lemma: "LEM", lem: "LEM",
        proposition: "PROP", prop: "PROP", corollary: "COR", definition: "DEF",
        assumption: "ASS", remark: "REM", figure: "FIG", table: "TAB", section: "SEC",
      };
      const merged = [];
      const seenK = new Set();
      // Prefer rich cross-file mathIndex labels first
      const idxLabels = (state.mathIndex && state.mathIndex.labels) || [];
      for (const l of idxLabels) {
        if (!l || !l.key || seenK.has(l.key)) continue;
        seenK.add(l.key);
        const loc = l.file && l.file !== state.currentFile ? `${l.file}:L${l.line}` : `L${l.line}`;
        merged.push({
          key: l.key,
          kindTag: kindMap[l.kind] || "REF",
          detail: `${l.title ? l.title + " · " : ""}${loc}`,
        });
      }
      // Merge any freshly typed labels in active buffer not yet indexed
      for (const l of collectDocumentLabels(expandFoldsInText(editor.value))) {
        if (!seenK.has(l.key)) {
          seenK.add(l.key);
          merged.push({ key: l.key, kindTag: "REF", detail: `L${l.line}` });
        }
      }
      items = merged
        .filter((l) => !prefix || `${l.key} ${l.detail}`.toLowerCase().includes(prefix))
        .slice(0, 14)
        .map((l) => ({
          kind: l.kindTag,
          label: l.key,
          insert: l.key,
          detail: l.detail,
        }));
    }
  }

  // 3. \includegraphics[...]{...} -> project image files
  if (!kind) {
    const mImg = before.match(/\\includegraphics(?:\[[^\]]*\])*\{([^{}]*)$/);
    if (mImg) {
      const prefix = (mImg[1] || "").toLowerCase();
      replaceStart = pos - mImg[1].length;
      kind = "img";
      items = (state.files || [])
        .filter((f) => [".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg"].includes(f.ext))
        .filter((f) => !prefix || f.path.toLowerCase().includes(prefix))
        .slice(0, 12)
        .map((f) => ({
          kind: "FIG",
          label: f.path,
          insert: f.path,
          detail: `${Math.max(1, Math.round(f.size / 1024))} KB`,
        }));
    }
  }

  // 4. \begin{...} -> environments with auto-closing \end{...}
  if (!kind) {
    const mBeg = before.match(/\\begin\{([a-zA-Z*]*)$/);
    if (mBeg) {
      const prefix = (mBeg[1] || "").toLowerCase();
      replaceStart = pos - mBeg[1].length;
      kind = "env";
      const hasCloseBrace = editor.value[pos] === "}";
      items = LATEX_ENV_COMPLETIONS.filter((e) => !prefix || e.name.toLowerCase().startsWith(prefix))
        .slice(0, 12)
        .map((e) => ({
          kind: "ENV",
          label: e.name,
          insert: hasCloseBrace ? `${e.name}}\n  $\n\\end{${e.name}}` : `${e.name}}\n  $\n\\end{${e.name}}`,
          consumeRightBrace: hasCloseBrace,
          detail: e.detail,
        }));
    }
  }

  // 5. \command -> common LaTeX commands
  if (!kind) {
    const mCmd = before.match(/(\\[a-zA-Z]{1,20})$/);
    if (mCmd) {
      const prefix = mCmd[1].toLowerCase();
      replaceStart = pos - mCmd[1].length;
      kind = "cmd";
      items = LATEX_CMD_COMPLETIONS.filter((c) => c.label.toLowerCase().startsWith(prefix) && c.label.toLowerCase() !== prefix)
        .slice(0, 12)
        .map((c) => ({
          kind: "CMD",
          label: c.label,
          insert: c.insert,
          detail: c.detail,
        }));
    }
  }

  if (!items.length) return closeAutocomplete();

  state.acState = {
    open: true,
    items,
    activeIdx: 0,
    replaceStart,
    replaceEnd: pos,
    kind,
  };
  renderAutocompletePopup();
}

function renderAutocompletePopup() {
  const popup = $("acPopup");
  const editor = $("codeEditor");
  const wrapper = $("editorWrapper");
  if (!popup || !wrapper) return;
  const { items, activeIdx } = state.acState;

  popup.innerHTML = items
    .map(
      (it, idx) => `
      <div class="ac-item ${idx === activeIdx ? "active" : ""}" data-idx="${idx}" role="option">
        <span class="ac-item-left">
          <span class="ac-kind">${escapeHtml(it.kind)}</span>
          <span class="ac-label">${escapeHtml(it.label)}</span>
        </span>
        <span class="ac-detail">${escapeHtml(it.detail || "")}</span>
      </div>`
    )
    .join("");

  popup.querySelectorAll(".ac-item").forEach((el) => {
    el.addEventListener("mousedown", (e) => {
      e.preventDefault();
      state.acState.activeIdx = Number(el.dataset.idx);
      acceptAutocomplete();
    });
  });

  // Place cleanly right beneath current caret
  const { line, col } = getCursorLineCol();
  const charW = measureMonoCharWidth();
  const caretTop = EDITOR_PAD_TOP + line * EDITOR_LINE_HEIGHT - editor.scrollTop + 4;
  const caretLeft = 48 + 18 + Math.max(0, col - 1) * charW - editor.scrollLeft;

  popup.classList.remove("hidden");
  const wRect = wrapper.getBoundingClientRect();
  const pW = popup.offsetWidth || 260;
  const pH = popup.offsetHeight || 180;
  let left = Math.max(54, Math.min(wRect.width - pW - 10, caretLeft));
  let top = caretTop;
  if (top + pH > wRect.height - 8) {
    top = Math.max(8, caretTop - EDITOR_LINE_HEIGHT - pH - 8);
  }
  popup.style.left = `${Math.round(left)}px`;
  popup.style.top = `${Math.round(top)}px`;
}

function acceptAutocomplete() {
  if (!state.acState.open) return;
  const item = state.acState.items[state.acState.activeIdx];
  if (!item) return closeAutocomplete();

  const editor = $("codeEditor");
  const start = state.acState.replaceStart;
  const end = state.acState.replaceEnd + (item.consumeRightBrace ? 1 : 0);
  const rawInsert = item.insert;
  const markerIdx = rawInsert.indexOf("$");
  const cleanInsert = markerIdx >= 0 ? rawInsert.slice(0, markerIdx) + rawInsert.slice(markerIdx + 1) : rawInsert;
  const caretPos = start + (markerIdx >= 0 ? markerIdx : cleanInsert.length);

  recordEditorHistory({ force: true, kind: "pre_ac" });
  editor.value = editor.value.slice(0, start) + cleanInsert + editor.value.slice(end);
  editor.focus();
  editor.setSelectionRange(caretPos, caretPos);
  state.dirty = true;
  $("saveStatus").textContent = "未保存";
  recordEditorHistory({ force: true, kind: "ac" });
  closeAutocomplete();
  updateLineNumbers();
  updateCursorPos();
  scheduleAnalyze();
}

/* ---------- Clipboard Paste & Drag-Drop Image Insertion ---------- */
function readBlobAsDataURL(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("读取图片失败"));
    reader.readAsDataURL(blob);
  });
}

async function uploadAndInsertImageBlob(blob, filenameHint = "") {
  if (!state.currentProject) {
    showToast("请先打开一个项目再粘贴图片");
    return;
  }
  const mime = (blob.type || "image/png").toLowerCase();
  const ext = mime.includes("jpeg") || mime.includes("jpg") ? "jpg" : mime.includes("webp") ? "webp" : "png";
  showToast("正在保存图片到 figures/ 并插入代码…", 2200);
  try {
    const dataUrl = await readBlobAsDataURL(blob);
    const res = await api(
      "POST",
      `/api/projects/${encodeURIComponent(state.currentProject.id)}/upload-image`,
      {
        data_base64: dataUrl,
        ext,
        filename: filenameHint,
        folder: "figures",
      }
    );
    if (res.files) {
      state.files = res.files;
      renderFileList();
    }
    const editor = $("codeEditor");
    const captionPlaceholder = "在此输入图注";
    const snippet = `\n\\begin{figure}[t]\n  \\centering\n  \\includegraphics[width=0.85\\linewidth]{${res.rel_path}}\n  \\caption{${captionPlaceholder}}\n  \\label{fig:${res.stem}}\n\\end{figure}\n`;
    const s = editor.selectionStart;
    const e = editor.selectionEnd;
    recordEditorHistory({ force: true, kind: "pre_img_paste" });
    editor.value = editor.value.slice(0, s) + snippet + editor.value.slice(e);
    const capStart = s + snippet.indexOf(captionPlaceholder);
    const capEnd = capStart + captionPlaceholder.length;
    editor.focus();
    editor.setSelectionRange(capStart, capEnd);
    state.dirty = true;
    $("saveStatus").textContent = "未保存";
    recordEditorHistory({ force: true, kind: "img_paste" });
    updateLineNumbers();
    updateCursorPos();
    await runAnalyze();
    showToast(`✅ 已保存 ${res.rel_path} 并插入插图环境（直接输入即可修改图注）`, 3400);
  } catch (err) {
    showToast(`图片粘贴失败：${err.message}`, 4000);
  }
}

function getCursorLineCol() {
  const editor = $("codeEditor");
  const before = editor.value.slice(0, editor.selectionStart);
  const lines = before.split("\n");
  return {
    line: lines.length,
    col: lines[lines.length - 1].length + 1,
  };
}

function updateCursorPos() {
  const { line, col } = getCursorLineCol();
  $("cursorPos").textContent = `行 ${line}, 列 ${col}`;
  highlightActiveOutlineItem();
  // Refresh live bracket match highlight when moving adjacent to delimiters
  const editor = $("codeEditor");
  if (editor && state.currentFile.endsWith(".tex") && !state.findState.open) {
    const nextBp = editor.selectionStart === editor.selectionEnd ? findMatchingBracketPair(editor.value, editor.selectionStart) : null;
    const prev = state.lastBracketMatch;
    const changed = Boolean(nextBp) !== Boolean(prev) || (nextBp && prev && (nextBp.a !== prev.a || nextBp.b !== prev.b || nextBp.ok !== prev.ok));
    if (changed) renderEditorHighlight();
  }
  if (window.HachimitexPro && typeof window.HachimitexPro.onCursorMoved === "function") {
    window.HachimitexPro.onCursorMoved();
  }
  if (window.HachimitexMathStudio && typeof window.HachimitexMathStudio.onCursorMoved === "function") {
    window.HachimitexMathStudio.onCursorMoved();
  }
}

function positionEditorLineFlash() {
  const flash = $("editorLineFlash");
  if (!flash || state.editorFlashLine === null) return;
  const editor = $("codeEditor");
  const topPx = EDITOR_PAD_TOP + (state.editorFlashLine - 1) * EDITOR_LINE_HEIGHT - editor.scrollTop;
  if (topPx < -EDITOR_LINE_HEIGHT || topPx > editor.clientHeight) {
    flash.classList.add("hidden");
  } else {
    flash.style.top = `${topPx}px`;
    flash.classList.remove("hidden");
  }
}

function flashEditorLine(lineNum) {
  const flash = $("editorLineFlash");
  if (!flash) return;
  state.editorFlashLine = lineNum;
  clearTimeout(state.editorFlashTimer);
  flash.classList.remove("animate", "hidden");
  positionEditorLineFlash();
  // Force reflow so animation replays cleanly on repeated jumps
  void flash.offsetWidth;
  flash.classList.add("animate");
  state.editorFlashTimer = setTimeout(() => {
    flash.classList.add("hidden");
    flash.classList.remove("animate");
    state.editorFlashLine = null;
  }, 2250);
}

function jumpToLine(lineNum, { flash = true } = {}) {
  const editor = $("codeEditor");
  const lines = editor.value.split("\n");
  const target = Math.max(1, Math.min(lineNum, lines.length));
  let pos = 0;
  for (let i = 0; i < target - 1; i++) pos += lines[i].length + 1;
  editor.focus();
  editor.setSelectionRange(pos, pos + (lines[target - 1] || "").length);
  const lineTop = EDITOR_PAD_TOP + (target - 1) * EDITOR_LINE_HEIGHT;
  editor.scrollTop = Math.max(0, lineTop - Math.floor(editor.clientHeight * 0.38));
  $("lineGutter").scrollTop = editor.scrollTop;
  if ($("editorHighlight")) {
    $("editorHighlight").scrollTop = editor.scrollTop;
    $("editorHighlight").scrollLeft = editor.scrollLeft;
  }
  updateCursorPos();
  if (flash) flashEditorLine(target);
}

function applyTextPatch(start, end, replacement) {
  const editor = $("codeEditor");
  recordEditorHistory({ force: true, kind: "pre_patch" });
  const val = editor.value;
  editor.value = val.slice(0, start) + replacement + val.slice(end);
  const caret = start + replacement.length;
  editor.setSelectionRange(caret, caret);
  state.dirty = true;
  $("saveStatus").textContent = "未保存";
  recordEditorHistory({ force: true, kind: "patch" });
  updateLineNumbers();
  runAnalyze();
}

/* ---------- Live AST Diagnostics & Auto-Packages ---------- */
let analyzeTimer = null;
function scheduleAnalyze() {
  clearTimeout(analyzeTimer);
  analyzeTimer = setTimeout(runAnalyze, 280);
}

async function runAnalyze() {
  if (!state.currentFile.endsWith(".tex")) {
    state.outline = [];
    renderOutlineTree([]);
    return;
  }
  try {
    const res = await api("POST", "/api/analyze", {
      source: expandFoldsInText($("codeEditor").value),
      project_id: state.currentProject ? state.currentProject.id : null,
    });
    state.analysis = res;
    state.outline = res.outline || [];
    renderOutlineTree(state.outline);
    renderPackagesPanel(res.packages);
    renderDiagnosticsPanel(res.diagnostics, res.summary);
    if (window.HachimitexMathStudio && typeof window.HachimitexMathStudio.scheduleMathIndexRefresh === "function") {
      window.HachimitexMathStudio.scheduleMathIndexRefresh();
    }
    if (window.HachimitexV07 && typeof window.HachimitexV07.updateBeamerToolbar === "function") {
      window.HachimitexV07.updateBeamerToolbar();
    }
  } catch (err) {
    console.error("analyze error:", err);
  }
}

/* ---------- Sidebar Collapse & Paragraph Hierarchy Outline ---------- */
function setSidebarCollapsed(collapsed) {
  document.body.classList.toggle("sidebar-collapsed", collapsed);
  const btn = $("btnToggleSidebar");
  if (btn) {
    btn.dataset.tip = collapsed ? "展开左侧栏|⌘\\" : "收起左侧栏|⌘\\";
    btn.classList.toggle("active", !collapsed);
  }
  try {
    localStorage.setItem("hachimitex_sidebar_collapsed", collapsed ? "1" : "0");
  } catch {}
}

function toggleSidebar() {
  setSidebarCollapsed(!document.body.classList.contains("sidebar-collapsed"));
}

function selectSpanInEditor(start, end, { flash = true } = {}) {
  const editor = $("codeEditor");
  const s = Math.max(0, Math.min(editor.value.length, start));
  const e = Math.max(s, Math.min(editor.value.length, end));
  editor.focus();
  editor.setSelectionRange(s, e);
  const startLine = editor.value.slice(0, s).split("\n").length;
  const lineTop = EDITOR_PAD_TOP + (startLine - 1) * EDITOR_LINE_HEIGHT;
  editor.scrollTop = Math.max(0, lineTop - Math.floor(editor.clientHeight * 0.34));
  $("lineGutter").scrollTop = editor.scrollTop;
  if ($("editorHighlight")) {
    $("editorHighlight").scrollTop = editor.scrollTop;
    $("editorHighlight").scrollLeft = editor.scrollLeft;
  }
  updateCursorPos();
  if (flash) flashEditorLine(startLine);
}

function renderOutlineTree(items) {
  const treeEl = $("outlineTree");
  const badge = $("outlineBadge");
  if (!treeEl) return;

  // Dual Outline Mode: "theorems" displays Theorem / Lemma / Proposition / Definition / Assumption index
  if (state.outlineMode === "theorems") {
    const thms = (state.mathIndex && state.mathIndex.theorems) || [];
    badge.textContent = String(thms.length);
    if (thms.length === 0) {
      treeEl.innerHTML = `<div class="muted-hint">${state.currentFile.endsWith(".tex") ? "暂未检测到 theorem / lemma / proposition / definition 环境" : "打开 .tex 文件以查看定理索引"}</div>`;
      return;
    }
    treeEl.innerHTML = thms
      .map((t, idx) => {
        const otherFile = t.file && t.file !== state.currentFile;
        const loc = otherFile ? `${t.file}:${t.line}` : `L${t.line}`;
        return `
        <div class="outline-item outline-thm-item kind-thm-${escapeHtml(t.kind)}" data-thmidx="${idx}" data-file="${escapeHtml(t.file || state.currentFile)}" data-line="${t.line}" title="${escapeHtml(t.preview || t.title)}">
          <span class="thm-kind-chip thm-${escapeHtml(t.kind)}">${escapeHtml(t.kind_zh || t.kind)}</span>
          <span class="outline-label">${escapeHtml(t.title)}</span>
          <span class="outline-line">${escapeHtml(loc)}</span>
        </div>`;
      })
      .join("");
    treeEl.querySelectorAll(".outline-thm-item").forEach((row) => {
      row.addEventListener("click", async () => {
        const f = row.dataset.file;
        const ln = Number(row.dataset.line || 1);
        if (f && f !== state.currentFile) {
          if (state.dirty) await saveCurrentFile(true);
          await loadFile(f);
        }
        jumpToLine(ln, { flash: true });
      });
    });
    return;
  }

  badge.textContent = String(items.length);

  if (!items || items.length === 0) {
    treeEl.innerHTML = `<div class="muted-hint">${state.currentFile.endsWith(".tex") ? "暂无章节标题（如 \\section / \\subsection）" : "打开 .tex 文件以查看章节大纲"}</div>`;
    return;
  }

  const byId = new Map(items.map((it) => [it.id, it]));
  const hasChildren = new Set();
  items.forEach((it) => {
    if (it.parent_id) hasChildren.add(it.parent_id);
  });

  const isHiddenByFold = (it) => {
    let pid = it.parent_id;
    while (pid) {
      if (state.collapsedOutlineIds.has(pid)) return true;
      const p = byId.get(pid);
      pid = p ? p.parent_id : null;
    }
    return false;
  };

  const iconFor = (kind) => {
    if (kind === "title") return ICONS.title;
    if (kind === "abstract") return ICONS.abstract;
    if (kind === "heading") return "§";
    return "¶";
  };

  const visible = items.filter((it) => !isHiddenByFold(it));
  treeEl.innerHTML = visible
    .map((it) => {
      const indent = Math.min(4, Math.max(0, Number(it.level || 0))) * 11;
      const canFold = hasChildren.has(it.id);
      const isFolded = state.collapsedOutlineIds.has(it.id);
      return `
      <div class="outline-item kind-${escapeHtml(it.kind)}" data-id="${escapeHtml(it.id)}" data-start="${it.start}" data-end="${it.end}" data-line="${it.line}" style="padding-left:${6 + indent}px" title="第 ${it.line} 行 · 单击跳转 · 双击跳至 PDF">
        <span class="outline-fold ${canFold ? (isFolded ? "folded" : "") : "spacer"}" data-fold-id="${escapeHtml(it.id)}">${ICONS.chevron}</span>
        <span class="outline-icon">${iconFor(it.kind)}</span>
        <span class="outline-label">${escapeHtml(it.label)}</span>
        <span class="outline-line">${it.line}</span>
        ${it.kind !== "abstract" ? `<button class="outline-trans-btn" data-id="${escapeHtml(it.id)}" data-tip="选中并翻译此段" aria-label="翻译此段">${ICONS.translate}</button>` : ""}
      </div>`;
    })
    .join("");

  treeEl.querySelectorAll(".outline-fold:not(.spacer)").forEach((foldEl) => {
    foldEl.addEventListener("click", (e) => {
      e.stopPropagation();
      const fid = foldEl.dataset.foldId;
      if (state.collapsedOutlineIds.has(fid)) state.collapsedOutlineIds.delete(fid);
      else state.collapsedOutlineIds.add(fid);
      renderOutlineTree(state.outline);
    });
  });

  treeEl.querySelectorAll(".outline-trans-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const item = byId.get(btn.dataset.id);
      if (!item) return;
      selectSpanInEditor(item.start, item.end, { flash: true });
      translateParagraph({ offset: item.start, line: item.line });
    });
  });

  treeEl.querySelectorAll(".outline-item").forEach((row) => {
    row.addEventListener("click", () => {
      const item = byId.get(row.dataset.id);
      if (!item) return;
      if (item.kind === "paragraph") {
        selectSpanInEditor(item.start, item.end, { flash: true });
      } else {
        jumpToLine(item.line, { flash: true });
      }
    });
    row.addEventListener("dblclick", () => {
      const line = Number(row.dataset.line || 1);
      syncTexToPdf({ lineOverride: line, colOverride: 1 });
    });
  });

  highlightActiveOutlineItem();
}

function highlightActiveOutlineItem() {
  const treeEl = $("outlineTree");
  if (!treeEl || !state.outline || state.outline.length === 0) return;
  const editor = $("codeEditor");
  const pos = editor.selectionStart;
  const { line } = getCursorLineCol();

  // Prefer deepest item containing cursor offset/line
  let activeId = null;
  for (const it of state.outline) {
    if (pos >= it.start && pos <= it.end) {
      activeId = it.id;
    } else if (line >= it.line && line <= it.end_line) {
      activeId = it.id;
    } else if (it.line <= line && (it.kind === "heading" || it.kind === "abstract" || it.kind === "title")) {
      activeId = it.id;
    }
  }

  treeEl.querySelectorAll(".outline-item").forEach((el) => {
    el.classList.toggle("active", el.dataset.id === activeId);
  });
}

function renderPackagesPanel(pkgs) {
  const missing = pkgs.missing || [];
  const declared = pkgs.declared || [];
  const badge = $("pkgBadge");
  if (missing.length > 0) {
    badge.className = "pill-status warn";
    badge.textContent = `${missing.length} 缺失`;
    $("btnInjectPkgs").classList.remove("hidden");
  } else {
    badge.className = "pill-status ok";
    badge.textContent = "完整";
    $("btnInjectPkgs").classList.add("hidden");
  }

  let html = "";
  if (missing.length > 0) {
    html += missing
      .map(
        (m) => `
        <div class="pkg-card missing">
          <div class="pkg-name">+ \\usepackage${m.options ? `[${escapeHtml(m.options)}]` : ""}{${escapeHtml(m.package)}}</div>
          <div class="pkg-reason">${escapeHtml(m.description)} · ${escapeHtml(m.reason)}</div>
        </div>`
      )
      .join("");
  }
  html += `<div class="pkg-card">
    <div style="font-size:11px;color:var(--text-muted)">推荐引擎：<strong style="color:var(--text)">${escapeHtml(pkgs.recommended_engine)}</strong></div>
    <div class="pkg-chips">${
      declared.length
        ? declared.map((p) => `<span class="chip">${escapeHtml(p)}</span>`).join("")
        : '<span class="muted-hint">尚未显式声明宏包</span>'
    }</div>
  </div>`;
  $("pkgPanel").innerHTML = html;
}

function renderDiagnosticsPanel(diags, summary) {
  const total = (summary.errors || 0) + (summary.warnings || 0) + (summary.infos || 0);
  const badge = $("diagCountBadge");
  badge.textContent = String(total);
  badge.className = `pill-count ${summary.errors > 0 ? "err" : summary.warnings > 0 ? "warn" : "ok"}`;

  const fixable = diags.filter((d) => d.fix);
  if (fixable.length > 0) {
    $("fixAllCount").textContent = String(fixable.length);
    $("btnFixAll").dataset.tip = `一键修复 ${fixable.length} 处问题`;
    $("btnFixAll").classList.remove("hidden");
  } else {
    $("btnFixAll").classList.add("hidden");
  }

  if (diags.length === 0) {
    $("tab-diagnostics").innerHTML = `<div class="muted-hint">未检测到语法、格式或宏包依赖问题。</div>`;
    return;
  }

  $("tab-diagnostics").innerHTML = diags
    .map((d, idx) => {
      const mCite = d.code === "FMT004" ? d.message.match(/`([^`]+)`/) : null;
      const missingCiteKey = mCite ? mCite[1] : "";
      return `
      <div class="diag-item ${escapeHtml(d.severity)}" data-line="${d.line}">
        <div class="diag-main">
          <div class="diag-title">
            <span class="diag-meta">${escapeHtml(d.code)} · L${d.line}</span>
            ${escapeHtml(d.message)}
          </div>
          ${d.suggestion ? `<div class="diag-sug">${escapeHtml(d.suggestion)}</div>` : ""}
        </div>
        ${
          d.fix
            ? `<button class="btn btn-xs btn-tinted btn-apply-fix" data-idx="${idx}">${escapeHtml(d.fix.title)}</button>`
            : missingCiteKey
              ? `<button class="btn btn-xs btn-tinted btn-search-missing-cite" data-key="${escapeHtml(missingCiteKey)}">搜索补全</button>`
              : ""
        }
      </div>`;
    })
    .join("");

  $("tab-diagnostics").querySelectorAll(".diag-item").forEach((el) => {
    el.addEventListener("click", (e) => {
      if (e.target.closest(".btn-apply-fix") || e.target.closest(".btn-search-missing-cite")) return;
      jumpToLine(Number(el.dataset.line || 1));
    });
  });
  $("tab-diagnostics").querySelectorAll(".btn-apply-fix").forEach((btn) => {
    btn.addEventListener("click", () => {
      const d = diags[Number(btn.dataset.idx)];
      if (d && d.fix) {
        applyTextPatch(d.fix.start, d.fix.end, d.fix.replacement);
        showToast(`已修复：${d.fix.title}`);
      }
    });
  });
  $("tab-diagnostics").querySelectorAll(".btn-search-missing-cite").forEach((btn) => {
    btn.addEventListener("click", () => {
      const rawKey = btn.dataset.key || "";
      // Turn cite keys like vaswani2017attention into friendly search keywords
      const friendlyQuery = rawKey.replace(/([a-zA-Z])(\d{4})([a-zA-Z])/, "$1 $2 $3").replace(/[_-]+/g, " ");
      openBibSearchModal(friendlyQuery, true);
    });
  });
}

async function applyAllFixes() {
  if (!state.analysis) return;
  // Apply non-overlapping fixes from end of file to start + auto-packages
  const diags = state.analysis.diagnostics || [];
  let text = $("codeEditor").value;
  // First apply non-package fixes sorted descending by start offset
  const nonPkgFixes = diags
    .filter((d) => d.fix && d.code !== "PKG001")
    .map((d) => d.fix)
    .sort((a, b) => b.start - a.start);
  let lastStart = Infinity;
  let applied = 0;
  for (const fx of nonPkgFixes) {
    if (fx.end <= lastStart) {
      text = text.slice(0, fx.start) + fx.replacement + text.slice(fx.end);
      lastStart = fx.start;
      applied++;
    }
  }
  // Then inject any missing packages cleanly via backend AST injector
  const pkgRes = await api("POST", "/api/auto-packages", { source: text });
  if (pkgRes.added && pkgRes.added.length > 0) {
    text = pkgRes.source;
    applied += pkgRes.added.length;
  }
  recordEditorHistory({ force: true, kind: "pre_fixall" });
  $("codeEditor").value = text;
  state.dirty = true;
  $("saveStatus").textContent = "未保存";
  recordEditorHistory({ force: true, kind: "fixall" });
  updateLineNumbers();
  await runAnalyze();
  showToast(`已自动修复 ${applied} 处问题`);
}

/* ---------- Compile & Single-PDF Preview ---------- */
function scheduleAutoCompile() {
  if (!state.autoCompileEnabled || !state.currentProject) return;
  if (!state.currentFile.endsWith(".tex") && !state.currentFile.endsWith(".bib")) return;
  clearTimeout(state.autoCompileTimer);
  state.autoCompileTimer = setTimeout(() => {
    if (!state.autoCompileEnabled || state.compiling || !state.currentProject) return;
    runCompile({ silentAuto: true });
  }, 1500);
}

async function runCompile({ silentAuto = false } = {}) {
  if (state.compiling || !state.currentProject) return;
  clearTimeout(state.autoCompileTimer);
  state.compiling = true;
  state.activeDiffBuild = null;
  const btn = $("btnCompile");
  btn.disabled = true;
  if ($("compileIconPlay")) $("compileIconPlay").classList.add("hidden");
  if ($("compileIconSpin")) $("compileIconSpin").classList.remove("hidden");
  btn.dataset.tip = silentAuto ? "自动编译 PDF 中…" : "正在编译 PDF…";
  $("buildRibbon").className = "build-ribbon";
  $("buildRibbon").innerHTML = `<span>${silentAuto ? "后台静默自动编译中（保留当前阅读位置）…" : "正在编译 LaTeX 与 SyncTeX 索引…"}</span>`;

  try {
    // Auto-save current dirty file before compiling (main_file or subfile/.bib)
    const isMain = state.currentFile === state.currentProject.main_file;
    if (state.dirty) {
      await saveCurrentFile(true);
    }
    let mainSource = expandFoldsInText($("codeEditor").value);
    if (!isMain) {
      const mf = await api(
        "GET",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/file?path=${encodeURIComponent(state.currentProject.main_file)}`
      );
      mainSource = mf.content;
    }

    // Poll live compile / Tectonic package download progress while compiling
    const compileT0 = Date.now();
    clearInterval(state.compileProgressTimer);
    state.compileProgressTimer = setInterval(async () => {
      if (!state.compiling || !state.currentProject) return;
      try {
        const st = await api("GET", `/api/compile-status?project_id=${encodeURIComponent(state.currentProject.id)}`);
        if (!state.compiling || !st || !st.active) return;
        const sec = ((Date.now() - compileT0) / 1000).toFixed(1);
        const msg = st.detail || "正在编译 LaTeX…";
        $("buildRibbon").className = "build-ribbon";
        $("buildRibbon").innerHTML = `<span class="ribbon-main">${escapeHtml(msg)} · ${sec}s</span>`;
      } catch {}
    }, 550);

    const res = await api("POST", "/api/compile", {
      project_id: state.currentProject.id,
      main_file: state.currentProject.main_file,
      source: mainSource,
      engine: $("engineSelect").value,
      auto_packages: $("chkAutoPkg").checked,
      bilingual: false,
      save: isMain,
    });
    clearInterval(state.compileProgressTimer);
    state.lastBuild = res;
    state.buildStamp = Date.now();
    if (isMain) {
      state.dirty = false;
      $("saveStatus").textContent = "已保存";
      const hist = getCurrentHistoryEntry();
      if (hist) hist.savedValue = $("codeEditor").value;
    }
    renderBuildResults(res);

    // Non-blocking background GitHub auto-sync on successful PDF compile!
    if (res.source_build && res.source_build.has_pdf) {
      autoPushAfterCompile(state.currentProject.id);
    }
  } catch (err) {
    clearInterval(state.compileProgressTimer);
    $("buildRibbon").className = "build-ribbon err";
    $("buildRibbon").innerHTML = `<span>❌ 编译请求失败：${escapeHtml(err.message)}</span>`;
    showToast(`编译失败：${err.message}`, 4000);
  } finally {
    clearInterval(state.compileProgressTimer);
    state.compiling = false;
    btn.disabled = false;
    if ($("compileIconPlay")) $("compileIconPlay").classList.remove("hidden");
    if ($("compileIconSpin")) $("compileIconSpin").classList.add("hidden");
    btn.dataset.tip = "编译 PDF|⌘B";
  }
}

function renderBuildResults(res) {
  const src = res.source_build;
  state.lastCompileLog = (src && src.raw_log) || "";
  if (src && src.has_pdf && state.currentProject) {
    state.lastGoodBuild = src;
    state.lastGoodBuildProjectId = state.currentProject.id;
  }

  // 1. Clean Single-Line Build Ribbon (zero duplicate jump hints!)
  const ok = src && src.has_pdf;
  $("buildRibbon").className = `build-ribbon ${ok ? "ok" : "err"}`;
  const parts = [];
  if (src) {
    const statusWord = src.success ? "编译完成" : src.has_pdf ? "有警告" : "编译失败";
    const engineTag = src.engine === "tectonic" ? "Tectonic" : src.engine;
    if (src.error && !src.has_pdf) {
      parts.push(`${statusWord} · ${src.error}`);
    } else {
      const secs = ((src.elapsed_ms || 0) / 1000).toFixed(1);
      parts.push(`${statusWord} · ${engineTag} · ${secs}s`);
    }
    if (src.injected_packages && src.injected_packages.length > 0) {
      parts.push(`补包: ${src.injected_packages.join(", ")}`);
    }
  }
  const needTexGuideBtn = Boolean(src && (src.missing_tex || (!ok && src.engine === "tectonic")));
  const showAutoFixBtn = Boolean(src && (!src.success || !ok));
  $("buildRibbon").innerHTML =
    `<span class="ribbon-main">${escapeHtml(parts.join(" · "))}</span>` +
    `<span class="ribbon-right">` +
    (showAutoFixBtn
      ? `<button id="btnRibbonAutoFix" type="button" class="btn btn-xs btn-primary">自动修报错</button>`
      : `<span id="ribbonSyncTag" class="ribbon-sync-tag hidden"></span>`) +
    (needTexGuideBtn
      ? `<button id="btnRibbonTexGuide" type="button" class="btn btn-xs btn-tinted">TeX 引导</button>`
      : "") +
    `</span>`;
  if ($("btnRibbonAutoFix")) {
    $("btnRibbonAutoFix").addEventListener("click", () => window.HachimitexAgent?.runAutofixLoop?.());
  }
  if ($("btnRibbonTexGuide")) {
    $("btnRibbonTexGuide").addEventListener("click", () => openHelpModal("tex"));
  }
  updateRibbonSyncTag();

  // 2. TeX Log Panel
  renderTexLogPanel(src);

  // 3. Render Single Full-Width PDF & broadcast live update to any pop-out PDF window
  renderPdfPane(src);
  broadcastPdfState();
  if (window.HachimitexAgent && typeof window.HachimitexAgent.refreshContextState === "function") {
    window.HachimitexAgent.refreshContextState();
  }
}

function renderTexLogPanel(src) {
  const diags = [...((src && src.diagnostics) || [])];
  const errCnt = diags.filter((d) => d.severity === "error").length;
  const badge = $("logCountBadge");
  badge.textContent = String(diags.length);
  badge.className = `pill-count ${errCnt > 0 ? "err" : diags.length > 0 ? "warn" : "ok"}`;

  let html = "";
  if (diags.length === 0) {
    html += `<div class="muted-hint">编译日志无报错或严重警告。</div>`;
  } else {
    html += diags
      .map(
        (d) => `
        <div class="diag-item ${escapeHtml(d.severity)}" data-line="${d.line || 1}">
          <div class="diag-main">
            <div class="diag-title">
              <span class="diag-meta">${d.line ? `[L${d.line}]` : "[TeX]"}</span>
              ${escapeHtml(d.friendly_message)}
            </div>
            <div class="diag-sug">${escapeHtml(d.suggestion)}</div>
            <div class="diag-meta" style="margin-top:3px;opacity:0.75">${escapeHtml(d.raw_message)}</div>
          </div>
        </div>`
      )
      .join("");
  }
  if (src && src.raw_log) {
    html += `<details style="margin-top:8px"><summary style="cursor:pointer;color:var(--text-muted);font-size:11.5px;">查看原始 TeX 编译日志</summary><pre class="code-readonly">${escapeHtml(src.raw_log)}</pre></details>`;
  }
  $("tab-texlog").innerHTML = html;
  $("tab-texlog").querySelectorAll(".diag-item").forEach((el) => {
    el.addEventListener("click", () => jumpToLine(Number(el.dataset.line || 1)));
  });

  if (errCnt > 0) switchDrawerTab("texlog");
}

function renderPdfPane(build, opts = {}) {
  const metaEl = $("pdfColMeta");
  const container = $("srcPages");
  const hadRenderedPages = container.querySelectorAll(".pdf-page-wrap").length > 0;
  const prevScrollTop = hadRenderedPages ? container.scrollTop : 0;
  const prevScrollHeight = hadRenderedPages ? container.scrollHeight : 0;
  const prevRatio = prevScrollHeight > 0 ? prevScrollTop / prevScrollHeight : 0;

  let effectiveBuild = build;
  let staleFallback = false;
  if (!effectiveBuild || !effectiveBuild.has_pdf) {
    const canKeepLastGood =
      !opts.isDiff &&
      state.lastGoodBuild &&
      state.lastGoodBuild.has_pdf &&
      state.currentProject &&
      state.lastGoodBuildProjectId === state.currentProject.id;
    if (canKeepLastGood) {
      effectiveBuild = state.lastGoodBuild;
      staleFallback = true;
    } else {
      container.classList.remove("mode-native");
      metaEl.textContent = build ? "编译失败" : "未编译";
      container.innerHTML = `<div class="empty-state">
        <div class="empty-title">未能生成 PDF</div>
        <div class="empty-sub">请展开左下角「编译日志」查看报错详情，或点击「AI 排错」获取修复建议。</div>
      </div>`;
      return;
    }
  }

  const pages = (effectiveBuild.pages && effectiveBuild.pages.pages) || [];
  const stamp = opts.stamp || state.buildStamp || Date.now();
  metaEl.textContent = opts.isDiff
    ? `${pages.length || "?"} 页 · 对比`
    : staleFallback
      ? `${pages.length || "?"} 页 · 上一版`
      : `${pages.length || "?"} 页`;

  const bannerHtml = opts.isDiff
    ? `<div class="pdf-diff-banner">
        <span>审稿对比 PDF（红删蓝增 · ${escapeHtml(opts.diffLabel || "latexdiff")}）</span>
        <div class="pdf-banner-actions">
          <button id="btnRevealDiffPdf" type="button" class="btn btn-xs btn-subtle">导出</button>
          <button id="btnExitDiffPdf" type="button" class="btn btn-xs btn-primary">返回正文</button>
        </div>
      </div>`
    : staleFallback
      ? `<div class="pdf-stale-banner">
          <span>编译出错，已保留上一版 PDF</span>
          <div class="pdf-banner-actions">
            <button id="btnStaleOpenLog" type="button" class="btn btn-xs btn-subtle">日志</button>
            <button id="btnStaleAutoFix" type="button" class="btn btn-xs btn-primary">自动修报错</button>
          </div>
        </div>`
      : "";

  const bindBannerActions = () => {
    if ($("btnStaleOpenLog")) $("btnStaleOpenLog").addEventListener("click", () => switchDrawerTab("texlog"));
    if ($("btnStaleAutoFix")) $("btnStaleAutoFix").addEventListener("click", () => window.HachimitexAgent?.runAutofixLoop?.());
    if ($("btnExitDiffPdf")) {
      $("btnExitDiffPdf").addEventListener("click", () => {
        state.activeDiffBuild = null;
        renderPdfPane(state.lastBuild && state.lastBuild.source_build);
        broadcastPdfState();
      });
    }
    if ($("btnRevealDiffPdf")) {
      $("btnRevealDiffPdf").addEventListener("click", async () => {
        try {
          const res = await api("POST", "/api/export-pdf", { build_id: effectiveBuild.build_id });
          showToast(`已在文件管理器中定位对比 PDF：${res.path}`);
        } catch (err) {
          showToast(`导出失败：${err.message}`, 3500);
        }
      });
    }
  };

  if (state.previewMode === "native") {
    container.classList.add("mode-native");
    container.innerHTML = `${bannerHtml}<iframe class="pdf-iframe" src="/api/build/${encodeURIComponent(effectiveBuild.build_id)}/pdf?v=${stamp}#toolbar=1&view=FitH"></iframe>`;
    bindBannerActions();
    return;
  }

  if (pages.length === 0) {
    container.classList.add("mode-native");
    const reason = (effectiveBuild.pages && effectiveBuild.pages.error) || "本机未找到分页光栅渲染器，已自动回退到原生 PDF 视图";
    container.innerHTML = `
      ${bannerHtml}
      <div class="pdf-fallback-banner">
        <span>高清分页预览暂不可用（${escapeHtml(reason)}），已回退为原生 PDF 视图（不支持双击回源码）。</span>
      </div>
      <iframe class="pdf-iframe" src="/api/build/${encodeURIComponent(effectiveBuild.build_id)}/pdf?v=${stamp}#toolbar=1&view=FitH"></iframe>`;
    bindBannerActions();
    return;
  }

  container.classList.remove("mode-native");
  const widthPct = state.zoom;
  const syncCls = effectiveBuild.has_synctex && !opts.isDiff ? "synctex-ready" : "";
  const pageTitle = effectiveBuild.has_synctex && !opts.isDiff
    ? ` title="${escapeHtml(adaptShortcuts("双击或 ⌘+点击跳回源码 · ⌥+点击自动选中并翻译该段"))}"`
    : "";
  container.innerHTML =
    bannerHtml +
    pages
      .map((p) => {
        const scaleVal = Number(p.scale || 2.0);
        const ptW = Number(p.pt_width || (p.width ? p.width / scaleVal : 612));
        const ptH = Number(p.pt_height || (p.height ? p.height / scaleVal : 792));
        const imgUrl = `/api/build/${encodeURIComponent(effectiveBuild.build_id)}/page/${p.page}.png?v=${stamp}`;
        return `
      <div class="pdf-page-wrap ${syncCls}" style="width:${widthPct}%;aspect-ratio:${ptW} / ${ptH}" data-page="${p.page}" data-pt-width="${ptW}" data-pt-height="${ptH}"${pageTitle}>
        <img class="pdf-page-img" src="${imgUrl}" alt="Page ${p.page}" draggable="false" />
        <span class="pdf-page-num">${p.page} / ${pages.length}</span>
      </div>`;
      })
      .join("");
  bindBannerActions();

  container.querySelectorAll(".pdf-page-wrap").forEach((wrap) => {
    const img = wrap.querySelector(".pdf-page-img");
    if (img) {
      img.addEventListener("error", () => {
        if (wrap.querySelector(".pdf-page-error")) return;
        const errDiv = document.createElement("div");
        errDiv.className = "pdf-page-error";
        errDiv.innerHTML = `<span>第 ${escapeHtml(wrap.dataset.page)} 页图像加载失败</span><button class="btn btn-xs btn-tinted">重试加载</button>`;
        errDiv.querySelector("button").addEventListener("click", (ev) => {
          ev.stopPropagation();
          errDiv.remove();
          img.src = `/api/build/${encodeURIComponent(effectiveBuild.build_id)}/page/${wrap.dataset.page}.png?v=${Date.now()}`;
        });
        wrap.appendChild(errDiv);
      });
    }

    wrap.addEventListener("dblclick", (e) => {
      e.preventDefault();
      if (opts.isDiff) return showToast("当前正在预览审稿对比 PDF，点上方「返回正文 PDF」即可恢复跳转");
      if (!effectiveBuild.has_synctex) {
        showToast(adaptShortcuts("本次编译未生成 SyncTeX 索引，请按 ⌘B 重新编译"));
        return;
      }
      syncPdfToTex(wrap, e.clientX, e.clientY, { translateAfter: false });
    });
    wrap.addEventListener("click", (e) => {
      if (opts.isDiff) return;
      if (e.altKey) {
        e.preventDefault();
        if (!effectiveBuild.has_synctex) {
          showToast(adaptShortcuts("本次编译未生成 SyncTeX 索引，请按 ⌘B 重新编译"));
          return;
        }
        syncPdfToTex(wrap, e.clientX, e.clientY, { translateAfter: true });
      } else if (e.metaKey || e.ctrlKey) {
        e.preventDefault();
        if (!effectiveBuild.has_synctex) {
          showToast(adaptShortcuts("本次编译未生成 SyncTeX 索引，请按 ⌘B 重新编译"));
          return;
        }
        syncPdfToTex(wrap, e.clientX, e.clientY, { translateAfter: false });
      }
    });
  });

  // Preserve exact PDF reading scroll position across recompiles (never jump back to Page 1!)
  if (hadRenderedPages && prevScrollTop > 4 && !opts.resetScroll) {
    requestAnimationFrame(() => {
      const maxScroll = Math.max(0, container.scrollHeight - container.clientHeight);
      if (maxScroll > 0) {
        const nextTop = prevScrollTop <= maxScroll ? prevScrollTop : Math.round(prevRatio * container.scrollHeight);
        container.scrollTop = Math.min(maxScroll, Math.max(0, nextTop));
      }
    });
  }
  if (window.HachimitexMathStudio && typeof window.HachimitexMathStudio.onPdfRendered === "function") {
    window.HachimitexMathStudio.onPdfRendered(effectiveBuild);
  }
}

function updateZoom(delta) {
  state.zoom = Math.max(50, Math.min(200, state.zoom + delta));
  $("zoomLabel").textContent = `${state.zoom}%`;
  document.querySelectorAll(".pdf-page-wrap").forEach((el) => {
    el.style.width = `${state.zoom}%`;
  });
}

function switchPreviewMode(mode) {
  state.previewMode = mode;
  document.querySelectorAll("#previewModeGroup .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === mode);
  });
  if (state.lastBuild) {
    renderPdfPane(state.lastBuild.source_build);
  } else if (!state.compiling && state.currentProject) {
    runCompile();
  }
}

/* ---------- SyncTeX Bidirectional Jumps & On-Demand Paragraph Translation ---------- */
function showPdfClickRipple(pageWrap, nx, ny, kind = "jump") {
  const ripple = document.createElement("div");
  ripple.className = `synctex-ripple ${kind === "translate" ? "translate" : ""}`;
  ripple.style.left = `${(nx * 100).toFixed(2)}%`;
  ripple.style.top = `${(ny * 100).toFixed(2)}%`;
  pageWrap.appendChild(ripple);
  setTimeout(() => ripple.remove(), 700);
}

function highlightPdfSyncResult(syncRes) {
  if (!syncRes || !syncRes.ok) return false;
  const container = $("srcPages");
  if (!container) return false;

  container.querySelectorAll(".synctex-overlay").forEach((el) => el.remove());

  const pageWrap = container.querySelector(`.pdf-page-wrap[data-page="${syncRes.page}"]`);
  if (!pageWrap) return false;

  const boxes = syncRes.boxes || [];
  if (boxes.length === 0) return false;

  const overlay = document.createElement("div");
  overlay.className = "synctex-overlay";
  boxes.forEach((b) => {
    const boxEl = document.createElement("div");
    boxEl.className = "synctex-box";
    boxEl.style.left = `${b.left_pct}%`;
    boxEl.style.top = `${b.top_pct}%`;
    boxEl.style.width = `${b.width_pct}%`;
    boxEl.style.height = `${b.height_pct}%`;
    overlay.appendChild(boxEl);
  });
  pageWrap.appendChild(overlay);
  setTimeout(() => overlay.remove(), 3100);

  const first = boxes[0];
  const scrollToBox = () => {
    const pageRect = pageWrap.getBoundingClientRect();
    const contRect = container.getBoundingClientRect();
    if (!pageRect.height) return;
    const pageTopInScroll = container.scrollTop + (pageRect.top - contRect.top);
    const boxCenterY = pageTopInScroll + ((first.top_pct + first.height_pct * 0.5) / 100) * pageRect.height;
    const desiredTop = Math.max(0, boxCenterY - (contRect.height || container.clientHeight) * 0.35);
    container.scrollTo({ top: desiredTop, behavior: "smooth" });
  };
  // Use rAF so freshly rendered page-wrap (e.g. right after switching from native mode) has flushed layout
  requestAnimationFrame(() => {
    scrollToBox();
    const img = pageWrap.querySelector(".pdf-page-img");
    if (img && !img.complete) {
      img.addEventListener("load", scrollToBox, { once: true });
    }
  });
  return true;
}

async function syncTexToPdf({ lineOverride = null, colOverride = null } = {}) {
  const srcBuild = state.lastBuild && state.lastBuild.source_build;
  if (!srcBuild || !srcBuild.has_pdf) {
    showToast(adaptShortcuts("请先编译一次 PDF（⌘B）后再使用跳转功能"));
    return;
  }
  if (!srcBuild.has_synctex) {
    showToast(adaptShortcuts("本次编译未生成 SyncTeX 索引，请按 ⌘B 重新编译"));
    return;
  }

  if (state.previewMode === "native") {
    switchPreviewMode("rendered");
  }

  const cursor = getCursorLineCol();
  const line = lineOverride !== null ? lineOverride : cursor.line;
  const col = colOverride !== null ? colOverride : cursor.col;

  try {
    const res = await api("POST", "/api/synctex/forward", {
      src_build_id: srcBuild.build_id,
      file: state.currentFile,
      line,
      col,
    });
    if (!res.ok || !res.source || !res.source.ok) {
      showToast(res.error || "该行在 PDF 中无对应排版位置");
      return;
    }

    if (highlightPdfSyncResult(res.source)) {
      broadcastForwardSync(res.source);
      const dirtyHint = state.dirty ? "（源码有未编译改动）" : "";
      showToast(`第 ${line} 行 → 第 ${res.source.page} 页${dirtyHint}`, 2000);
    } else {
      broadcastForwardSync(res.source);
      const pages = (srcBuild.pages && srcBuild.pages.pages) || [];
      if (pages.length === 0) {
        showToast("当前未生成高清分页图像，无法在 PDF 中高亮定位（请检查 PDF 渲染器）", 3600);
      } else {
        showToast(`未找到第 ${res.source.page} 页渲染视图，请按 ⌘B 重新编译`, 3200);
      }
    }
  } catch (err) {
    showToast(`TeX → PDF 跳转失败：${err.message}`, 3500);
  }
}

async function syncPdfToTex(pageWrap, clientX, clientY, { translateAfter = false } = {}) {
  const build = state.lastBuild && state.lastBuild.source_build;
  if (!build || !build.has_pdf) return;

  const img = pageWrap.querySelector(".pdf-page-img") || pageWrap;
  const rect = img.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return;

  const nx = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
  const ny = Math.max(0, Math.min(1, (clientY - rect.top) / rect.height));
  showPdfClickRipple(pageWrap, nx, ny, translateAfter ? "translate" : "jump");

  const pageNum = Number(pageWrap.dataset.page || 1);
  const ptW = Number(pageWrap.dataset.ptWidth || 612);
  const ptH = Number(pageWrap.dataset.ptHeight || 792);
  const xPt = nx * ptW;
  const yPt = ny * ptH;

  try {
    const res = await api("POST", "/api/synctex/inverse", {
      build_id: build.build_id,
      page: pageNum,
      x: xPt,
      y: yPt,
    });
    if (!res.ok) {
      showToast(res.error || "未能定位到对应的 TeX 源码行", 3000);
      return;
    }

    if (res.file && res.file !== state.currentFile) {
      const targetExists = state.files.some((f) => f.path === res.file && f.editable);
      if (targetExists) {
        if (state.dirty) await saveCurrentFile(true);
        await loadFile(res.file);
      }
    }

    if (translateAfter) {
      await translateParagraph({ line: res.line, useSelection: false });
    } else {
      jumpToLine(res.line, { flash: true });
      const dirtyHint = state.dirty ? "（源码有未编译改动）" : "";
      showToast(`已定位到 ${res.file} 第 ${res.line} 行${dirtyHint}`, 2000);
    }
  } catch (err) {
    showToast(`PDF → TeX 定位失败：${err.message}`, 3500);
  }
}

/* ---------- On-Demand AST-Protected Paragraph Translation ---------- */
function closeParaTransCard() {
  $("paraTransCard").classList.add("hidden");
}

async function translateParagraph({
  offset = null,
  line = null,
  useSelection = true,
  targetLangOverride = null,
  forceRefresh = false,
} = {}) {
  if (!state.currentFile.endsWith(".tex")) {
    showToast("请先打开一个 .tex 文件后再翻译段落");
    return;
  }
  if (state.translatingPara) return;
  state.translatingPara = true;

  const editor = $("codeEditor");
  const card = $("paraTransCard");
  card.classList.remove("hidden");
  $("paraTransBadges").innerHTML = `<span class="badge badge-muted">识别段落中…</span>`;
  $("paraTransNote").classList.add("hidden");
  $("paraTransResult").textContent = "正在保护数学公式与引用并翻译当前段落…";

  const hasExplicitSelection = useSelection && editor.selectionStart !== editor.selectionEnd;
  const payload = {
    source: editor.value,
    target_lang: targetLangOverride || $("paraTransLang").value || $("targetLangSelect").value || "auto",
    force_refresh: forceRefresh,
  };

  if (hasExplicitSelection && offset === null && line === null) {
    payload.sel_start = editor.selectionStart;
    payload.sel_end = editor.selectionEnd;
  } else {
    if (offset !== null) payload.offset = offset;
    else if (line === null) payload.offset = editor.selectionStart;
    if (line !== null) payload.line = line;
  }

  try {
    const res = await api("POST", "/api/translate/paragraph", payload);
    if (!res.ok) {
      closeParaTransCard();
      showToast(res.error || "当前位置未识别到可翻译段落", 3000);
      return;
    }

    // Automatically highlight/select the exact paragraph in the editor!
    selectSpanInEditor(res.start, res.end, { flash: true });

    state.lastParaTranslation = {
      ...res,
      file: state.currentFile,
      ts: Date.now(),
    };
    renderParaTransCard(state.lastParaTranslation);

    // Record in session history (deduplicate by same start_line + source)
    state.paraTransHistory = [
      state.lastParaTranslation,
      ...state.paraTransHistory.filter((h) => !(h.file === state.currentFile && h.source === res.source && h.tgt_lang === res.tgt_lang)),
    ].slice(0, 30);
    renderParaTransHistory();
  } catch (err) {
    $("paraTransResult").textContent = `❌ 段落翻译失败：${err.message}`;
    showToast(`翻译失败：${err.message}`, 3500);
  } finally {
    state.translatingPara = false;
  }
}

function renderTexRichText(text) {
  if (window.HachimitexMath && typeof window.HachimitexMath.renderLatexProse === "function") {
    return window.HachimitexMath.renderLatexProse(text);
  }
  return escapeHtml(text);
}

function renderParaTransCard(item) {
  const lineTag = item.start_line === item.end_line ? `L${item.start_line}` : `L${item.start_line}–${item.end_line}`;
  const langTag = `${item.src_lang.toUpperCase()} → ${item.tgt_lang.toUpperCase()}`;
  const cacheTag = item.cached ? "缓存命中" : item.mode;
  $("paraTransBadges").innerHTML = `
    <span class="badge badge-muted">${escapeHtml(lineTag)}</span>
    <span class="badge badge-ok">${escapeHtml(langTag)}</span>
    <span class="badge badge-muted">已保护 ${item.placeholders_protected} 处公式/引用</span>
    <span class="badge badge-muted">${escapeHtml(cacheTag)} · ${item.elapsed_ms}ms</span>
  `;

  const noteEl = $("paraTransNote");
  if (item.error_note) {
    noteEl.textContent = item.error_note;
    noteEl.classList.remove("hidden");
  } else {
    noteEl.classList.add("hidden");
  }

  const resEl = $("paraTransResult");
  const origEl = $("paraTransOrig");
  const renderMath = state.paraTransRenderMath !== false;
  resEl.classList.toggle("is-raw", !renderMath);
  origEl.classList.toggle("is-raw", !renderMath);
  if (renderMath) {
    resEl.innerHTML = renderTexRichText(item.translated);
    origEl.innerHTML = renderTexRichText(item.source);
  } else {
    resEl.textContent = item.translated;
    origEl.textContent = item.source;
  }
  const toggleBtn = $("btnToggleParaMath");
  if (toggleBtn) {
    toggleBtn.textContent = renderMath ? "公式" : "源码";
    toggleBtn.className = `btn btn-xs ${renderMath ? "btn-tinted" : "btn-subtle"}`;
  }
}

function renderParaTransHistory() {
  const badge = $("transHistBadge");
  const panel = $("tab-translations");
  const list = state.paraTransHistory || [];
  badge.textContent = String(list.length);
  badge.className = `pill-count ${list.length > 0 ? "ok" : ""}`;

  if (list.length === 0) {
    panel.innerHTML = `<div class="muted-hint">按住 <code>⌥+点击</code> 编辑器或 PDF 中的任意段落（或按 <code>⌥T</code>），即可自动选中该段并记录译文。</div>`;
    return;
  }

  panel.innerHTML = list
    .map(
      (h, idx) => `
      <div class="seg-row" data-idx="${idx}">
        <div class="seg-head">
          <span class="badge badge-muted">${escapeHtml(h.file)} · L${h.start_line}</span>
          <span class="badge badge-ok">${escapeHtml(h.src_lang.toUpperCase())} → ${escapeHtml(h.tgt_lang.toUpperCase())}</span>
          <span>保护 ${h.placeholders_protected} 处公式/引用</span>
          <span>${h.cached ? "缓存" : escapeHtml(h.mode)}</span>
        </div>
        <div class="seg-text">${renderTexRichText(h.source)}</div>
        <div class="seg-text tgt">${renderTexRichText(h.translated)}</div>
      </div>`
    )
    .join("");

  panel.querySelectorAll(".seg-row").forEach((el) => {
    el.addEventListener("click", () => {
      const h = list[Number(el.dataset.idx)];
      if (!h) return;
      if (h.file === state.currentFile) {
        selectSpanInEditor(h.start, h.end, { flash: true });
      }
      state.lastParaTranslation = h;
      $("paraTransCard").classList.remove("hidden");
      renderParaTransCard(h);
    });
  });
}

/* ---------- Paper Search & Auto-BibTeX ---------- */
function switchBibModalTab(tabName) {
  document.querySelectorAll("#bibModalTabs .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.bibtab === tabName);
  });
  $("bibTab-search").classList.toggle("hidden", tabName !== "search");
  $("bibTab-library").classList.toggle("hidden", tabName !== "library");
  if ($("bibTab-zotero")) $("bibTab-zotero").classList.toggle("hidden", tabName !== "zotero");
  if (tabName === "zotero" && window.HachimitexPro && typeof window.HachimitexPro.onOpenZoteroTab === "function") {
    window.HachimitexPro.onOpenZoteroTab();
  }
}

async function refreshProjectBibInfo() {
  if (!state.currentProject) return null;
  const info = await api("GET", `/api/projects/${encodeURIComponent(state.currentProject.id)}/bib`);
  state.bibInfo = info;
  $("bibLibCount").textContent = String((info.entries || []).length);
  const files = info.bib_files && info.bib_files.length ? info.bib_files : ["refs.bib"];
  $("bibTargetFile").innerHTML = files
    .map((f) => `<option value="${escapeHtml(f)}">${escapeHtml(f)}</option>`)
    .join("");
  if (info.default_bib) $("bibTargetFile").value = info.default_bib;
  renderBibLibraryList();
  return info;
}

async function openBibSearchModal(prefillQuery = "", autoSearch = false) {
  if (!state.currentProject) {
    showToast("请先打开或新建一个 LaTeX 项目");
    return;
  }
  switchBibModalTab("search");
  openModal("modalBibSearch");
  await refreshProjectBibInfo();

  const editor = $("codeEditor");
  let initial = prefillQuery;
  if (!initial && editor.selectionStart !== editor.selectionEnd) {
    const sel = editor.value.slice(editor.selectionStart, editor.selectionEnd).trim();
    if (sel.length >= 3 && sel.length <= 200 && !sel.includes("\n")) {
      initial = sel;
    }
  }
  if (initial) {
    $("bibSearchInput").value = initial;
  }
  $("bibSearchInput").focus();
  $("bibSearchInput").select();
  if (autoSearch && $("bibSearchInput").value.trim()) {
    await runBibSearch();
  }
}

async function runBibSearch() {
  const query = $("bibSearchInput").value.trim();
  if (!query) {
    showToast("请输入论文标题、关键词、DOI 或 arXiv ID");
    return;
  }
  if (state.bibSearching) return;
  state.bibSearching = true;
  const btn = $("btnRunBibSearch");
  btn.disabled = true;
  btn.textContent = "检索中...";
  $("bibSearchStatus").textContent = "⏳ 正在并行检索 DBLP / Crossref / arXiv / Semantic Scholar...";
  $("bibResultsList").innerHTML = `<div class="muted-hint">正在搜索学术数据库，请稍候...</div>`;

  try {
    const res = await api("POST", "/api/bib/search", {
      query,
      source: $("bibSourceSelect").value,
      limit: 12,
      project_id: state.currentProject ? state.currentProject.id : "",
    });
    state.bibSearchResults = res.results || [];
    const kindLabel = res.kind === "doi" ? "识别为 DOI" : res.kind === "arxiv" ? "识别为 arXiv ID" : "关键词聚合检索";
    const errEntries = Object.entries(res.source_errors || {});
    const errNote = errEntries.length > 0 ? `（部分源暂不可用：${errEntries.map(([k]) => k).join(", ")}）` : "";
    $("bibSearchStatus").textContent = `${kindLabel} · 找到 ${state.bibSearchResults.length} 篇候选论文${errNote}`;
    renderBibSearchResults();
  } catch (err) {
    $("bibSearchStatus").textContent = `❌ 检索失败：${err.message}`;
    $("bibResultsList").innerHTML = `<div class="muted-hint">未能连接到学术数据库，请检查网络连接后重试。</div>`;
  } finally {
    state.bibSearching = false;
    btn.disabled = false;
    btn.textContent = "搜索";
  }
}

function renderBibSearchResults() {
  const listEl = $("bibResultsList");
  const results = state.bibSearchResults || [];
  if (results.length === 0) {
    listEl.innerHTML = `<div class="muted-hint">未检索到匹配论文，试试缩短关键词或直接粘贴论文 DOI / arXiv 编号。</div>`;
    return;
  }

  const existingEntries = (state.bibInfo && state.bibInfo.entries) || [];
  const existingDois = new Set(existingEntries.map((e) => (e.doi || "").toLowerCase()).filter(Boolean));
  const existingKeys = new Set(existingEntries.map((e) => e.key));

  listEl.innerHTML = results
    .map((p, idx) => {
      const authors = p.authors || [];
      const authorText =
        authors.length > 6 ? `${authors.slice(0, 6).join("; ")} et al.` : authors.join("; ") || "未知作者";
      const alreadyByDoi = p.doi && existingDois.has(p.doi.toLowerCase());
      const alreadyByKey = existingKeys.has(p.cite_key);
      const already = alreadyByDoi || alreadyByKey;
      const safeTitle = p.url
        ? `<a href="${escapeHtml(p.url)}" target="_blank" rel="noopener">${escapeHtml(p.title)}</a>`
        : escapeHtml(p.title);
      return `
      <div class="bib-card" data-idx="${idx}">
        <div class="bib-card-head">
          <div class="bib-title">${safeTitle}</div>
          <span class="bib-key-tag">@${escapeHtml(p.cite_key)}</span>
        </div>
        <div class="bib-authors">${escapeHtml(authorText)}</div>
        <div class="bib-meta-row">
          ${p.year ? `<span class="bib-pill">${escapeHtml(p.year)}</span>` : ""}
          ${p.venue ? `<span class="bib-pill venue">${escapeHtml(p.venue)}</span>` : ""}
          ${p.citation_count != null ? `<span class="bib-pill cites">引用 ${p.citation_count}</span>` : ""}
          ${p.doi ? `<span class="bib-pill">DOI: ${escapeHtml(p.doi)}</span>` : ""}
          ${p.arxiv_id ? `<span class="bib-pill">arXiv:${escapeHtml(p.arxiv_id)}</span>` : ""}
          ${(p.sources || []).map((s) => `<span class="bib-pill">${escapeHtml(s)}</span>`).join("")}
          ${already ? `<span class="bib-pill exists">✓ 已在项目文献库</span>` : ""}
        </div>
        <details class="bib-preview-wrap">
          <summary>预览 / 编辑 BibTeX 条目</summary>
          <textarea class="bib-preview-editor" data-idx="${idx}" spellcheck="false">${escapeHtml(p.bibtex)}</textarea>
        </details>
        <div class="bib-actions">
          <div class="bib-actions-left">
            <button class="btn btn-xs btn-primary btn-bib-add-cite" data-idx="${idx}">
              ${already ? "直接插入 \\cite{}" : "加入 .bib 并引用"}
            </button>
            <button class="btn btn-xs btn-subtle btn-bib-add-only" data-idx="${idx}">仅加入 .bib</button>
          </div>
          <div class="bib-actions-right">
            <button class="btn btn-xs btn-plain btn-bib-copy" data-idx="${idx}">复制 BibTeX</button>
          </div>
        </div>
      </div>`;
    })
    .join("");

  listEl.querySelectorAll(".btn-bib-add-cite").forEach((btn) => {
    btn.addEventListener("click", () => handleAddBibResult(Number(btn.dataset.idx), $("chkInsertCite").checked));
  });
  listEl.querySelectorAll(".btn-bib-add-only").forEach((btn) => {
    btn.addEventListener("click", () => handleAddBibResult(Number(btn.dataset.idx), false));
  });
  listEl.querySelectorAll(".btn-bib-copy").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const idx = Number(btn.dataset.idx);
      const ta = listEl.querySelector(`.bib-preview-editor[data-idx="${idx}"]`);
      const text = ta ? ta.value : (results[idx] && results[idx].bibtex) || "";
      try {
        await navigator.clipboard.writeText(text);
        showToast("已复制 BibTeX 到剪贴板");
      } catch {
        showToast("复制失败，请展开预览手动复制");
      }
    });
  });
}

function insertCiteAtCursor(citeKey) {
  if (!state.currentFile.endsWith(".tex")) {
    showToast(`已添加到 .bib（当前编辑的是 ${state.currentFile}，切换回 .tex 后可直接插入 \\cite{${citeKey}}）`, 3500);
    return;
  }
  const editor = $("codeEditor");
  const val = editor.value;
  const start = editor.selectionStart;
  const end = editor.selectionEnd;

  // Detect if cursor sits inside an existing \cite{...} (e.g. \cite{foo|})
  const before = val.slice(Math.max(0, start - 120), start);
  const after = val.slice(end, Math.min(val.length, end + 60));
  const insideCite = /\\(?:cite[a-zA-Z]*|parencite|textcite|autocite)(?:\[[^\]]*\])*\{[^{}]*$/.test(before) && /^[^{}]*\}/.test(after);

  let snippet;
  if (insideCite) {
    const trimmedBefore = before.trimEnd();
    const needsComma = !trimmedBefore.endsWith("{") && !trimmedBefore.endsWith(",");
    snippet = `${needsComma ? ", " : ""}${citeKey}`;
  } else {
    const prevChar = start > 0 ? val[start - 1] : "";
    const needsTilde = prevChar && !/[\s~(\[{]/.test(prevChar);
    snippet = `${needsTilde ? "~" : ""}\\cite{${citeKey}}`;
  }

  recordEditorHistory({ force: true, kind: "pre_cite" });
  editor.value = val.slice(0, start) + snippet + val.slice(end);
  const newPos = start + snippet.length;
  editor.focus();
  editor.setSelectionRange(newPos, newPos);
  state.dirty = true;
  $("saveStatus").textContent = "未保存";
  recordEditorHistory({ force: true, kind: "cite" });
  updateLineNumbers();
  updateCursorPos();
}

async function handleAddBibResult(idx, shouldInsertCite) {
  const rec = state.bibSearchResults[idx];
  if (!rec || !state.currentProject) return;

  const ta = $("bibResultsList").querySelector(`.bib-preview-editor[data-idx="${idx}"]`);
  const bibtexText = (ta ? ta.value : rec.bibtex).trim();
  const targetBib = $("bibTargetFile").value || "refs.bib";
  const wireBib = $("chkWireBib").checked;
  const isMainOpen = state.currentFile === state.currentProject.main_file;

  try {
    const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/bib/add`, {
      bibtex: bibtexText,
      bib_file: targetBib,
      title: rec.title || "",
      doi: rec.doi || "",
      wire_bibliography: wireBib,
      main_source: isMainOpen ? $("codeEditor").value : null,
    });

    // Refresh sidebar files if a new .bib file was created
    if (res.files) {
      state.files = res.files;
      renderFileList();
    }
    if (res.bib_info) {
      state.bibInfo = res.bib_info;
      $("bibLibCount").textContent = String((res.bib_info.entries || []).length);
      renderBibLibraryList();
    }

    // If main.tex is open and \bibliography was auto-wired, update editor cleanly while preserving caret
    if (res.updated_main_source && isMainOpen) {
      const ed = $("codeEditor");
      recordEditorHistory({ force: true, kind: "pre_wirebib" });
      const oldStart = ed.selectionStart;
      const oldEnd = ed.selectionEnd;
      ed.value = res.updated_main_source;
      ed.setSelectionRange(oldStart, oldEnd);
      state.dirty = true;
      $("saveStatus").textContent = "未保存";
      recordEditorHistory({ force: true, kind: "wirebib" });
      updateLineNumbers();
    } else if (state.currentFile === res.bib_file) {
      // User currently viewing that .bib file -> reload it immediately
      await loadFile(res.bib_file);
    }

    if (shouldInsertCite) {
      insertCiteAtCursor(res.cite_key);
      closeModal("modalBibSearch");
    } else {
      renderBibSearchResults();
    }

    if (state.currentFile.endsWith(".tex")) {
      await runAnalyze();
    }

    const wiredMsg = res.bibliography_wired ? `（已自动补全 \\bibliography{${res.bib_file.replace(/\.bib$/, "")}}）` : "";
    const citeMsg = shouldInsertCite && state.currentFile.endsWith(".tex") ? ` 并插入 \\cite{${res.cite_key}}` : "";
    showToast(`✅ ${res.message}${citeMsg}${wiredMsg}`, 3400);
  } catch (err) {
    showToast(`添加 BibTeX 失败：${err.message}`, 4000);
  }
}

function renderBibLibraryList() {
  const listEl = $("bibLibraryList");
  const allEntries = (state.bibInfo && state.bibInfo.entries) || [];
  const filter = ($("bibLibFilter") ? $("bibLibFilter").value : "").trim().toLowerCase();
  const filtered = filter
    ? allEntries.filter((e) =>
        `${e.key} ${e.title} ${e.author} ${e.year} ${e.venue}`.toLowerCase().includes(filter)
      )
    : allEntries;

  if (filtered.length === 0) {
    listEl.innerHTML = `<div class="muted-hint">${allEntries.length === 0 ? "当前项目暂无 BibTeX 条目，切换到「在线搜索」添加第一篇参考文献吧！" : "没有匹配该筛选条件的文献。"}</div>`;
    return;
  }

  listEl.innerHTML = filtered
    .map(
      (e) => `
      <div class="bib-card">
        <div class="bib-card-head">
          <div class="bib-title">${escapeHtml(e.title || e.key)}</div>
          <span class="bib-key-tag">@${escapeHtml(e.key)}</span>
        </div>
        <div class="bib-authors">${escapeHtml(e.author || "—")}</div>
        <div class="bib-actions">
          <div class="bib-meta-row">
            ${e.year ? `<span class="bib-pill">${escapeHtml(e.year)}</span>` : ""}
            ${e.venue ? `<span class="bib-pill venue">${escapeHtml(e.venue)}</span>` : ""}
            <span class="bib-pill">${escapeHtml(e.bib_file || "refs.bib")}</span>
          </div>
          <button class="btn btn-xs btn-primary btn-lib-cite" data-key="${escapeHtml(e.key)}">插入 \\cite{${escapeHtml(e.key)}}</button>
        </div>
      </div>`
    )
    .join("");

  listEl.querySelectorAll(".btn-lib-cite").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const k = btn.dataset.key;
      insertCiteAtCursor(k);
      closeModal("modalBibSearch");
      if (state.currentFile.endsWith(".tex")) await runAnalyze();
      showToast(`已插入 \\cite{${k}}`);
    });
  });
}

/* ---------- AI Actions (Polish & Deep Error Diagnosis) ---------- */
async function runAiPolish() {
  const editor = $("codeEditor");
  const start = editor.selectionStart;
  const end = editor.selectionEnd;
  if (start === end) {
    showToast("请先在编辑器中鼠标选中一段需要润色的正文");
    return;
  }
  const selected = editor.value.slice(start, end);
  showToast("正在调用 AI 学术润色...");
  try {
    const res = await api("POST", "/api/ai/polish", {
      text: selected,
      instruction: "学术论文润色：提升表达专业度与简洁性，绝对保留 LaTeX 公式与引用命令",
    });
    state.pendingAiReplacement = { start, end, replacement: res.revised };
    $("aiModalTitle").textContent = `AI 学术润色结果 (${res.mode})`;
    $("aiModalBody").innerHTML = `
      <div class="info-box" style="margin-top:0;margin-bottom:10px;">💡 ${escapeHtml(res.explanation)}</div>
      <div class="diff-grid">
        <div><div class="section-header">原文</div><div class="diff-box">${escapeHtml(res.original)}</div></div>
        <div><div class="section-header">润色后</div><div class="diff-box revised">${escapeHtml(res.revised)}</div></div>
      </div>`;
    $("btnApplyAi").classList.remove("hidden");
    openModal("modalAiResult");
  } catch (err) {
    showToast(`AI 润色失败：${err.message}`, 4000);
  }
}

async function runAiDiagnose() {
  const srcBuild = state.lastBuild && state.lastBuild.source_build;
  const firstErr =
    (srcBuild && (srcBuild.diagnostics || []).find((d) => d.severity === "error")) ||
    (state.analysis && (state.analysis.diagnostics || []).find((d) => d.severity === "error"));
  const logText = (srcBuild && srcBuild.raw_log) || (firstErr ? firstErr.message : "无明显报错");
  const lineHint = firstErr ? firstErr.line : null;

  showToast("正在分析报错与源码上下文...");
  try {
    const res = await api("POST", "/api/ai/diagnose", {
      source: $("codeEditor").value,
      log: logText,
      line: lineHint,
    });
    state.pendingAiReplacement = null;
    $("aiModalTitle").textContent = `AI 编译排错诊断 (${res.mode})`;
    $("aiModalBody").innerHTML = `
      <div class="diag-item error" style="cursor:default;"><div class="diag-main"><div class="diag-title">${escapeHtml(res.summary)}</div></div></div>
      <div class="section-header" style="margin-top:12px;">根因分析</div>
      <div class="diff-box">${escapeHtml(res.cause)}</div>
      <div class="section-header" style="margin-top:12px;">建议修改步骤</div>
      <div class="diff-box revised">${escapeHtml(res.fix_steps)}</div>`;
    $("btnApplyAi").classList.add("hidden");
    openModal("modalAiResult");
  } catch (err) {
    showToast(`AI 诊断失败：${err.message}`, 4000);
  }
}

/* ---------- GitHub Auth (One-Click Browser OAuth + PKCE), Auto-Create Repo & Cloud Library ---------- */
function stopGhWebPolling(notifyServer = false) {
  if (state.ghWebPollTimer) {
    clearTimeout(state.ghWebPollTimer);
    state.ghWebPollTimer = null;
  }
  const prevState = state.ghWebOAuthState;
  state.ghWebOAuthState = "";
  state.ghWebAuthorizeUrl = "";
  if ($("ghWebWaitBox")) $("ghWebWaitBox").classList.add("hidden");
  if (notifyServer && prevState) {
    api("POST", "/api/github/oauth/web/cancel", { state: prevState }).catch(() => {});
  }
}

function updateRibbonSyncTag() {
  const tag = $("ribbonSyncTag");
  if (!tag) return;
  const st = state.currentGitStatus;
  if (state.autoSyncing) {
    tag.textContent = "同步中…";
    tag.className = "ribbon-sync-tag syncing";
    return;
  }
  if (st && st.is_repo && st.remote_url) {
    if (st.dirty_count > 0) {
      tag.textContent = `待同步 (${st.dirty_count})`;
      tag.className = "ribbon-sync-tag pending";
    } else {
      tag.textContent = "✓ 已同步";
      tag.className = "ribbon-sync-tag";
    }
    return;
  }
  tag.textContent = "";
  tag.className = "ribbon-sync-tag hidden";
}

function updateTopbarSyncIndicator() {
  const gh = state.github;
  const st = state.currentGitStatus;
  const dot = $("syncDot");
  const btn = $("btnCloudSync");
  const lbl = $("syncStateLabel");
  if (!dot || !btn) return;

  btn.classList.remove("has-state", "state-synced", "state-pending", "state-syncing");
  if (lbl) lbl.classList.add("hidden");

  if (state.autoSyncing) {
    dot.className = "status-dot dot-badge dot-syncing";
    btn.classList.add("has-state", "state-syncing");
    if (lbl) {
      lbl.textContent = "同步中";
      lbl.classList.remove("hidden");
    }
    btn.dataset.tip = "正在自动同步…";
    updateRibbonSyncTag();
    return;
  }

  if (gh && gh.logged_in) {
    if (st && st.is_repo && st.remote_url) {
      const dirty = st.dirty_count > 0;
      dot.className = `status-dot dot-badge ${dirty ? "dot-amber" : "dot-ok"}`;
      btn.classList.add("has-state", dirty ? "state-pending" : "state-synced");
      if (lbl) {
        lbl.textContent = dirty ? "待同步" : "已同步";
        lbl.classList.remove("hidden");
      }
      btn.dataset.tip = `@${gh.login} · ${dirty ? `${st.dirty_count} 处待同步` : "已同步"}`;
    } else {
      dot.className = "status-dot dot-badge dot-ok";
      btn.dataset.tip = `@${gh.login} · 点击加入同步`;
    }
    updateRibbonSyncTag();
    return;
  }

  if (st && st.is_repo && st.remote_url) {
    const dirty = st.dirty_count > 0;
    dot.className = `status-dot dot-badge ${dirty ? "dot-amber" : "dot-ok"}`;
    btn.classList.add("has-state", dirty ? "state-pending" : "state-synced");
    if (lbl) {
      lbl.textContent = dirty ? "待同步" : "已同步";
      lbl.classList.remove("hidden");
    }
    btn.dataset.tip = dirty ? `${st.dirty_count} 处待同步` : "已同步";
  } else if (st && st.is_repo) {
    dot.className = "status-dot dot-badge dot-amber";
    btn.dataset.tip = "仅本地 Git";
  } else {
    dot.className = "status-dot dot-badge dot-muted";
    btn.dataset.tip = "账号与同步";
  }
  updateRibbonSyncTag();
}

function renderGitHubAccountUI() {
  const gh = state.github || {};
  const signedIn = Boolean(gh.logged_in && gh.login);

  if ($("ghSignedOutBox")) $("ghSignedOutBox").classList.toggle("hidden", signedIn);
  if ($("ghSignedInBox")) $("ghSignedInBox").classList.toggle("hidden", !signedIn);

  if (signedIn) {
    stopGhWebPolling(false);
    if ($("ghOAuthConfigBox")) $("ghOAuthConfigBox").classList.add("hidden");
    $("ghUserName").textContent = gh.name || gh.login;
    $("ghUserLogin").textContent = `@${gh.login}`;
    const storeLabel =
      gh.token_storage === "keychain"
        ? "钥匙串已加密"
        : gh.token_storage === "dpapi"
          ? "Windows DPAPI 已加密"
          : "本机已保存";
    $("ghStorageBadge").textContent = storeLabel;

    const img = $("ghAvatarImg");
    const fb = $("ghAvatarFallback");
    if (gh.avatar_url) {
      img.src = gh.avatar_url;
      img.classList.remove("hidden");
      fb.classList.add("hidden");
      img.onerror = () => {
        img.classList.add("hidden");
        fb.classList.remove("hidden");
      };
    } else {
      img.classList.add("hidden");
      fb.textContent = (gh.login || "G").slice(0, 1).toUpperCase();
      fb.classList.remove("hidden");
    }
  } else {
    const cliSigned = Boolean(gh.gh_cli && gh.gh_cli.signed_in);
    if ($("btnGhCliLogin")) $("btnGhCliLogin").classList.toggle("hidden", !cliSigned);
    if ($("ghClientIdInput") && gh.client_id && !$("ghClientIdInput").value) {
      $("ghClientIdInput").value = gh.client_id;
    }
    if ($("ghProxyUrlInput") && gh.oauth_proxy_url && !$("ghProxyUrlInput").value) {
      $("ghProxyUrlInput").value = gh.oauth_proxy_url;
    }
  }

  updateAutoCreateCardVisibility();
  updateTopbarSyncIndicator();
}

function updateAutoCreateCardVisibility() {
  const card = $("ghAutoCreateCard");
  if (!card) return;
  const gh = state.github || {};
  const st = state.currentGitStatus;
  const canAutoCreate = Boolean(gh.logged_in && st && st.git_available !== false && !st.remote_url);
  card.classList.toggle("hidden", !canAutoCreate);
  if (canAutoCreate && st && st.suggested_repo_name && $("ghNewRepoName")) {
    if (!$("ghNewRepoName").dataset.userEdited || $("ghNewRepoName").dataset.projId !== (state.currentProject && state.currentProject.id)) {
      $("ghNewRepoName").value = st.suggested_repo_name.replace(/^hachimitex-/i, "") || st.suggested_repo_name;
      $("ghNewRepoName").dataset.projId = (state.currentProject && state.currentProject.id) || "";
      $("ghNewRepoName").dataset.userEdited = "";
    }
  }
}

async function refreshGitHubStatus() {
  try {
    const gh = await api("GET", "/api/github/status");
    state.github = gh;
    renderGitHubAccountUI();
    if (window.HachimitexCollab && typeof window.HachimitexCollab.onGitHubChanged === "function") {
      window.HachimitexCollab.onGitHubChanged();
    }
    return gh;
  } catch (err) {
    console.error("github status error:", err);
    return null;
  }
}

async function startGitHubWebLogin(cidOverride = "", proxyOverride = "") {
  stopGhWebPolling(true);
  const gh = state.github || {};
  const cid = (cidOverride || ($("ghClientIdInput") ? $("ghClientIdInput").value.trim() : "") || gh.effective_client_id || "").trim();
  const proxy = (proxyOverride || ($("ghProxyUrlInput") ? $("ghProxyUrlInput").value.trim() : "") || gh.effective_oauth_proxy_url || "").trim();

  if (!cid || !proxy) {
    if ($("ghOAuthConfigBox")) {
      $("ghOAuthConfigBox").classList.remove("hidden");
      if (!cid && $("ghClientIdInput")) $("ghClientIdInput").focus();
      else if ($("ghProxyUrlInput")) $("ghProxyUrlInput").focus();
    }
    showToast("请先填一次 OAuth Client ID 与 Worker 地址，或直接使用下方 gh / Token 登录", 3800);
    return;
  }

  const btn = $("btnGhWebLogin");
  btn.disabled = true;
  try {
    const res = await api("POST", "/api/github/oauth/web/start", {
      client_id: cid,
      oauth_proxy_url: proxy,
      open_browser: true,
    });
    state.ghWebOAuthState = res.state;
    state.ghWebAuthorizeUrl = res.authorize_url;

    if ($("ghOAuthConfigBox")) $("ghOAuthConfigBox").classList.add("hidden");
    $("ghWebWaitStatus").textContent = "已在浏览器打开 GitHub 授权页，点击 Authorize 后将自动登录…";
    $("ghWebWaitBox").classList.remove("hidden");

    const pollStatus = async () => {
      const activeState = state.ghWebOAuthState;
      if (!activeState) return;
      try {
        const p = await api("GET", `/api/github/oauth/web/status?state=${encodeURIComponent(activeState)}`);
        if (p.status === "authorized") {
          stopGhWebPolling(false);
          state.github = p.github;
          renderGitHubAccountUI();
          await Promise.all([refreshGitStatus(), refreshGitHubRepos({ silent: true })]);
          const uncloned = (state.ghRepos || []).filter(
            (r) => !r.local_project_id && (r.is_latex_repo || r.is_hachimitex) && !r.is_app_self_repo
          );
          if (uncloned.length > 0) {
            closeModal("modalSync");
            await openProjectHubModal("papers");
            showToast(`✅ 已登录 @${p.github.login}，发现 ${uncloned.length} 篇云端论文可直接打开！`, 4200);
          } else {
            showToast(`✅ 已登录 GitHub (@${p.github.login})`);
          }
          return;
        }
        if (p.status === "pending") {
          state.ghWebPollTimer = setTimeout(pollStatus, 1200);
          return;
        }
        // error or expired
        stopGhWebPolling(false);
        showToast(p.error || "GitHub 授权未完成，请重试", 4000);
      } catch (err) {
        stopGhWebPolling(false);
        showToast(`检查登录状态失败：${err.message}`, 3600);
      }
    };

    state.ghWebPollTimer = setTimeout(pollStatus, 1200);
  } catch (err) {
    if ($("ghOAuthConfigBox")) $("ghOAuthConfigBox").classList.remove("hidden");
    showToast(err.message, 4200);
  } finally {
    btn.disabled = false;
  }
}

function switchSyncSubTab(tabName) {
  document.querySelectorAll("#syncSubTabs .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.synctab === tabName);
  });
  if ($("syncTab-project")) $("syncTab-project").classList.toggle("hidden", tabName !== "project");
  if ($("syncTab-cloud")) $("syncTab-cloud").classList.toggle("hidden", tabName !== "cloud");
  if (tabName === "cloud" && state.github && state.github.logged_in) {
    refreshGitHubRepos();
  }
}

async function refreshGitHubRepos(opts = {}) {
  const silent = Boolean(opts && opts.silent);
  const notifyCloudPapers = Boolean(opts && opts.notifyCloudPapers);
  const syncLocal = Boolean(opts && opts.syncLocal);
  const listEl = $("ghCloudReposList");
  if (!state.github || !state.github.logged_in) {
    if (listEl && !silent) {
      listEl.innerHTML = `<div class="muted-hint">请先在上方登录 GitHub，即可自动连接专属私有空间 <code>hachimitex-workspace</code>（绝不扫描你其他仓库）。</div>`;
    }
    return [];
  }
  if (listEl && !silent) {
    listEl.innerHTML = `<div class="muted-hint">正在连接专属云端空间 <code>hachimitex-workspace</code>…</div>`;
  }
  try {
    const res = await api("GET", `/api/github/workspace${syncLocal ? "?sync=1" : ""}`);
    state.ghWorkspaceRepo = res.repo || null;
    state.ghWorkspacePapers = res.papers || [];
    const metaBar = $("ghWorkspaceMetaBar");
    if (metaBar && state.ghWorkspaceRepo) {
      const fn = state.ghWorkspaceRepo.full_name || state.ghWorkspaceRepo.name || "hachimitex-workspace";
      const htmlUrl = state.ghWorkspaceRepo.html_url || "";
      metaBar.innerHTML = htmlUrl
        ? `专属私有空间：<a class="gh-repo-link" href="${escapeHtml(htmlUrl)}" target="_blank" rel="noopener">${escapeHtml(fn)}</a>（仅访问此单库 · 共 ${state.ghWorkspacePapers.length} 篇论文）`
        : `专属私有空间：<code>${escapeHtml(fn)}</code>（共 ${state.ghWorkspacePapers.length} 篇论文）`;
    }
    renderProjectSelector();
    renderGitHubReposList();
    if ($("modalProjectHub") && !$("modalProjectHub").classList.contains("hidden")) {
      renderProjectHubList();
    }
    if (notifyCloudPapers) {
      const cloudOnly = state.ghWorkspacePapers.filter((p) => !p.local_project_id);
      if (cloudOnly.length > 0) {
        const names = cloudOnly.slice(0, 2).map((p) => p.name || p.folder).join("、");
        showToast(`☁ 云端空间发现 ${cloudOnly.length} 篇论文（${names}），可在左上角直接打开`, 4200);
      }
    }
    return state.ghWorkspacePapers;
  } catch (err) {
    if (listEl && !silent) {
      listEl.innerHTML = `<div class="muted-hint">加载专属云端空间失败：${escapeHtml(err.message)}</div>`;
    }
    return [];
  }
}

function renderGitHubReposList() {
  const listEl = $("ghCloudReposList");
  if (!listEl) return;
  if (!state.github || !state.github.logged_in) {
    listEl.innerHTML = `<div class="muted-hint">请先在上方登录 GitHub。</div>`;
    return;
  }
  const all = state.ghWorkspacePapers || [];
  const kw = ($("ghRepoFilter") ? $("ghRepoFilter").value : "").trim().toLowerCase();

  const filtered = all.filter((p) => {
    if (kw && !`${p.name} ${p.folder} ${p.main_file}`.toLowerCase().includes(kw)) return false;
    return true;
  });

  if (filtered.length === 0) {
    listEl.innerHTML = `<div class="muted-hint">${
      all.length === 0
        ? "你的专属云端空间 hachimitex-workspace 还没有论文，先在左侧「当前项目同步」点击「加入云端空间并同步」吧！"
        : "没有匹配该关键词的论文。"
    }</div>`;
    return;
  }

  listEl.innerHTML = filtered
    .map((p, idx) => {
      const dateStr = p.updated_at ? new Date(p.updated_at).toLocaleDateString() : "";
      const actionBtn = p.local_project_id
        ? `<button class="btn btn-xs btn-subtle btn-gh-open-local" data-proj="${escapeHtml(p.local_project_id)}">打开本地</button>`
        : `<button class="btn btn-xs btn-primary btn-gh-clone" data-idx="${idx}">直接打开</button>`;
      return `
      <div class="gh-repo-item">
        <div class="gh-repo-info">
          <div class="gh-repo-name-row">
            <span class="gh-repo-name">☁ ${escapeHtml(p.name || p.folder)}</span>
            <span class="badge ${p.local_project_id ? "badge-ok" : "badge-muted"}">${p.local_project_id ? "已同步本机" : "云端未下载"}</span>
            <span class="badge badge-muted">${p.file_count || 0} 个文件</span>
          </div>
          <div class="gh-repo-desc">目录：${escapeHtml(p.folder)}/ · ${escapeHtml(p.main_file || "main.tex")}${dateStr ? ` · ${escapeHtml(dateStr)}` : ""}</div>
        </div>
        ${actionBtn}
      </div>`;
    })
    .join("");

  listEl.querySelectorAll(".btn-gh-open-local").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pid = btn.dataset.proj;
      closeModal("modalSync");
      await selectProject(pid);
      await runCompile();
    });
  });

  listEl.querySelectorAll(".btn-gh-clone").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const paper = filtered[Number(btn.dataset.idx)];
      if (!paper) return;
      btn.disabled = true;
      btn.textContent = "同步打开中…";
      try {
        await openWorkspacePaperDirectly(paper);
      } catch (err) {
        showToast(err.message, 4200);
        btn.disabled = false;
        btn.textContent = "直接打开";
      }
    });
  });
}

async function refreshGitStatus() {
  if (!state.currentProject) return;
  const badge = $("gitBranchBadge");
  const summary = $("gitRepoSummary");
  try {
    const st = await api("GET", `/api/projects/${encodeURIComponent(state.currentProject.id)}/git/status`);
    state.currentGitStatus = st;
    if (!st.git_available) {
      if (badge) {
        badge.className = "badge badge-warn";
        badge.textContent = "未安装 Git";
      }
      if (summary) summary.textContent = "本机未检测到 git 命令，请安装 Git（git-scm.com）。";
      updateAutoCreateCardVisibility();
      updateTopbarSyncIndicator();
      return;
    }
    if (!st.is_repo) {
      if (badge) {
        badge.className = "badge badge-muted";
        badge.textContent = "仅本地";
      }
      if (summary) {
        summary.textContent =
          state.github && state.github.logged_in
            ? "当前论文尚未开启云端同步，点击下方「加入并同步」即可跨设备访问。"
            : "当前论文仅保存在本地，登录后可一键同步。";
      }
      if ($("gitRemoteUrl")) $("gitRemoteUrl").value = "";
      updateAutoCreateCardVisibility();
      updateTopbarSyncIndicator();
      return;
    }
    if (badge) {
      const synced = Boolean(st.remote_url && st.dirty_count === 0);
      badge.className = `badge ${synced ? "badge-ok" : st.remote_url ? "badge-warn" : "badge-muted"}`;
      badge.textContent = synced ? "✓ 已同步" : st.remote_url ? `待同步 (${st.dirty_count})` : "仅本地 Git";
    }
    if ($("gitRemoteUrl")) $("gitRemoteUrl").value = st.remote_url || "";
    const parts = [];
    if (st.remote_url) {
      const wsSuffix = st.is_workspace && st.workspace_folder ? `/${st.workspace_folder}` : "";
      if (st.remote_html_url) {
        parts.push(
          `<a class="gh-repo-link" href="${escapeHtml(st.remote_html_url)}" target="_blank" rel="noopener">${escapeHtml(st.remote_html_url.replace(/^https?:\/\/github\.com\//, "") + wsSuffix)}</a>`
        );
      } else {
        parts.push(escapeHtml(st.remote_url));
      }
    } else {
      parts.push("仅本地 Git");
    }
    if (st.last_commit) {
      parts.push(`${escapeHtml(st.last_commit.ago)}`);
    }
    if (summary) summary.innerHTML = parts.join(" · ");
    updateAutoCreateCardVisibility();
    updateTopbarSyncIndicator();
  } catch (err) {
    if (badge) {
      badge.className = "badge badge-err";
      badge.textContent = "检测失败";
    }
    if (summary) summary.textContent = err.message;
  }
}

async function refreshSnapshots() {
  if (!state.currentProject) return;
  const data = await api("GET", `/api/projects/${encodeURIComponent(state.currentProject.id)}/snapshots`);
  const snaps = data.snapshots || [];
  if (snaps.length === 0) {
    $("snapshotList").innerHTML = `<div class="muted-hint">暂无历史快照，点击右上角「+ 创建快照」或推送云端时会自动记录。</div>`;
    return;
  }
  $("snapshotList").innerHTML = snaps
    .map((s) => {
      const dt = new Date(s.created_at * 1000).toLocaleString();
      return `
        <div class="snap-item">
          <div>
            <div class="snap-msg">${escapeHtml(s.message)}</div>
            <div class="snap-meta">${escapeHtml(s.content_hash)} · ${escapeHtml(dt)}</div>
          </div>
          <button class="btn btn-xs btn-subtle btn-restore-snap" data-id="${escapeHtml(s.id)}">回滚</button>
        </div>`;
    })
    .join("");
  $("snapshotList").querySelectorAll(".btn-restore-snap").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(
        "POST",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/snapshots/${encodeURIComponent(btn.dataset.id)}/restore`,
        {}
      );
      await loadFile(state.currentFile);
      showToast("已回滚到该历史快照");
      closeModal("modalSync");
    });
  });
}

/* ---------- Modals & Tabs ---------- */
function openModal(id) { $(id).classList.remove("hidden"); }
function closeModal(id) {
  $(id).classList.add("hidden");
  if (id === "modalSync") stopGhWebPolling(true);
}

function switchDrawerTab(tabName) {
  const drawer = $("bottomDrawer");
  if (drawer) drawer.classList.remove("drawer-collapsed");
  document.querySelectorAll(".drawer-tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tabName));
  document.querySelectorAll(".drawer-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabName}`));
}

function applyTheme(theme) {
  const isDark = theme === "dark";
  document.body.classList.toggle("theme-dark", isDark);
  document.body.classList.toggle("theme-light", !isDark);
  if ($("themeIconSun")) $("themeIconSun").classList.toggle("hidden", !isDark);
  if ($("themeIconMoon")) $("themeIconMoon").classList.toggle("hidden", isDark);
  if ($("btnTheme")) $("btnTheme").dataset.tip = isDark ? "浅色外观" : "深色外观";
  try {
    localStorage.setItem("hachimitex_theme", isDark ? "dark" : "light");
  } catch {}
  try {
    if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.windowControl) {
      window.webkit.messageHandlers.windowControl.postMessage(isDark ? "theme-dark" : "theme-light");
    }
  } catch {}
  if (state.pdfChannel) {
    try { state.pdfChannel.postMessage({ type: "theme_update", theme: isDark ? "dark" : "light" }); } catch {}
  }
}

function setupAppleTooltips() {
  const tipEl = $("appleTooltip");
  if (!tipEl) return;

  let activeTarget = null;
  let showTimer = null;

  const hide = () => {
    clearTimeout(showTimer);
    showTimer = null;
    activeTarget = null;
    tipEl.classList.remove("visible");
    tipEl.classList.add("hidden");
  };

  const renderAndPlace = (el) => {
    const raw = el.getAttribute("data-tip");
    if (!raw) return hide();
    const parts = raw.split("|");
    const label = escapeHtml(adaptShortcuts(parts[0].trim()));
    const shortcut = parts[1] ? `<kbd>${escapeHtml(adaptShortcuts(parts[1].trim()))}</kbd>` : "";
    tipEl.innerHTML = `<span>${label}</span>${shortcut}`;
    tipEl.classList.remove("hidden");

    const rect = el.getBoundingClientRect();
    const tw = tipEl.offsetWidth;
    const th = tipEl.offsetHeight;
    const gap = 8;

    let left = rect.left + rect.width / 2 - tw / 2;
    left = Math.max(8, Math.min(window.innerWidth - tw - 8, left));

    let top = rect.bottom + gap;
    if (top + th > window.innerHeight - 8) {
      top = Math.max(8, rect.top - th - gap);
    }

    tipEl.style.left = `${Math.round(left)}px`;
    tipEl.style.top = `${Math.round(top)}px`;
    requestAnimationFrame(() => {
      if (activeTarget === el) tipEl.classList.add("visible");
    });
  };

  document.addEventListener("mouseover", (e) => {
    const target = e.target.closest ? e.target.closest("[data-tip]") : null;
    if (!target) return;
    if (target === activeTarget) return;
    const wasVisible = !tipEl.classList.contains("hidden");
    activeTarget = target;
    clearTimeout(showTimer);
    if (wasVisible) {
      renderAndPlace(target);
    } else {
      showTimer = setTimeout(() => {
        if (activeTarget === target) renderAndPlace(target);
      }, 110);
    }
  });

  document.addEventListener("mouseout", (e) => {
    if (!activeTarget) return;
    const related = e.relatedTarget;
    if (related && related.closest && related.closest("[data-tip]") === activeTarget) return;
    if (!related || !(related.closest && related.closest("[data-tip]"))) {
      hide();
    }
  });

  document.addEventListener("mousedown", hide);
  window.addEventListener("scroll", hide, true);
  window.addEventListener("blur", hide);
}

/* ---------- Overleaf-Style Layout Switcher & Live-Synced Pop-Out PDF Window ---------- */
function applyLayoutMode(mode, { silent = false } = {}) {
  const valid = new Set(["split-lr", "split-tb", "editor-only", "pdf-only"]);
  const next = valid.has(mode) ? mode : "split-lr";
  state.layoutMode = next;

  const stage = $("stageContainer");
  const editorPane = $("editorPane");
  const previewPane = $("previewPane");
  const resizer = $("paneResizer");
  if (stage) {
    stage.classList.remove("layout-split-lr", "layout-split-tb", "layout-editor-only", "layout-pdf-only");
    stage.classList.add(`layout-${next}`);
  }
  if (editorPane && previewPane) {
    if (next === "split-lr") {
      editorPane.style.flex = "1 1 0%";
      previewPane.style.flex = "1.06 1 0%";
    } else if (next === "split-tb") {
      previewPane.style.flex = "1.05 1 0%";
      editorPane.style.flex = "1 1 0%";
    } else {
      editorPane.style.flex = "";
      previewPane.style.flex = "";
    }
  }
  if (resizer) {
    resizer.title = next === "split-tb" ? "拖拽调整上方 PDF 与下方源码高度" : "拖拽调整左侧源码与右侧 PDF 宽度";
  }
  document.querySelectorAll("#layoutModeGroup .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.layout === next);
  });
  try {
    localStorage.setItem("hachimitex_layout_mode", next);
  } catch {}
  if (!silent) {
    const names = {
      "split-lr": "左源码 / 右 PDF 分屏",
      "split-tb": "上 PDF / 下源码分屏",
      "editor-only": "仅源码专注模式",
      "pdf-only": "仅 PDF 全屏阅读",
    };
    showToast(`已切换视图：${names[next]}`, 1800);
  }
}

function broadcastPdfState() {
  const src = state.lastBuild && state.lastBuild.source_build;
  if (!src) return;
  const theme = document.body.classList.contains("theme-dark") ? "dark" : "light";
  const payload = {
    type: "build_update",
    projectName: (state.currentProject && state.currentProject.name) || "Hachimitex",
    build: src,
    stamp: state.buildStamp || Date.now(),
    theme,
  };
  try {
    localStorage.setItem("hachimitex_pdf_state", JSON.stringify(payload));
  } catch {}
  if (state.pdfChannel) {
    try { state.pdfChannel.postMessage(payload); } catch {}
  }
}

function broadcastForwardSync(sourceSync) {
  if (!sourceSync || !sourceSync.ok) return;
  if (state.pdfChannel) {
    try { state.pdfChannel.postMessage({ type: "forward_sync", source: sourceSync }); } catch {}
  }
}

async function handlePopoutMessage(msg) {
  if (!msg || typeof msg !== "object") return;
  if (msg.type === "request_state") {
    broadcastPdfState();
    return;
  }
  if (msg.type === "inverse_sync") {
    if (msg.file && msg.file !== state.currentFile) {
      const targetExists = state.files.some((f) => f.path === msg.file && f.editable);
      if (targetExists) {
        if (state.dirty) await saveCurrentFile(true);
        await loadFile(msg.file);
      }
    }
    if (state.layoutMode === "pdf-only") {
      applyLayoutMode("split-lr", { silent: true });
    }
    if (msg.translateAfter) {
      await translateParagraph({ line: msg.line, useSelection: false });
    } else {
      jumpToLine(msg.line, { flash: true });
      showToast(`已从独立 PDF 窗口定位至 ${msg.file || state.currentFile} 第 ${msg.line} 行`, 2200);
    }
  }
}

function setupPdfBroadcastChannel() {
  window.__hachimitexFromPopout = (msg) => handlePopoutMessage(msg);
  if (typeof BroadcastChannel === "undefined") return;
  try {
    state.pdfChannel = new BroadcastChannel("hachimitex_pdf_sync");
    state.pdfChannel.onmessage = (ev) => handlePopoutMessage(ev.data);
  } catch {}
}

function openPopoutPdfWindow() {
  broadcastPdfState();
  const win = window.open(
    "/pdf-viewer.html",
    "hachimitex_pdf_popout",
    "width=860,height=980,resizable=yes,scrollbars=yes"
  );
  if (win) {
    state.popoutWin = win;
    try { win.focus(); } catch {}
  }
  setTimeout(() => broadcastPdfState(), 400);
  showToast("已打开独立 PDF 预览窗口（每次编译自动实时刷新，支持双屏联动）", 3000);
}

function setupPaneResizer() {
  const resizer = $("paneResizer");
  const editorPane = $("editorPane");
  const previewPane = $("previewPane");
  if (!resizer || !editorPane || !previewPane) return;

  let dragging = false;
  let isVertical = false;
  let startPos = 0;
  let startFirst = 0;
  let startSecond = 0;

  resizer.addEventListener("mousedown", (e) => {
    if (e.target.closest(".resizer-sync-btn")) return;
    e.preventDefault();
    dragging = true;
    isVertical = state.layoutMode === "split-tb";
    startPos = isVertical ? e.clientY : e.clientX;
    if (isVertical) {
      // In split-tb: previewPane is on TOP (order: 1), editorPane is on BOTTOM (order: 3)
      startFirst = previewPane.getBoundingClientRect().height;
      startSecond = editorPane.getBoundingClientRect().height;
      document.body.style.cursor = "row-resize";
    } else {
      startFirst = editorPane.getBoundingClientRect().width;
      startSecond = previewPane.getBoundingClientRect().width;
      document.body.style.cursor = "col-resize";
    }
    resizer.classList.add("dragging");
    document.body.style.userSelect = "none";
  });

  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const delta = (isVertical ? e.clientY : e.clientX) - startPos;
    const total = startFirst + startSecond;
    const minSize = isVertical ? 170 : 300;
    const nextFirst = Math.max(minSize, Math.min(total - minSize, startFirst + delta));
    const ratio = nextFirst / total;
    if (isVertical) {
      previewPane.style.flex = `${ratio.toFixed(4)} 1 0%`;
      editorPane.style.flex = `${(1 - ratio).toFixed(4)} 1 0%`;
    } else {
      editorPane.style.flex = `${ratio.toFixed(4)} 1 0%`;
      previewPane.style.flex = `${(1 - ratio).toFixed(4)} 1 0%`;
    }
  });

  window.addEventListener("mouseup", () => {
    if (!dragging) return;
    dragging = false;
    resizer.classList.remove("dragging");
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
  });
}

function setupNativeTitlebarDrag() {
  const topbar = $("topbar");
  if (!topbar) return;
  const interactiveSel = "button, select, input, label, a, option";
  topbar.addEventListener("mousedown", (e) => {
    if (e.button !== 0 || e.target.closest(interactiveSel)) return;
    if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.windowControl) {
      window.webkit.messageHandlers.windowControl.postMessage("drag");
    }
  });
  topbar.addEventListener("dblclick", (e) => {
    if (e.target.closest(interactiveSel)) return;
    if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.windowControl) {
      window.webkit.messageHandlers.windowControl.postMessage("zoom");
    }
  });
}

/* ---------- Event Binding ---------- */
function bindEvents() {
  // Restore theme & collapsed sidebar preference (Apple Light is default)
  try {
    const savedTheme = localStorage.getItem("hachimitex_theme") || localStorage.getItem("lingotex_theme") || "light";
    applyTheme(savedTheme);
    const savedCollapse = localStorage.getItem("hachimitex_sidebar_collapsed") ?? localStorage.getItem("lingotex_sidebar_collapsed");
    if (savedCollapse === "1") {
      setSidebarCollapsed(true);
    } else {
      setSidebarCollapsed(false);
    }
  } catch {
    applyTheme("light");
  }

  setupAppleTooltips();
  setupNativeTitlebarDrag();
  setupPaneResizer();

  if (!IS_MAC) {
    if ($("paraTransHint")) {
      $("paraTransHint").innerHTML = "<code>Alt+点击</code> 任意段落即可翻译";
    }
    if ($("buildRibbon")) {
      $("buildRibbon").innerHTML = `<span class="ribbon-main">Ctrl+B 编译</span>`;
    }
  }

  $("btnToggleSidebar").addEventListener("click", toggleSidebar);
  $("btnMinimizeSidebar").addEventListener("click", () => setSidebarCollapsed(true));
  if ($("btnToggleDrawer")) {
    $("btnToggleDrawer").addEventListener("click", () => {
      $("bottomDrawer").classList.toggle("drawer-collapsed");
    });
  }

  // Individual sidebar section collapse/expand
  document.querySelectorAll(".sidebar-section .section-collapsible").forEach((hdr) => {
    hdr.addEventListener("click", (e) => {
      if (e.target.closest("button")) return;
      hdr.closest(".sidebar-section").classList.toggle("collapsed");
    });
  });

  const editor = $("codeEditor");
  editor.addEventListener("input", (e) => {
    const itype = (e && e.inputType) || "";
    const isDelete = itype.startsWith("delete");
    const isBulk = itype === "insertFromPaste" || itype === "deleteByCut" || itype === "insertFromDrop";
    recordEditorHistory({ force: isBulk, kind: isBulk ? "bulk" : isDelete ? "delete" : "insert" });
    state.dirty = true;
    $("saveStatus").textContent = "未保存";
    updateLineNumbers();
    updateAutocomplete();
    scheduleAnalyze();
    scheduleAutoCompile();
    if (window.HachimitexPro && typeof window.HachimitexPro.onCursorMoved === "function") {
      window.HachimitexPro.onCursorMoved();
    }
  });
  editor.addEventListener("scroll", () => {
    $("lineGutter").scrollTop = editor.scrollTop;
    if ($("editorHighlight")) {
      $("editorHighlight").scrollTop = editor.scrollTop;
      $("editorHighlight").scrollLeft = editor.scrollLeft;
    }
    positionEditorLineFlash();
    closeAutocomplete();
  });
  editor.addEventListener("blur", () => setTimeout(closeAutocomplete, 120));
  editor.addEventListener("paste", (e) => {
    if (window.HachimitexPro && typeof window.HachimitexPro.handleEditorPaste === "function") {
      if (window.HachimitexPro.handleEditorPaste(e)) return;
    }
    const items = e.clipboardData && e.clipboardData.items;
    if (!items || !state.currentFile.endsWith(".tex")) return;
    for (const item of items) {
      if (item.type && item.type.startsWith("image/")) {
        const blob = item.getAsFile();
        if (blob) {
          e.preventDefault();
          uploadAndInsertImageBlob(blob);
          return;
        }
      }
    }
  });

  // Drag & drop image files directly onto editor to save into figures/ and insert \begin{figure}
  const editorWrapper = $("editorWrapper");
  if (editorWrapper) {
    let dragDepth = 0;
    const hasFiles = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
    editorWrapper.addEventListener("dragenter", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepth += 1;
      $("imgDropOverlay").classList.remove("hidden");
    });
    editorWrapper.addEventListener("dragover", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
    });
    editorWrapper.addEventListener("dragleave", (e) => {
      if (!hasFiles(e)) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) $("imgDropOverlay").classList.add("hidden");
    });
    editorWrapper.addEventListener("drop", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepth = 0;
      $("imgDropOverlay").classList.add("hidden");
      const files = Array.from((e.dataTransfer && e.dataTransfer.files) || []);
      const imgFile = files.find((f) => (f.type && f.type.startsWith("image/")) || /\.(png|jpe?g|webp)$/i.test(f.name));
      if (imgFile) {
        uploadAndInsertImageBlob(imgFile, imgFile.name);
      } else {
        showToast("目前仅支持拖入 PNG / JPG / WebP 图片自动插图");
      }
    });
  }
  editor.addEventListener("click", updateCursorPos);
  let editorDownX = 0;
  let editorDownY = 0;
  editor.addEventListener("mousedown", (e) => {
    editorDownX = e.clientX;
    editorDownY = e.clientY;
  });
  editor.addEventListener("mouseup", (e) => {
    const moved = Math.hypot(e.clientX - editorDownX, e.clientY - editorDownY);
    if (moved >= 6) return;
    if (e.altKey) {
      // Option/Alt + Click on any paragraph -> auto-select & translate that paragraph!
      setTimeout(() => {
        updateCursorPos();
        translateParagraph({ offset: editor.selectionStart, useSelection: false });
      }, 0);
    } else if (e.metaKey || e.ctrlKey) {
      // Cmd/Ctrl + Click -> forward-sync to PDF (works even right after a line-select jump!)
      setTimeout(() => {
        updateCursorPos();
        syncTexToPdf();
      }, 0);
    }
  });
  editor.addEventListener("keyup", updateCursorPos);

  // Double-click line number gutter to jump that line to PDF
  $("lineGutter").addEventListener("dblclick", (e) => {
    const gutter = $("lineGutter");
    const rect = gutter.getBoundingClientRect();
    const clickedLine = Math.max(
      1,
      Math.floor((e.clientY - rect.top + gutter.scrollTop - EDITOR_PAD_TOP) / EDITOR_LINE_HEIGHT) + 1
    );
    const totalLines = editor.value.split("\n").length;
    if (clickedLine <= totalLines) {
      jumpToLine(clickedLine, { flash: false });
      syncTexToPdf({ lineOverride: clickedLine, colOverride: 1 });
    }
  });

  // Visual cursor hints while holding Cmd/Ctrl (jump) or Option/Alt (translate paragraph)
  window.addEventListener("keydown", (e) => {
    if (e.key === "Meta" || e.key === "Control") {
      document.body.classList.add("meta-held");
    }
    if (e.key === "Alt") {
      document.body.classList.add("alt-held");
    }
  });
  window.addEventListener("keyup", (e) => {
    if (e.key === "Meta" || e.key === "Control") {
      document.body.classList.remove("meta-held");
    }
    if (e.key === "Alt") {
      document.body.classList.remove("alt-held");
    }
  });
  window.addEventListener("blur", () => {
    document.body.classList.remove("meta-held", "alt-held");
  });
  editor.addEventListener("dblclick", () => {
    tryExpandFoldAtCaret();
  });
  editor.addEventListener("keydown", (e) => {
    if (state.acState.open) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        state.acState.activeIdx = (state.acState.activeIdx + 1) % state.acState.items.length;
        renderAutocompletePopup();
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        state.acState.activeIdx = (state.acState.activeIdx - 1 + state.acState.items.length) % state.acState.items.length;
        renderAutocompletePopup();
        return;
      }
      if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault();
        acceptAutocomplete();
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        closeAutocomplete();
        return;
      }
    }
    if (e.key === "Tab") {
      if (!e.shiftKey && window.HachimitexV07 && typeof window.HachimitexV07.tryHandleMathTab === "function") {
        if (window.HachimitexV07.tryHandleMathTab(editor)) {
          e.preventDefault();
          return;
        }
      }
      e.preventDefault();
      recordEditorHistory({ force: true, kind: "pre_tab" });
      const s = editor.selectionStart;
      const end = editor.selectionEnd;
      const spaces = " ".repeat(state.editorPrefs.tabSize || 2);
      editor.value = editor.value.slice(0, s) + spaces + editor.value.slice(end);
      editor.selectionStart = editor.selectionEnd = s + spaces.length;
      state.dirty = true;
      $("saveStatus").textContent = "未保存";
      recordEditorHistory({ force: true, kind: "tab" });
      updateLineNumbers();
      scheduleAnalyze();
      return;
    }

    // Smart LaTeX Auto-Close (Enter after \begin{env}, \left( -> \right), {}, (), [], $$)
    if (!state.currentFile.endsWith(".tex") || e.metaKey || e.ctrlKey || e.altKey) return;
    const s = editor.selectionStart;
    const end = editor.selectionEnd;
    const val = editor.value;

    // 1. Auto-close \begin{env} on Enter when matching \end{env} is missing
    if (e.key === "Enter" && s === end) {
      const lineStart = val.lastIndexOf("\n", s - 1) + 1;
      const beforeCaret = val.slice(lineStart, s);
      const mEnv = beforeCaret.match(/^([ \t]*)\\begin\{([a-zA-Z0-9*]+)\}(?:\[[^\]]*\])?\s*$/);
      if (mEnv && mEnv[2] !== "document") {
        const indent = mEnv[1] || "";
        const envName = mEnv[2];
        const afterLook = val.slice(s, s + 600);
        const alreadyClosed = new RegExp(`^\\s*\\\\end\\{${envName.replace(/\*/g, "\\*")}\\}`).test(afterLook) ||
          (afterLook.includes(`\\end{${envName}}`) && (!afterLook.includes(`\\begin{${envName}}`) || afterLook.indexOf(`\\end{${envName}}`) < afterLook.indexOf(`\\begin{${envName}}`)));
        if (!alreadyClosed) {
          e.preventDefault();
          const pad = " ".repeat(state.editorPrefs.tabSize || 2);
          const insertion = `\n${indent}${pad}\n${indent}\\end{${envName}}`;
          recordEditorHistory({ force: true, kind: "auto_env" });
          editor.value = val.slice(0, s) + insertion + val.slice(end);
          const caretPos = s + 1 + indent.length + pad.length;
          editor.setSelectionRange(caretPos, caretPos);
          state.dirty = true;
          $("saveStatus").textContent = "未保存";
          recordEditorHistory({ force: true, kind: "auto_env_done" });
          updateLineNumbers();
          updateCursorPos();
          scheduleAnalyze();
          return;
        }
      }
    }

    // 2. Auto-close \left( / \left[ / \left\{ / \left| -> \right...
    if (s === end && (e.key === "(" || e.key === "[" || e.key === "{" || e.key === "|")) {
      const before6 = val.slice(Math.max(0, s - 6), s);
      if (before6.endsWith("\\left")) {
        const mapRight = { "(": "\\right)", "[": "\\right]", "|": "\\right|" };
        if (mapRight[e.key]) {
          e.preventDefault();
          const ins = `${e.key}  ${mapRight[e.key]}`;
          recordEditorHistory({ force: true, kind: "auto_pair" });
          editor.value = val.slice(0, s) + ins + val.slice(end);
          editor.setSelectionRange(s + 2, s + 2);
          state.dirty = true;
          $("saveStatus").textContent = "未保存";
          updateLineNumbers();
          updateCursorPos();
          return;
        }
      } else if (e.key === "{" && val.slice(Math.max(0, s - 7), s) === "\\left\\") {
        e.preventDefault();
        const ins = `{  \\right\\}`;
        recordEditorHistory({ force: true, kind: "auto_pair" });
        editor.value = val.slice(0, s) + ins + val.slice(end);
        editor.setSelectionRange(s + 2, s + 2);
        state.dirty = true;
        $("saveStatus").textContent = "未保存";
        updateLineNumbers();
        updateCursorPos();
        return;
      }
    }

    // 3. Smart pair auto-close & skip-over for {}, (), [], $
    const pairMap = { "{": "}", "(": ")", "[": "]", "$": "$" };
    const closeSet = new Set(["}", ")", "]", "$"]);
    if (s === end && closeSet.has(e.key) && val[s] === e.key && !isEscapedChar(val, s)) {
      if (e.key !== "$" || val[s - 1] !== "$") {
        e.preventDefault();
        editor.setSelectionRange(s + 1, s + 1);
        updateCursorPos();
        return;
      }
    }
    if (pairMap[e.key] && !isEscapedChar(val, s)) {
      const nextCh = val[end] || "";
      const canAutoClose = s !== end || nextCh === "" || /[\s}\]).,;:!?$]/.test(nextCh);
      if (canAutoClose && !(e.key === "$" && val[s - 1] === "$")) {
        e.preventDefault();
        const selected = val.slice(s, end);
        const closeCh = pairMap[e.key];
        recordEditorHistory({ force: true, kind: "auto_pair" });
        editor.value = val.slice(0, s) + e.key + selected + closeCh + val.slice(end);
        if (selected) {
          editor.setSelectionRange(s + 1, s + 1 + selected.length);
        } else {
          editor.setSelectionRange(s + 1, s + 1);
        }
        state.dirty = true;
        $("saveStatus").textContent = "未保存";
        updateLineNumbers();
        updateCursorPos();
        return;
      }
    }

    // 4. Backspace inside empty auto-closed pair removes both chars cleanly
    if (e.key === "Backspace" && s === end && s > 0) {
      const prevCh = val[s - 1];
      const nextCh = val[s];
      if (pairMap[prevCh] && pairMap[prevCh] === nextCh && !isEscapedChar(val, s - 1)) {
        e.preventDefault();
        recordEditorHistory({ force: true, kind: "auto_pair_del" });
        editor.value = val.slice(0, s - 1) + val.slice(s + 1);
        editor.setSelectionRange(s - 1, s - 1);
        state.dirty = true;
        $("saveStatus").textContent = "未保存";
        updateLineNumbers();
        updateCursorPos();
        return;
      }
    }
  });

  // Global keyboard shortcuts (using e.code so Option/Alt & Chinese IME never break shortcuts)
  window.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && !e.altKey && e.code === "KeyZ") {
      const active = document.activeElement;
      const inOtherInput = active && active !== editor && (active.tagName === "INPUT" || active.tagName === "TEXTAREA");
      if (!inOtherInput) {
        e.preventDefault();
        if (e.shiftKey) performEditorRedo();
        else performEditorUndo();
        return;
      }
    } else if (!IS_MAC && e.ctrlKey && !e.shiftKey && !e.altKey && e.code === "KeyY") {
      const active = document.activeElement;
      const inOtherInput = active && active !== editor && (active.tagName === "INPUT" || active.tagName === "TEXTAREA");
      if (!inOtherInput) {
        e.preventDefault();
        performEditorRedo();
        return;
      }
    }
    if ((e.metaKey || e.ctrlKey) && e.code === "KeyF") {
      e.preventDefault();
      if (e.shiftKey && window.HachimitexPro && typeof window.HachimitexPro.openGlobalSearch === "function") {
        window.HachimitexPro.openGlobalSearch();
      } else {
        openFindBar(Boolean(e.altKey));
      }
    } else if (!IS_MAC && e.ctrlKey && !e.shiftKey && e.code === "KeyH") {
      e.preventDefault();
      openFindBar(true);
    } else if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.code === "KeyB") {
      e.preventDefault();
      runCompile();
    } else if ((e.metaKey || e.ctrlKey) && e.code === "KeyS") {
      e.preventDefault();
      saveCurrentFile(false);
    } else if ((e.metaKey || e.ctrlKey) && e.code === "KeyJ") {
      e.preventDefault();
      syncTexToPdf();
    } else if ((e.metaKey || e.ctrlKey) && e.code === "KeyK") {
      e.preventDefault();
      openBibSearchModal();
    } else if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.code === "KeyO") {
      e.preventDefault();
      openProjectHubModal("papers");
    } else if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.code === "KeyL") {
      e.preventDefault();
      window.HachimitexAgent?.toggleDrawer?.();
    } else if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.code === "KeyI") {
      e.preventDefault();
      window.HachimitexAgent?.openInlineEdit?.();
    } else if ((e.metaKey || e.ctrlKey) && e.code === "Comma") {
      e.preventDefault();
      openSettingsModal();
    } else if ((e.metaKey || e.ctrlKey) && e.code === "Slash") {
      e.preventDefault();
      openHelpModal();
    } else if ((e.metaKey || e.ctrlKey) && e.code === "Backslash") {
      e.preventDefault();
      toggleSidebar();
    } else if ((e.altKey && e.code === "KeyT") || ((e.metaKey || e.ctrlKey) && e.shiftKey && e.code === "KeyE")) {
      e.preventDefault();
      translateParagraph();
    } else if (e.key === "Escape") {
      if (window.HachimitexAgent?.isInlineEditOpen?.()) window.HachimitexAgent.closeInlineEdit();
      else if (state.acState.open) closeAutocomplete();
      else if (state.findState.open) closeFindBar();
      else closeParaTransCard();
    }
  });

  $("projectSelect").addEventListener("change", async (e) => {
    const val = e.target.value;
    if (!val) return;
    if (val && val.startsWith("ws::")) {
      const folder = val.slice("ws::".length);
      const paper = (state.ghWorkspacePapers || []).find((p) => p.folder === folder);
      if (paper) {
        try {
          await openWorkspacePaperDirectly(paper);
        } catch (err) {
          showToast(err.message, 4500);
          renderProjectSelector();
        }
      }
      return;
    }
    await selectProject(val);
    await runCompile();
  });

  if ($("btnProjectHub")) {
    $("btnProjectHub").addEventListener("click", () => openProjectHubModal("papers"));
  }
  document.querySelectorAll("#projHubTabs .seg-btn").forEach((b) => {
    b.addEventListener("click", () => {
      state.activeProjHubTab = b.dataset.hubtab;
      document.querySelectorAll("#projHubTabs .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
      renderProjectHubList();
    });
  });
  if ($("projHubSearch")) {
    $("projHubSearch").addEventListener("input", () => renderProjectHubList());
  }
  if ($("btnProjHubLogin")) {
    $("btnProjHubLogin").addEventListener("click", async () => {
      closeModal("modalProjectHub");
      openModal("modalSync");
      await refreshGitHubStatus();
      startGitHubWebLogin();
    });
  }
  if ($("btnProjHubNewBlank")) {
    $("btnProjHubNewBlank").addEventListener("click", () => createBlankProject());
  }
  if ($("btnProjHubTemplates")) {
    $("btnProjHubTemplates").addEventListener("click", () => {
      closeModal("modalProjectHub");
      $("btnNewProject").click();
    });
  }
  if ($("btnEmptyNewBlank")) {
    $("btnEmptyNewBlank").addEventListener("click", () => createBlankProject());
  }
  if ($("btnEmptyOpenTemplates")) {
    $("btnEmptyOpenTemplates").addEventListener("click", () => $("btnNewProject").click());
  }
  if ($("btnEmptyOpenFolder")) {
    $("btnEmptyOpenFolder").addEventListener("click", () => $("btnOpenFolder").click());
  }
  if ($("btnEmptyOpenCloud")) {
    $("btnEmptyOpenCloud").addEventListener("click", () => {
      if (state.github && state.github.logged_in) {
        openProjectHubModal("cloud_only");
      } else {
        openModal("modalSync");
        refreshGitHubStatus();
      }
    });
  }
  if ($("btnProjHubOpenFolder")) {
    $("btnProjHubOpenFolder").addEventListener("click", () => {
      closeModal("modalProjectHub");
      $("btnOpenFolder").click();
    });
  }
  if ($("btnProjHubImportUrl")) {
    $("btnProjHubImportUrl").addEventListener("click", () => {
      importStandaloneRepoByUrl($("projHubImportUrl") ? $("projHubImportUrl").value : "", $("btnProjHubImportUrl"));
    });
  }
  if ($("btnProjHubSyncAll")) {
    $("btnProjHubSyncAll").addEventListener("click", async () => {
      const btn = $("btnProjHubSyncAll");
      btn.disabled = true;
      btn.textContent = "同步中…";
      try {
        if (state.github && state.github.logged_in) {
          const syncRes = await api("POST", "/api/github/sync-all", {});
          await refreshProjects();
          await refreshGitHubRepos({ silent: true, syncLocal: true });
          renderProjectHubList();
          const pulled = (syncRes.pulled || []).length;
          showToast(pulled > 0 ? `✅ 已同步云端空间并刷新全部论文` : "✅ 已刷新专属云端论文空间");
          if (state.currentProject) {
            await loadFile(state.currentFile);
            await runCompile();
          }
        } else {
          await refreshProjects();
          renderProjectHubList();
          showToast("已刷新本机项目列表（登录 GitHub 可同步云端空间）");
        }
      } catch (err) {
        showToast(err.message, 3800);
      } finally {
        btn.disabled = false;
        btn.textContent = "刷新并同步云端";
      }
    });
  }

  $("btnCompile").addEventListener("click", runCompile);
  if ($("btnFind")) $("btnFind").addEventListener("click", () => openFindBar(false));
  if ($("btnUndo")) $("btnUndo").addEventListener("click", performEditorUndo);
  if ($("btnRedo")) $("btnRedo").addEventListener("click", performEditorRedo);
  $("btnSave").addEventListener("click", () => saveCurrentFile(false));

  // Find & Replace Bar controls
  $("btnToggleReplaceRow").addEventListener("click", () => {
    setReplaceRowOpen($("replaceRow").classList.contains("hidden"));
  });
  $("findInput").addEventListener("input", () => computeFindMatches(true));
  $("findInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      navigateFindMatch(e.shiftKey ? -1 : 1);
    } else if (e.key === "Escape") {
      e.preventDefault();
      closeFindBar();
    }
  });
  $("replaceInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      replaceCurrentMatch();
    } else if (e.key === "Escape") {
      e.preventDefault();
      closeFindBar();
    }
  });
  $("btnFindCase").addEventListener("click", () => {
    state.findState.caseSensitive = !state.findState.caseSensitive;
    $("btnFindCase").classList.toggle("active", state.findState.caseSensitive);
    computeFindMatches(true);
  });
  $("btnFindRegex").addEventListener("click", () => {
    state.findState.regex = !state.findState.regex;
    $("btnFindRegex").classList.toggle("active", state.findState.regex);
    computeFindMatches(true);
  });
  $("btnFindPrev").addEventListener("click", () => navigateFindMatch(-1));
  $("btnFindNext").addEventListener("click", () => navigateFindMatch(1));
  $("btnCloseFind").addEventListener("click", closeFindBar);
  $("btnReplaceOne").addEventListener("click", replaceCurrentMatch);
  $("btnReplaceAll").addEventListener("click", replaceAllMatches);
  $("btnFixAll").addEventListener("click", applyAllFixes);
  $("btnBibSearch").addEventListener("click", () => openBibSearchModal());
  $("btnTranslatePara").addEventListener("click", () => translateParagraph());
  $("btnJumpToPdf").addEventListener("click", () => syncTexToPdf());
  if ($("btnAiPolish")) $("btnAiPolish").addEventListener("click", runAiPolish);

  // Floating Paragraph Translation Card controls
  $("btnCloseParaTrans").addEventListener("click", closeParaTransCard);
  if ($("btnToggleParaMath")) {
    $("btnToggleParaMath").addEventListener("click", () => {
      state.paraTransRenderMath = !state.paraTransRenderMath;
      if (state.lastParaTranslation) renderParaTransCard(state.lastParaTranslation);
    });
  }
  if ($("btnExpandParaTrans")) {
    $("btnExpandParaTrans").addEventListener("click", () => {
      state.paraTransExpanded = !state.paraTransExpanded;
      const card = $("paraTransCard");
      if (card) card.classList.toggle("expanded", state.paraTransExpanded);
      $("btnExpandParaTrans").dataset.tip = state.paraTransExpanded ? "还原默认大小" : "放大译文窗";
    });
  }
  $("paraTransLang").addEventListener("change", () => {
    const last = state.lastParaTranslation;
    if (last && last.file === state.currentFile) {
      translateParagraph({ offset: last.start, useSelection: false, targetLangOverride: $("paraTransLang").value });
    }
  });
  $("btnRetranslatePara").addEventListener("click", () => {
    const last = state.lastParaTranslation;
    if (last && last.file === state.currentFile) {
      translateParagraph({
        offset: last.start,
        useSelection: false,
        targetLangOverride: $("paraTransLang").value,
        forceRefresh: true,
      });
    }
  });
  $("btnCopyParaTrans").addEventListener("click", async () => {
    const last = state.lastParaTranslation;
    if (!last) return;
    try {
      await navigator.clipboard.writeText(last.translated);
      showToast("已复制段落译文到剪贴板");
    } catch {
      showToast("复制失败，请手动框选译文复制");
    }
  });

  // Paper Search & BibTeX Modal controls
  document.querySelectorAll("#bibModalTabs .seg-btn").forEach((b) => {
    b.addEventListener("click", () => switchBibModalTab(b.dataset.bibtab));
  });
  $("btnRunBibSearch").addEventListener("click", runBibSearch);
  $("bibSearchInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runBibSearch();
    }
  });
  $("bibLibFilter").addEventListener("input", renderBibLibraryList);
  $("btnOpenBibFile").addEventListener("click", async () => {
    const target = $("bibTargetFile").value || (state.bibInfo && state.bibInfo.default_bib) || "refs.bib";
    const exists = state.files.some((f) => f.path === target);
    if (exists) {
      closeModal("modalBibSearch");
      await loadFile(target);
    } else {
      showToast(`${target} 尚未创建，先在线添加一篇文献即可自动生成`);
    }
  });
  $("btnAiDiagnose").addEventListener("click", runAiDiagnose);

  $("btnInjectPkgs").addEventListener("click", async () => {
    const res = await api("POST", "/api/auto-packages", { source: editor.value });
    if (res.added && res.added.length > 0) {
      recordEditorHistory({ force: true, kind: "pre_pkgs" });
      editor.value = res.source;
      state.dirty = true;
      $("saveStatus").textContent = "未保存";
      recordEditorHistory({ force: true, kind: "pkgs" });
      updateLineNumbers();
      await runAnalyze();
      showToast(`已写入宏包：${res.added.join(", ")}`);
    }
  });

  $("btnNewFile").addEventListener("click", async () => {
    if (!state.currentProject) return;
    const name = window.prompt("输入新文件名（如 sections/method.tex 或 refs.bib）：");
    if (!name || !name.trim()) return;
    await api("PUT", `/api/projects/${encodeURIComponent(state.currentProject.id)}/file`, {
      path: name.trim(),
      content: name.endsWith(".bib") ? "% BibTeX entries\n" : "% New LaTeX section\n",
    });
    await selectProject(state.currentProject.id);
    await loadFile(name.trim());
  });

  $("btnOpenFolder").addEventListener("click", async () => {
    try {
      const res = await api("POST", "/api/projects/open-folder", {});
      if (res.cancelled) return;
      await refreshProjects();
      await selectProject(res.project.id);
      showToast(`已打开本地模板文件夹：${res.project.name}`);
      await runCompile();
    } catch (err) {
      showToast(`打开文件夹失败：${err.message}`, 4000);
    }
  });

  $("btnNewProject").addEventListener("click", () => {
    if (window.HachimitexPro && typeof window.HachimitexPro.openTemplatesGallery === "function") {
      window.HachimitexPro.openTemplatesGallery();
      return;
    }
    $("newProjName").value = "";
    const loggedIn = Boolean(state.github && state.github.logged_in);
    if ($("newProjSyncWsRow")) $("newProjSyncWsRow").classList.toggle("hidden", !loggedIn);
    openModal("modalNewProj");
  });

  // Auto-Compile toggle (1.5s idle debounce, persisted in localStorage)
  if ($("chkAutoCompile")) {
    try {
      state.autoCompileEnabled = localStorage.getItem("hachimitex_auto_compile") === "1";
    } catch {
      state.autoCompileEnabled = false;
    }
    $("chkAutoCompile").checked = state.autoCompileEnabled;
    if ($("lblAutoCompile")) {
      $("lblAutoCompile").dataset.tip = state.autoCompileEnabled ? "自动编译：开" : "自动编译：关";
    }
    $("chkAutoCompile").addEventListener("change", () => {
      state.autoCompileEnabled = $("chkAutoCompile").checked;
      try {
        localStorage.setItem("hachimitex_auto_compile", state.autoCompileEnabled ? "1" : "0");
      } catch {}
      if ($("lblAutoCompile")) {
        $("lblAutoCompile").dataset.tip = state.autoCompileEnabled ? "自动编译：开" : "自动编译：关";
      }
      showToast(state.autoCompileEnabled ? "已开启自动编译" : "已关闭自动编译", 2000);
    });
  }

  // Explicit mid-gutter bidirectional SyncTeX arrows
  if ($("btnSyncForwardArrow")) {
    $("btnSyncForwardArrow").addEventListener("click", (e) => {
      e.stopPropagation();
      syncTexToPdf();
    });
  }
  if ($("btnSyncBackwardArrow")) {
    $("btnSyncBackwardArrow").addEventListener("click", (e) => {
      e.stopPropagation();
      const container = $("srcPages");
      const wraps = container ? Array.from(container.querySelectorAll(".pdf-page-wrap")) : [];
      if (!wraps.length) {
        showToast(adaptShortcuts("请先在高清分页视图编译一次 PDF（⌘B），或双击 PDF 任意位置回源码"));
        return;
      }
      const cRect = container.getBoundingClientRect();
      const midY = cRect.top + cRect.height * 0.42;
      const midX = cRect.left + cRect.width * 0.5;
      let targetWrap = wraps[0];
      let bestDist = Infinity;
      for (const w of wraps) {
        const r = w.getBoundingClientRect();
        const dist = midY >= r.top && midY <= r.bottom ? 0 : Math.min(Math.abs(midY - r.top), Math.abs(midY - r.bottom));
        if (dist < bestDist) {
          bestDist = dist;
          targetWrap = w;
        }
      }
      const r = targetWrap.getBoundingClientRect();
      const cy = Math.max(r.top + 30, Math.min(r.bottom - 30, midY));
      const cx = Math.max(r.left + 30, Math.min(r.right - 30, midX));
      syncPdfToTex(targetWrap, cx, cy, { translateAfter: false });
    });
  }
  $("btnConfirmNewProj").addEventListener("click", async () => {
    const btn = $("btnConfirmNewProj");
    const loggedIn = Boolean(state.github && state.github.logged_in);
    const syncWs = loggedIn && $("chkNewProjSyncWs") && $("chkNewProjSyncWs").checked;
    btn.disabled = true;
    btn.textContent = syncWs ? "创建并同步中…" : "创建中…";
    try {
      const res = await api("POST", "/api/projects/create", {
        name: $("newProjName").value.trim() || "新建论文项目",
        template_id: $("newProjTemplate").value,
        sync_to_workspace: syncWs,
      });
      closeModal("modalNewProj");
      await refreshProjects();
      if (loggedIn) await refreshGitHubRepos({ silent: true });
      await selectProject(res.project.id);
      showToast(res.workspace_note ? `✅ ${res.workspace_note}` : `已创建项目：${res.project.name}`, 3600);
      await runCompile();
    } catch (err) {
      showToast(`创建失败：${err.message}`, 4000);
    } finally {
      btn.disabled = false;
      btn.textContent = "创建项目";
    }
  });

  // Persist toolbar compiler toggles
  const saveCompilerPrefs = () =>
    api("PUT", "/api/settings", {
      compiler: {
        engine: $("engineSelect").value,
        auto_packages: $("chkAutoPkg").checked,
        bilingual_enabled: false,
        target_lang: $("targetLangSelect").value,
      },
    });
  $("chkAutoPkg").addEventListener("change", () => {
    if ($("lblAutoPkg")) {
      $("lblAutoPkg").dataset.tip = $("chkAutoPkg").checked ? "自动补宏包：开" : "自动补宏包：关";
    }
    saveCompilerPrefs();
  });
  $("engineSelect").addEventListener("change", saveCompilerPrefs);

  // Preview mode & zoom & export & Overleaf layout / Pop-out PDF
  document.querySelectorAll("#layoutModeGroup .seg-btn").forEach((b) => {
    b.addEventListener("click", () => applyLayoutMode(b.dataset.layout));
  });
  if ($("btnPopoutPdf")) $("btnPopoutPdf").addEventListener("click", openPopoutPdfWindow);
  if ($("btnPopoutPdfPane")) $("btnPopoutPdfPane").addEventListener("click", openPopoutPdfWindow);
  document.querySelectorAll("#previewModeGroup .seg-btn").forEach((b) => {
    b.addEventListener("click", () => switchPreviewMode(b.dataset.mode));
  });
  $("btnZoomIn").addEventListener("click", () => updateZoom(15));
  $("btnZoomOut").addEventListener("click", () => updateZoom(-15));
  $("btnExportPdf").addEventListener("click", async () => {
    const id = state.lastBuild && state.lastBuild.source_build && state.lastBuild.source_build.build_id;
    if (!id) return showToast("请先编译后再导出 PDF");
    const res = await api("POST", "/api/export-pdf", { build_id: id });
    showToast(`已在文件管理器中定位：${res.path}`);
  });

  // Clean Submission / arXiv .zip Exporter Modal
  $("btnExportZip").addEventListener("click", () => {
    if (!state.currentProject) return showToast("请先打开一个项目");
    $("exportZipResult").classList.add("hidden");
    $("exportZipResult").textContent = "";
    openModal("modalExportZip");
  });
  $("btnConfirmExportZip").addEventListener("click", async () => {
    if (!state.currentProject) return;
    if (state.dirty) await saveCurrentFile(true);
    const btn = $("btnConfirmExportZip");
    const box = $("exportZipResult");
    btn.disabled = true;
    btn.textContent = "打包中…";
    try {
      const bid = (state.lastBuild && state.lastBuild.source_build && state.lastBuild.source_build.build_id) || "";
      const res = await api(
        "POST",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/export-zip`,
        {
          build_id: bid,
          strip_comments: $("chkExportStripComments").checked,
          include_bbl: $("chkExportIncludeBbl").checked,
          reveal: $("chkExportReveal").checked,
        }
      );
      const kb = Math.max(1, Math.round((res.size_bytes || 0) / 1024));
      const bblNote = res.included_bbl ? " · 已附带 .bbl" : "";
      const stripNote = res.stripped_tex_count ? ` · 清理 ${res.stripped_tex_count} 个 .tex 注释` : "";
      box.className = "test-result ok";
      box.innerHTML = `✅ 已打包 ${res.file_count} 个文件（${kb} KB${stripNote}${bblNote}）：<a class="gh-repo-link" href="${escapeHtml(res.download_url)}" download="${escapeHtml(res.filename)}">${escapeHtml(res.filename)}</a>`;
      box.classList.remove("hidden");
      showToast(`已导出投稿源码包 ${res.filename}`, 3200);
    } catch (err) {
      box.className = "test-result err";
      box.textContent = err.message;
      box.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "一键打包 .zip";
    }
  });

  // Auto-Sync toggle persistence
  const saveSyncAutoPrefs = async () => {
    const updated = await api("PUT", "/api/settings", {
      sync: {
        auto_sync_on_compile: $("chkAutoSyncCompile").checked,
        auto_pull_on_open: $("chkAutoPullOpen").checked,
      },
    });
    state.settings = updated;
  };
  if ($("chkAutoSyncCompile")) $("chkAutoSyncCompile").addEventListener("change", saveSyncAutoPrefs);
  if ($("chkAutoPullOpen")) $("chkAutoPullOpen").addEventListener("change", saveSyncAutoPrefs);

  // Drawer tabs
  document.querySelectorAll(".drawer-tab").forEach((tab) => {
    tab.addEventListener("click", () => switchDrawerTab(tab.dataset.tab));
  });

  // API Settings Modal (Multi-Provider BYOK + Keychain + Connection Test)
  $("btnApiSettings").addEventListener("click", () => {
    if (state.settings) applySettingsToUI(state.settings);
    openModal("modalApi");
  });
  $("llmProvider").addEventListener("change", () => {
    populateProviderFields($("llmProvider").value);
  });
  if ($("llmModelSelect")) {
    $("llmModelSelect").addEventListener("change", () => {
      const isCustom = $("llmModelSelect").value === "__custom__";
      $("llmModel").classList.toggle("hidden", !isCustom);
      if (isCustom) {
        if ($("llmModel").value && Array.from($("llmModelSelect").options).some((o) => o.value === $("llmModel").value)) {
          $("llmModel").value = "";
        }
        $("llmModel").focus();
      } else {
        $("llmModel").value = $("llmModelSelect").value;
      }
    });
  }
  if ($("btnFetchModels")) {
    $("btnFetchModels").addEventListener("click", async () => {
      const btn = $("btnFetchModels");
      const box = $("apiTestResult");
      const prov = $("llmProvider").value;
      if (prov === "demo") return;
      const typedKey = $("llmApiKey").value.trim().replace(/^Bearer\s+/i, "").trim();
      const oldText = btn.textContent;
      btn.disabled = true;
      btn.textContent = "拉取中…";
      try {
        const res = await api("POST", "/api/llm/models", {
          provider: prov,
          api_key: typedKey,
          base_url: $("llmBaseUrl").value.trim(),
        });
        if (Array.isArray(res.models) && res.models.length > 0) {
          state.fetchedModelsByProvider[prov] = res.models;
          renderModelDropdownForProvider(prov, getSelectedLlmModel(), res.models);
        }
        if (box && res.message) {
          box.className = `test-result ${res.ok ? "ok" : "err"}`;
          box.textContent = res.message;
          box.classList.remove("hidden");
        }
      } catch (err) {
        if (box) {
          box.className = "test-result err";
          box.textContent = `拉取模型列表失败：${err.message}`;
          box.classList.remove("hidden");
        }
      } finally {
        btn.disabled = false;
        btn.textContent = oldText;
      }
    });
  }
  if ($("btnToggleApiKeyVis")) {
    $("btnToggleApiKeyVis").addEventListener("click", () => {
      const inp = $("llmApiKey");
      const show = inp.type === "password";
      inp.type = show ? "text" : "password";
      $("btnToggleApiKeyVis").textContent = show ? "隐藏" : "显示";
    });
  }
  $("btnClearApiKey").addEventListener("click", async () => {
    const prov = $("llmProvider").value;
    try {
      const updated = await api("PUT", "/api/settings", {
        llm: { provider: prov, clear_api_key: true, switch_active: false },
      });
      state.settings = updated;
      applySettingsToUI(updated);
      // Keep the user viewing the provider they just cleared
      $("llmProvider").value = prov;
      populateProviderFields(prov);
      showToast("已清除该服务商保存的 API Key");
    } catch (err) {
      showToast(`清除失败：${err.message}`, 3600);
    }
  });
  $("btnTestApi").addEventListener("click", async () => {
    const btn = $("btnTestApi");
    const box = $("apiTestResult");
    const prov = $("llmProvider").value;
    const typedKey = $("llmApiKey").value.trim().replace(/^Bearer\s+/i, "").trim();
    btn.disabled = true;
    btn.textContent = "测试中…";
    box.className = "test-result";
    box.textContent = "正在验证接口连通性与模型响应…";
    box.classList.remove("hidden");
    try {
      const res = await api("POST", "/api/llm/test", {
        provider: prov,
        model: getSelectedLlmModel(),
        base_url: $("llmBaseUrl").value.trim(),
        api_key: typedKey,
      });
      const curActiveProv = (state.settings && state.settings.llm && state.settings.llm.provider) || "demo";
      const needsSaveHint = res.ok && (Boolean(typedKey) || prov !== curActiveProv);
      box.className = `test-result ${res.ok ? "ok" : "err"}`;
      box.textContent = (res.message || (res.ok ? "连接成功" : "连接失败")) + (needsSaveHint ? "（别忘了点击「保存配置」生效）" : "");
    } catch (err) {
      box.className = "test-result err";
      box.textContent = err.message;
    } finally {
      btn.disabled = false;
      btn.textContent = "测试连接";
    }
  });
  $("btnSaveApi").addEventListener("click", async () => {
    const btn = $("btnSaveApi");
    const box = $("apiTestResult");
    const prov = $("llmProvider").value;
    const model = prov === "demo" ? "" : getSelectedLlmModel();
    const baseUrl = $("llmBaseUrl").value.trim();
    const typedKey = $("llmApiKey").value.trim().replace(/^Bearer\s+/i, "").trim();
    const prof = (state.settings && state.settings.llm && state.settings.llm.profiles && state.settings.llm.profiles[prov]) || {};
    const needsKey = prof.needs_key !== false;

    const showApiErr = (msg, focusEl = null) => {
      if (box) {
        box.className = "test-result err";
        box.textContent = msg;
        box.classList.remove("hidden");
      }
      if (focusEl) focusEl.focus();
    };

    if (prov !== "demo" && $("llmModelSelect") && $("llmModelSelect").value === "__custom__" && !model) {
      showApiErr("请输入自定义模型名称（或从上方下拉列表直接选择一个推荐模型）", $("llmModel"));
      return;
    }

    if (needsKey && !typedKey && !prof.has_key) {
      showApiErr("请先填入该服务商的 API Key（或切换回「离线学术演示 / Ollama 本地模型」）", $("llmApiKey"));
      return;
    }
    if (prov === "custom" && !baseUrl) {
      showApiErr("请填写自定义接口的 API Base URL（通常以 /v1 结尾）", $("llmBaseUrl"));
      return;
    }
    if (typedKey) {
      if (prov === "gemini" && typedKey.startsWith("sk-")) {
        showApiErr("检测到你粘贴的是 sk-... 格式密钥，但当前选择了 Google Gemini（Gemini 密钥通常以 AIza 开头）", $("llmProvider"));
        return;
      }
      if (["deepseek", "openai", "siliconflow", "openrouter"].includes(prov) && typedKey.startsWith("AIza")) {
        showApiErr("检测到你粘贴的是 Google Gemini 密钥（AIza...），请先把「服务提供商」切换为 Google Gemini", $("llmProvider"));
        return;
      }
      if (prov !== "claude" && typedKey.startsWith("sk-ant-")) {
        showApiErr("检测到你粘贴的是 Anthropic Claude 密钥（sk-ant-...），请先把「服务提供商」切换为 Anthropic Claude", $("llmProvider"));
        return;
      }
    }

    const llmPatch = { provider: prov, model, base_url: baseUrl };
    if (typedKey) llmPatch.api_key = typedKey;

    btn.disabled = true;
    try {
      const updated = await api("PUT", "/api/settings", {
        llm: llmPatch,
        compiler: {
          target_lang: $("targetLangSelect").value,
        },
      });
      state.settings = updated;
      applySettingsToUI(updated);
      closeModal("modalApi");
      const kcNote =
        updated.llm && updated.llm.key_storage === "keychain"
          ? "（Key 已存入 macOS 钥匙串）"
          : updated.llm && updated.llm.key_storage === "dpapi"
            ? "（Key 已通过 Windows DPAPI 加密）"
            : "";
      showToast(`API 配置已保存${kcNote}`);
    } catch (err) {
      showApiErr(`保存失败：${err.message}`);
    } finally {
      btn.disabled = false;
    }
  });

  // GitHub Login, Auto-Create Repo, Cloud Library & Snapshots Modal
  $("btnCloudSync").addEventListener("click", async () => {
    openModal("modalSync");
    await Promise.all([refreshGitHubStatus(), refreshSnapshots(), refreshGitStatus()]);
  });

  document.querySelectorAll("#syncSubTabs .seg-btn").forEach((b) => {
    b.addEventListener("click", () => switchSyncSubTab(b.dataset.synctab));
  });

  // GitHub Auth actions (One-Click Browser Callback + PKCE / gh CLI / PAT)
  $("btnGhWebLogin").addEventListener("click", () => startGitHubWebLogin());
  $("btnGhSaveWebConfig").addEventListener("click", () =>
    startGitHubWebLogin($("ghClientIdInput").value.trim(), $("ghProxyUrlInput").value.trim())
  );
  $("btnGhReopenAuth").addEventListener("click", () => {
    if (state.ghWebAuthorizeUrl) {
      api("POST", "/api/open-url", { url: state.ghWebAuthorizeUrl }).catch(() => {});
    }
  });
  $("btnGhCancelWebAuth").addEventListener("click", () => {
    stopGhWebPolling(true);
    showToast("已取消 GitHub 登录");
  });
  $("btnOpenGhDevSettings").addEventListener("click", () => {
    api("POST", "/api/open-url", { url: "https://github.com/settings/applications/new" }).catch(() => {});
  });
  $("btnOpenGhTokenPage").addEventListener("click", () => {
    api("POST", "/api/open-url", {
      url: "https://github.com/settings/tokens/new?description=Hachimitex%20LaTeX%20Sync&scopes=repo,read:user",
    }).catch(() => {});
  });
  $("btnGhCliLogin").addEventListener("click", async () => {
    const btn = $("btnGhCliLogin");
    btn.disabled = true;
    try {
      const res = await api("POST", "/api/github/login/gh-cli", {});
      state.github = res.github;
      renderGitHubAccountUI();
      await Promise.all([refreshGitStatus(), refreshGitHubRepos()]);
      showToast(`✅ 已通过本机 gh 登录 GitHub (@${res.github.login})`);
    } catch (err) {
      showToast(err.message, 4000);
    } finally {
      btn.disabled = false;
    }
  });
  $("btnGhPatLogin").addEventListener("click", async () => {
    const tok = $("ghPatInput").value.trim();
    if (!tok) return showToast("请粘贴 GitHub Token");
    const btn = $("btnGhPatLogin");
    btn.disabled = true;
    try {
      const res = await api("POST", "/api/github/login/token", { token: tok });
      $("ghPatInput").value = "";
      state.github = res.github;
      renderGitHubAccountUI();
      await Promise.all([refreshGitStatus(), refreshGitHubRepos()]);
      showToast(`✅ 已登录 GitHub (@${res.github.login})`);
    } catch (err) {
      showToast(err.message, 4000);
    } finally {
      btn.disabled = false;
    }
  });
  $("btnGhLogout").addEventListener("click", async () => {
    const res = await api("POST", "/api/github/logout", {});
    state.github = res.github;
    state.ghWorkspaceRepo = null;
    state.ghWorkspacePapers = [];
    state.ghRepos = [];
    renderGitHubAccountUI();
    renderProjectSelector();
    renderGitHubReposList();
    await refreshGitStatus();
    showToast("已退出 GitHub 登录");
  });

  // One-click Add Project to Dedicated Private Workspace (`hachimitex-workspace`)
  $("ghNewRepoName").addEventListener("input", () => {
    $("ghNewRepoName").dataset.userEdited = "1";
  });
  $("btnGhAutoCreate").addEventListener("click", async () => {
    if (!state.currentProject) return;
    await saveCurrentFile(true);
    const btn = $("btnGhAutoCreate");
    btn.disabled = true;
    const origLabel = btn.textContent;
    btn.textContent = "正在加入并推送…";
    try {
      const res = await api(
        "POST",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/github/add-to-workspace`,
        {
          folder_name: $("ghNewRepoName").value.trim(),
        }
      );
      await Promise.all([refreshProjects(), refreshGitStatus(), refreshSnapshots(), refreshGitHubRepos({ silent: true })]);
      $("syncStatusBox").textContent = res.message;
      showToast(`✅ ${res.message}`, 3600);
    } catch (err) {
      $("syncStatusBox").textContent = err.message;
      showToast(err.message, 4200);
    } finally {
      btn.disabled = false;
      btn.textContent = origLabel;
    }
  });
  if ($("btnGhImportUrl")) {
    $("btnGhImportUrl").addEventListener("click", () => {
      importStandaloneRepoByUrl($("ghImportRepoUrl") ? $("ghImportRepoUrl").value : "", $("btnGhImportUrl"));
    });
  }
  if ($("btnSyncOpenHub")) {
    $("btnSyncOpenHub").addEventListener("click", () => {
      closeModal("modalSync");
      openProjectHubModal("papers");
    });
  }

  // Dedicated Cloud Workspace filters
  if ($("ghRepoFilter")) $("ghRepoFilter").addEventListener("input", renderGitHubReposList);
  if ($("btnRefreshGhRepos")) $("btnRefreshGhRepos").addEventListener("click", () => refreshGitHubRepos({ syncLocal: true }));

  // Native Git Sync buttons
  $("btnGitBind").addEventListener("click", async () => {
    if (!state.currentProject) return;
    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/git/init`, {
        remote_url: $("gitRemoteUrl").value.trim(),
      });
      await refreshGitStatus();
      $("syncStatusBox").textContent = res.status.remote_url
        ? `Git 仓库就绪，已绑定远程：${res.status.remote_url}`
        : "Git 仓库已初始化并生成 LaTeX .gitignore";
      showToast("Git 仓库配置成功");
    } catch (err) {
      $("syncStatusBox").textContent = err.message;
    }
  });
  $("btnGitPush").addEventListener("click", async () => {
    if (!state.currentProject) return;
    await saveCurrentFile(true);
    try {
      const msg = $("gitCommitMsg").value.trim() || "Update from Hachimitex";
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/git/push`, {
        message: msg,
      });
      $("gitCommitMsg").value = "";
      await refreshGitStatus();
      await refreshSnapshots();
      $("syncStatusBox").textContent = res.message;
      showToast(res.pushed ? "已提交并推送到远程 Git" : "已提交到本地 Git 仓库");
    } catch (err) {
      $("syncStatusBox").textContent = err.message;
    }
  });
  $("btnGitPull").addEventListener("click", async () => {
    if (!state.currentProject) return;
    if (window.HachimitexCollab && typeof window.HachimitexCollab.runSmartPull === "function") {
      const res = await window.HachimitexCollab.runSmartPull({ recompile: true, closeCollab: false });
      if (res && res.status === "conflicts") {
        closeModal("modalSync");
      } else if (res && res.message && $("syncStatusBox")) {
        $("syncStatusBox").textContent = res.message;
      }
      return;
    }
    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/git/pull`, {});
      await loadFile(state.currentFile);
      await refreshGitStatus();
      await refreshSnapshots();
      $("syncStatusBox").textContent = res.message;
      showToast("已从远程 Git 拉取更新");
    } catch (err) {
      $("syncStatusBox").textContent = err.message;
    }
  });
  $("btnCreateSnap").addEventListener("click", async () => {
    if (!state.currentProject) return;
    await saveCurrentFile(true);
    const msg = window.prompt("快照备注：", "阶段性修改保存");
    if (msg === null) return;
    await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/snapshots`, {
      message: msg.trim() || "手动快照",
    });
    await refreshSnapshots();
    showToast("已创建本地快照");
  });

  // Apply AI Polish
  $("btnApplyAi").addEventListener("click", () => {
    if (state.pendingAiReplacement) {
      const { start, end, replacement } = state.pendingAiReplacement;
      applyTextPatch(start, end, replacement);
      state.pendingAiReplacement = null;
      closeModal("modalAiResult");
      showToast("已应用 AI 润色内容到编辑器");
    }
  });

  // Theme toggle
  $("btnTheme").addEventListener("click", () => {
    const next = document.body.classList.contains("theme-dark") ? "light" : "dark";
    applyTheme(next);
    syncSettingsThemeSegment();
  });

  // Preferences & Help / Reference Modals
  loadEditorPrefs();
  $("btnSettings").addEventListener("click", () => openSettingsModal());
  $("btnHelp").addEventListener("click", () => openHelpModal());

  document.querySelectorAll("#settingsTabs .seg-btn").forEach((b) => {
    b.addEventListener("click", () => switchSettingsTab(b.dataset.settab));
  });
  document.querySelectorAll("#helpTabs .seg-btn").forEach((b) => {
    b.addEventListener("click", () => switchHelpTab(b.dataset.helptab));
  });
  $("helpSearchInput").addEventListener("input", () => renderHelpTab(state.activeHelpTab));

  $("prefFontSize").addEventListener("change", () => {
    state.editorPrefs.fontSize = Number($("prefFontSize").value) || 13;
    saveAndApplyEditorPrefs();
  });
  $("prefTabSize").addEventListener("change", () => {
    state.editorPrefs.tabSize = Number($("prefTabSize").value) || 2;
    saveAndApplyEditorPrefs();
  });
  $("prefSyntaxHighlight").addEventListener("change", () => {
    state.editorPrefs.syntaxHighlight = $("prefSyntaxHighlight").checked;
    saveAndApplyEditorPrefs();
  });
  $("prefAutocomplete").addEventListener("change", () => {
    state.editorPrefs.autocomplete = $("prefAutocomplete").checked;
    if (!state.editorPrefs.autocomplete) closeAutocomplete();
    saveAndApplyEditorPrefs();
  });
  if ($("prefMathSnippets")) {
    $("prefMathSnippets").addEventListener("change", () => {
      state.editorPrefs.mathSnippets = $("prefMathSnippets").checked;
      saveAndApplyEditorPrefs();
      if ($("chkMathSnippetsTab")) $("chkMathSnippetsTab").checked = state.editorPrefs.mathSnippets;
    });
  }
  document.querySelectorAll("#prefThemeGroup .seg-btn").forEach((b) => {
    b.addEventListener("click", () => {
      applyTheme(b.dataset.theme);
      syncSettingsThemeSegment();
    });
  });

  $("prefEngine").addEventListener("change", () => {
    $("engineSelect").value = $("prefEngine").value;
    $("engineSelect").dispatchEvent(new Event("change"));
  });
  $("prefAutoPkg").addEventListener("change", () => {
    $("chkAutoPkg").checked = $("prefAutoPkg").checked;
    $("chkAutoPkg").dispatchEvent(new Event("change"));
  });
  $("prefTargetLang").addEventListener("change", async () => {
    $("targetLangSelect").value = $("prefTargetLang").value;
    if ($("paraTransLang")) $("paraTransLang").value = $("prefTargetLang").value;
    await api("PUT", "/api/settings", { compiler: { target_lang: $("prefTargetLang").value } });
  });
  $("prefAutoSyncCompile").addEventListener("change", () => {
    $("chkAutoSyncCompile").checked = $("prefAutoSyncCompile").checked;
    $("chkAutoSyncCompile").dispatchEvent(new Event("change"));
  });
  $("prefAutoPullOpen").addEventListener("change", () => {
    $("chkAutoPullOpen").checked = $("prefAutoPullOpen").checked;
    $("chkAutoPullOpen").dispatchEvent(new Event("change"));
  });
  if ($("prefTelemetryEnabled")) {
    $("prefTelemetryEnabled").addEventListener("change", async () => {
      const enabled = Boolean($("prefTelemetryEnabled").checked);
      try {
        const updated = await api("PUT", "/api/settings", { telemetry: { enabled } });
        state.settings = updated;
        showToast(enabled ? "已开启匿名版本统计" : "已关闭匿名版本统计（检查更新不再携带匿名设备号）");
      } catch (err) {
        showToast(`保存失败：${err.message}`);
      }
    });
  }
  $("btnSettingsOpenApi").addEventListener("click", () => {
    closeModal("modalSettings");
    $("btnApiSettings").click();
  });
  if ($("btnSettingsOpenApiGuide")) {
    $("btnSettingsOpenApiGuide").addEventListener("click", () => {
      closeModal("modalSettings");
      openHelpModal("api");
    });
  }
  if ($("btnSettingsOpenTexGuide")) {
    $("btnSettingsOpenTexGuide").addEventListener("click", () => {
      closeModal("modalSettings");
      openHelpModal("tex");
    });
  }
  if ($("btnOpenTexGuideFromEnv")) {
    $("btnOpenTexGuideFromEnv").addEventListener("click", () => openHelpModal("tex"));
  }
  if ($("btnOpenApiGuideFromModal")) {
    $("btnOpenApiGuideFromModal").addEventListener("click", () => {
      closeModal("modalApi");
      openHelpModal("api");
    });
  }
  $("btnSettingsOpenGit").addEventListener("click", () => {
    closeModal("modalSettings");
    $("btnCloudSync").click();
  });

  // In-App Check for Updates & Hot Updater
  if ($("btnUpdateNotice")) $("btnUpdateNotice").addEventListener("click", () => openUpdateModal());
  if ($("btnCheckUpdateFromSettings")) {
    $("btnCheckUpdateFromSettings").addEventListener("click", () => {
      closeModal("modalSettings");
      openUpdateModal();
    });
  }
  if ($("btnCheckUpdateFromHelp")) {
    $("btnCheckUpdateFromHelp").addEventListener("click", () => {
      closeModal("modalHelp");
      openUpdateModal();
    });
  }
  if ($("btnRunCheckUpdate")) $("btnRunCheckUpdate").addEventListener("click", () => runCheckUpdate({ silent: false }));
  if ($("btnApplyHotUpdate")) $("btnApplyHotUpdate").addEventListener("click", () => runApplyHotUpdate());
  if ($("btnRelaunchAfterUpdate")) $("btnRelaunchAfterUpdate").addEventListener("click", () => relaunchApp());
  if ($("btnUpdateOpenWebsite")) {
    $("btnUpdateOpenWebsite").addEventListener("click", async () => {
      const targetUrl = (state.updateInfo && state.updateInfo.website_url) || "https://hachimitex.pages.dev";
      try {
        await api("POST", "/api/open-url", { url: targetUrl });
      } catch {
        window.open(targetUrl, "_blank", "noopener");
      }
    });
  }

  // Modal close buttons
  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => closeModal(btn.dataset.close));
  });
}

/* ---------- Settings & Interactive LaTeX Help / Reference Manual ---------- */
function loadEditorPrefs() {
  try {
    const raw = localStorage.getItem("hachimitex_editor_prefs");
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") {
        state.editorPrefs = { ...state.editorPrefs, ...parsed };
      }
    }
  } catch {}
  applyEditorPrefs();
}

function saveAndApplyEditorPrefs() {
  try {
    localStorage.setItem("hachimitex_editor_prefs", JSON.stringify(state.editorPrefs));
  } catch {}
  applyEditorPrefs();
}

function applyEditorPrefs() {
  const fs = Math.max(11, Math.min(20, Number(state.editorPrefs.fontSize || 13)));
  const lh = Math.round(fs * 1.62);
  const ts = Number(state.editorPrefs.tabSize || 2);
  EDITOR_LINE_HEIGHT = lh;
  cachedMonoCharW = null;
  document.documentElement.style.setProperty("--editor-font-size", `${fs}px`);
  document.documentElement.style.setProperty("--editor-line-height", `${lh}px`);
  document.documentElement.style.setProperty("--editor-tab-size", String(ts));
  if ($("prefFontSize")) $("prefFontSize").value = String(fs);
  if ($("prefTabSize")) $("prefTabSize").value = String(ts);
  if ($("prefSyntaxHighlight")) $("prefSyntaxHighlight").checked = state.editorPrefs.syntaxHighlight !== false;
  if ($("prefAutocomplete")) $("prefAutocomplete").checked = state.editorPrefs.autocomplete !== false;
  if ($("prefMathSnippets")) $("prefMathSnippets").checked = state.editorPrefs.mathSnippets !== false;
  if ($("chkMathSnippetsTab")) $("chkMathSnippetsTab").checked = state.editorPrefs.mathSnippets !== false;
  renderEditorHighlight();
  positionEditorLineFlash();
}

function syncSettingsThemeSegment() {
  const cur = document.body.classList.contains("theme-dark") ? "dark" : "light";
  document.querySelectorAll("#prefThemeGroup .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.theme === cur);
  });
}

function switchSettingsTab(tabName) {
  document.querySelectorAll("#settingsTabs .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.settab === tabName);
  });
  ["editor", "workflow", "commands"].forEach((t) => {
    const el = $(`setTab-${t}`);
    if (el) el.classList.toggle("hidden", t !== tabName);
  });
  if (tabName === "commands") renderSettingsCommands();
}

function openSettingsModal(tabName = "editor") {
  applyEditorPrefs();
  syncSettingsThemeSegment();
  if ($("prefEngine")) $("prefEngine").value = $("engineSelect").value;
  if ($("prefAutoPkg")) $("prefAutoPkg").checked = $("chkAutoPkg").checked;
  if ($("prefTargetLang")) $("prefTargetLang").value = $("targetLangSelect").value;
  if ($("prefAutoSyncCompile")) $("prefAutoSyncCompile").checked = $("chkAutoSyncCompile").checked;
  if ($("prefAutoPullOpen")) $("prefAutoPullOpen").checked = $("chkAutoPullOpen").checked;
  if ($("prefTelemetryEnabled")) {
    const tel = state.settings && state.settings.telemetry;
    $("prefTelemetryEnabled").checked = !tel || tel.enabled !== false;
  }
  switchSettingsTab(tabName);
  openModal("modalSettings");
}

function executeCommandById(cmdId) {
  closeModal("modalSettings");
  closeModal("modalHelp");
  switch (cmdId) {
    case "compile": return runCompile();
    case "project_hub": return openProjectHubModal("papers");
    case "save": return saveCurrentFile(false);
    case "undo": return performEditorUndo();
    case "redo": return performEditorRedo();
    case "find": return openFindBar(false);
    case "replace": return openFindBar(true);
    case "jump_pdf": return syncTexToPdf();
    case "translate": return translateParagraph();
    case "bib": return openBibSearchModal();
    case "sidebar": return toggleSidebar();
    case "layout_lr": return applyLayoutMode("split-lr");
    case "layout_tb": return applyLayoutMode("split-tb");
    case "layout_editor": return applyLayoutMode("editor-only");
    case "layout_pdf": return applyLayoutMode("pdf-only");
    case "popout_pdf": return openPopoutPdfWindow();
    case "export_zip": return $("btnExportZip").click();
    case "global_search": return window.HachimitexPro?.openGlobalSearch?.();
    case "vision_ocr": return window.HachimitexPro?.openVisionOcrModal?.();
    case "history_diff": return window.HachimitexPro?.openHistoryDiffModal?.();
    case "health_check": return window.HachimitexPro?.openHealthCheckModal?.();
    case "templates_gallery": return window.HachimitexPro?.openTemplatesGallery?.();
    case "zotero": return (openBibSearchModal(), switchBibModalTab("zotero"));
    case "ai_drawer": return window.HachimitexAgent?.toggleDrawer?.();
    case "inline_edit": return window.HachimitexAgent?.openInlineEdit?.();
    case "autofix_loop": return window.HachimitexAgent?.runAutofixLoop?.();
    case "research_agent": return window.HachimitexAgent?.openResearchMode?.();
    case "collab": return window.HachimitexCollab?.openCollabModal?.();
    case "math_tools": return window.HachimitexMathStudio?.openMathToolsModal?.("notation");
    case "thm_graph": return window.HachimitexMathStudio?.openMathToolsModal?.("thmgraph");
    case "tikzcd_builder": return window.HachimitexMathStudio?.openMathToolsModal?.("tikzcd");
    case "math_snippets": return window.HachimitexMathStudio?.openMathToolsModal?.("snippets");
    case "beamer_frame": return window.HachimitexV07?.runBeamerFramePreview?.();
    case "journal_convert": return window.HachimitexV07?.openJournalConvertModal?.();
    case "import_project_file": return window.HachimitexV07?.openImportProjectFileModal?.();
    case "settings": return openSettingsModal();
    case "check_update": return openUpdateModal();
    case "api_guide": return openHelpModal("api");
    case "tex_guide": return openHelpModal("tex");
    case "help": return openHelpModal();
    default:
      showToast("请直接在对应区域使用该快捷键");
  }
}

function openApiModalForProvider(providerId) {
  closeModal("modalHelp");
  closeModal("modalSettings");
  openModal("modalApi");
  if ($("llmProvider") && providerId) {
    $("llmProvider").value = providerId;
    populateProviderFields(providerId);
  }
  setTimeout(() => {
    if (providerId === "ollama") {
      if ($("btnTestApi")) $("btnTestApi").focus();
    } else if ($("llmApiKey")) {
      $("llmApiKey").focus();
    }
  }, 60);
}

function renderSettingsCommands() {
  const container = $("settingsCommandList");
  const ref = window.HACHIMITEX_REF;
  if (!container || !ref) return;
  const runnable = new Set(["compile", "project_hub", "collab", "save", "undo", "redo", "find", "replace", "global_search", "ai_drawer", "inline_edit", "autofix_loop", "research_agent", "vision_ocr", "math_tools", "thm_graph", "tikzcd_builder", "math_snippets", "beamer_frame", "journal_convert", "import_project_file", "history_diff", "health_check", "templates_gallery", "zotero", "jump_pdf", "translate", "bib", "sidebar", "layout_lr", "layout_tb", "layout_editor", "layout_pdf", "popout_pdf", "export_zip", "check_update", "api_guide", "tex_guide", "help"]);
  container.innerHTML = ref.COMMANDS.map(
    (c) => `
    <div class="ref-cmd-row">
      <div class="ref-cmd-left">
        <div class="ref-cmd-title">${escapeHtml(c.title)}</div>
        <div class="ref-cmd-desc">${escapeHtml(adaptShortcuts(c.desc))}</div>
      </div>
      <div class="ref-cmd-right">
        <span class="ref-kbd">${escapeHtml(adaptShortcuts(c.shortcut))}</span>
        ${runnable.has(c.id) ? `<button class="btn btn-xs btn-subtle btn-run-cmd" data-cmd="${escapeHtml(c.id)}">执行</button>` : ""}
      </div>
    </div>`
  ).join("");
  container.querySelectorAll(".btn-run-cmd").forEach((btn) => {
    btn.addEventListener("click", () => executeCommandById(btn.dataset.cmd));
  });
}

function insertSnippetAtCursor(snippet, labelForToast = "") {
  const editor = $("codeEditor");
  const s = editor.selectionStart;
  const e = editor.selectionEnd;
  recordEditorHistory({ force: true, kind: "pre_ref_insert" });
  editor.value = editor.value.slice(0, s) + snippet + editor.value.slice(e);
  const caret = s + snippet.length;
  closeModal("modalHelp");
  editor.focus();
  editor.setSelectionRange(caret, caret);
  state.dirty = true;
  $("saveStatus").textContent = "未保存";
  recordEditorHistory({ force: true, kind: "ref_insert" });
  updateLineNumbers();
  updateCursorPos();
  scheduleAnalyze();
  showToast(labelForToast ? `已插入 ${labelForToast}` : "已插入到当前光标处", 2200);
}

async function injectPackageIntoPreamble(pkgName, usepkgSnippet) {
  if (!state.currentFile.endsWith(".tex")) {
    showToast("请先切换到 .tex 文件再写入宏包");
    return;
  }
  const editor = $("codeEditor");
  const val = editor.value;
  const alreadyRe = new RegExp(`\\\\usepackage(?:\\[[^\\]]*\\])?\\{[^}]*\\b${pkgName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b[^}]*\\}`);
  if (alreadyRe.test(val)) {
    showToast(`导言区已包含宏包 ${pkgName}`, 2400);
    return;
  }

  let insertPos = 0;
  const begDoc = val.indexOf("\\begin{document}");
  if (begDoc !== -1) {
    insertPos = begDoc;
  } else {
    const mCls = val.match(/\\documentclass(?:\[[^\]]*\])?\{[^}]+\}\s*\n?/);
    insertPos = mCls ? mCls.index + mCls[0].length : 0;
  }
  const prefix = insertPos > 0 && val[insertPos - 1] !== "\n" ? "\n" : "";
  const lineToInsert = `${prefix}${usepkgSnippet}\n`;

  recordEditorHistory({ force: true, kind: "pre_ref_pkg" });
  editor.value = val.slice(0, insertPos) + lineToInsert + val.slice(insertPos);
  state.dirty = true;
  $("saveStatus").textContent = "未保存";
  recordEditorHistory({ force: true, kind: "ref_pkg" });
  updateLineNumbers();
  await runAnalyze();
  showToast(`✅ 已写入导言区：${usepkgSnippet}`, 2800);
}

function openHelpModal(tabName = null) {
  if (tabName) state.activeHelpTab = tabName;
  if ($("helpSearchInput")) $("helpSearchInput").value = "";
  switchHelpTab(state.activeHelpTab || "guide");
  openModal("modalHelp");
  if ($("helpSearchInput")) $("helpSearchInput").focus();
}

function switchHelpTab(tabName) {
  state.activeHelpTab = tabName;
  document.querySelectorAll("#helpTabs .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.helptab === tabName);
  });
  renderHelpTab(tabName);
}

function renderHelpTab(tabName) {
  const body = $("helpTabBody");
  const ref = window.HACHIMITEX_REF;
  if (!body || !ref) return;
  const kw = ($("helpSearchInput") ? $("helpSearchInput").value : "").trim().toLowerCase();

  if (tabName === "guide") {
    const guides = ref.QUICK_GUIDE.filter((g) => !kw || `${g.step} ${g.title} ${g.desc}`.toLowerCase().includes(kw));
    const cmds = ref.COMMANDS.filter((c) => !kw || `${c.title} ${c.desc} ${c.shortcut}`.toLowerCase().includes(kw));
    let html = "";
    if (guides.length) {
      html += `<div class="ref-group-title">核心工作流快速上手</div><div class="ref-guide-grid">` +
        guides
          .map(
            (g) => `
            <div class="ref-guide-card">
              <div class="ref-guide-step">${escapeHtml(g.step)}</div>
              <h4>${escapeHtml(adaptShortcuts(g.title))}</h4>
              <p>${escapeHtml(adaptShortcuts(g.desc))}</p>
            </div>`
          )
          .join("") +
        `</div>`;
    }
    if (cmds.length) {
      html += `<div class="ref-group-title">全部快捷键与指令</div><div class="ref-cmd-list" style="max-height:none;">` +
        cmds
          .map(
            (c) => `
            <div class="ref-cmd-row">
              <div class="ref-cmd-left">
                <div class="ref-cmd-title">${escapeHtml(c.title)}</div>
                <div class="ref-cmd-desc">${escapeHtml(adaptShortcuts(c.desc))}</div>
              </div>
              <div class="ref-cmd-right">
                <span class="ref-kbd">${escapeHtml(adaptShortcuts(c.shortcut))}</span>
              </div>
            </div>`
          )
          .join("") +
        `</div>`;
    }
    body.innerHTML = html || `<div class="muted-hint">未找到匹配的指引或指令。</div>`;
    return;
  }

  if (tabName === "api") {
    const apiGuide = ref.API_GUIDE;
    if (!apiGuide) {
      body.innerHTML = `<div class="muted-hint">暂无 API 教程数据。</div>`;
      return;
    }
    const providers = apiGuide.providers.filter((p) => {
      if (!kw) return true;
      const hay = `${p.id} ${p.name} ${p.badge} ${p.model} ${p.baseUrl} ${p.cost} ${p.network} ${p.tip} ${p.steps.join(" ")} ${p.urls.map((u) => `${u.label} ${u.url}`).join(" ")}`.toLowerCase();
      return hay.includes(kw);
    });
    const faqs = apiGuide.faq.filter((f) => !kw || `${f.q} ${f.a}`.toLowerCase().includes(kw));

    let html = "";
    if (!kw) {
      html += `
        <div class="api-guide-banner">
          <h4>${escapeHtml(apiGuide.introTitle)}</h4>
          <p>${escapeHtml(apiGuide.introDesc)}</p>
        </div>`;
    }

    if (providers.length) {
      html += `<div class="ref-group-title">主流模型 API 获取与配置步骤（小白照做即可）</div><div class="api-guide-list">` +
        providers
          .map((p) => {
            const badgeCls =
              p.badgeTone === "ok"
                ? "badge badge-ok"
                : p.badgeTone === "accent"
                  ? "api-badge-accent"
                  : "badge badge-muted";
            const urlsHtml = p.urls
              .map(
                (u) => `
                <span class="api-url-pill">
                  <a class="api-url-link" href="${escapeHtml(u.url)}" target="_blank" rel="noopener">${escapeHtml(u.label)} ↗</a>
                  <span class="api-url-raw">${escapeHtml(u.url.replace(/^https?:\/\//, ""))}</span>
                  <button type="button" class="api-copy-btn" data-copy="${escapeHtml(u.url)}">复制</button>
                </span>`
              )
              .join("");
            const cliHtml = p.cliCommand
              ? `<div class="api-cli-row"><code>${escapeHtml(p.cliCommand)}</code><button type="button" class="api-copy-btn" data-copy="${escapeHtml(p.cliCommand)}">复制命令</button></div>`
              : "";
            const stepsHtml = p.steps.map((st) => `<li>${escapeHtml(adaptShortcuts(st))}</li>`).join("");
            return `
              <div class="api-guide-card">
                <div class="api-guide-head">
                  <div class="api-guide-title-row">
                    <span class="api-guide-title">${escapeHtml(p.name)}</span>
                    <span class="${badgeCls}">${escapeHtml(p.badge)}</span>
                  </div>
                  <button type="button" class="btn btn-xs btn-primary btn-api-quick-setup" data-provider="${escapeHtml(p.id)}">一键填入并去配置 →</button>
                </div>
                <div class="api-guide-meta">
                  <div><strong>推荐模型：</strong><code>${escapeHtml(p.model)}</code></div>
                  <div><strong>网络要求：</strong>${escapeHtml(p.network)}</div>
                  <div><strong>费用参考：</strong>${escapeHtml(p.cost)}</div>
                  <div><strong>Base URL：</strong><code>${escapeHtml(p.baseUrl)}</code></div>
                </div>
                <div class="api-url-list">${urlsHtml}</div>
                ${cliHtml}
                <ol class="api-guide-steps">${stepsHtml}</ol>
                <div class="ref-card-tip">小贴士：${escapeHtml(p.tip)}</div>
              </div>`;
          })
          .join("") +
        `</div>`;
    }

    if (faqs.length) {
      html += `<div class="ref-group-title">新手常见报错 10 秒排查</div><div class="ref-card-grid">` +
        faqs
          .map(
            (f) => `
            <div class="ref-card">
              <div class="ref-card-title">${escapeHtml(f.q)}</div>
              <div class="ref-card-desc">${escapeHtml(adaptShortcuts(f.a))}</div>
            </div>`
          )
          .join("") +
        `</div>`;
    }

    body.innerHTML = html || `<div class="muted-hint">未找到匹配的 API 配置说明，试试搜索 DeepSeek、Gemini 或 Ollama。</div>`;
    body.querySelectorAll(".btn-api-quick-setup").forEach((btn) => {
      btn.addEventListener("click", () => openApiModalForProvider(btn.dataset.provider));
    });
    body.querySelectorAll(".api-copy-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const txt = btn.dataset.copy || "";
        try {
          await navigator.clipboard.writeText(txt);
          const old = btn.textContent;
          btn.textContent = "已复制";
          setTimeout(() => (btn.textContent = old), 1500);
          showToast(`已复制：${txt}`, 1800);
        } catch {
          showToast(`请手动复制：${txt}`, 2600);
        }
      });
    });
    return;
  }

  if (tabName === "tex") {
    const texGuide = ref.TEX_GUIDE;
    if (!texGuide) {
      body.innerHTML = `<div class="muted-hint">暂无 TeX 引擎指南。</div>`;
      return;
    }
    const eng = state.engines || {};
    const hasFull = Boolean(eng.xelatex || eng.pdflatex || eng.lualatex);
    const hasTec = Boolean(eng.tectonic);
    const statusText = hasFull
      ? `✅ 本机已安装完整 TeX 引擎（${["xelatex", "pdflatex", "lualatex"].filter((k) => eng[k]).join(" / ")}）${hasTec ? "，且同时具备内置 Tectonic" : ""}，可直接离线编译各类论文。`
      : hasTec
        ? "✅ 已就绪（免安装开箱模式）：当前使用内置 Tectonic 编译引擎，无需装 MiKTeX / MacTeX 即可编译 PDF；首次编译某模板需联网按需缓存宏包。"
        : "⚠️ 当前未检测到 TeX 编译器，请按下方系统选择 MiKTeX（Windows）或 MacTeX（macOS），或下载官方带内置 Tectonic 的正式版安装包。";

    const opts = texGuide.options.filter((o) => {
      if (!kw) return true;
      return `${o.name} ${o.badge} ${o.os} ${o.size} ${o.tip} ${o.steps.join(" ")} ${o.cliCommand || ""}`.toLowerCase().includes(kw);
    });

    let html = `
      <div class="api-guide-banner">
        <h4>当前本机引擎检测状态</h4>
        <p>${escapeHtml(statusText)}</p>
      </div>`;
    if (!kw) {
      html += `
        <div class="ref-card" style="margin-bottom:12px;">
          <div class="ref-card-title">${escapeHtml(texGuide.introTitle)}</div>
          <div class="ref-card-desc">${escapeHtml(texGuide.introDesc)}</div>
        </div>`;
    }
    html += `<div class="ref-group-title">各平台 TeX 引擎方案（推荐按需选择）</div><div class="api-guide-list">` +
      opts
        .map((o) => {
          const badgeCls =
            o.badgeTone === "ok"
              ? "badge badge-ok"
              : o.badgeTone === "accent"
                ? "api-badge-accent"
                : "badge badge-muted";
          const urlsHtml = (o.urls || [])
            .map(
              (u) => `
              <span class="api-url-pill">
                <a class="api-url-link" href="${escapeHtml(u.url)}" target="_blank" rel="noopener">${escapeHtml(u.label)} ↗</a>
                <span class="api-url-raw">${escapeHtml(u.url.replace(/^https?:\/\//, ""))}</span>
                <button type="button" class="api-copy-btn" data-copy="${escapeHtml(u.url)}">复制</button>
              </span>`
            )
            .join("");
          const cliHtml = o.cliCommand
            ? `<div class="api-cli-row"><code>${escapeHtml(o.cliCommand)}</code><button type="button" class="api-copy-btn" data-copy="${escapeHtml(o.cliCommand)}">复制安装命令</button></div>`
            : "";
          const stepsHtml = o.steps.map((st) => `<li>${escapeHtml(adaptShortcuts(st))}</li>`).join("");
          return `
            <div class="api-guide-card">
              <div class="api-guide-head">
                <div class="api-guide-title-row">
                  <span class="api-guide-title">${escapeHtml(o.name)}</span>
                  <span class="${badgeCls}">${escapeHtml(o.badge)}</span>
                </div>
              </div>
              <div class="api-guide-meta">
                <div><strong>适用系统：</strong>${escapeHtml(o.os)}</div>
                <div><strong>体积说明：</strong>${escapeHtml(o.size)}</div>
              </div>
              <div class="api-url-list">${urlsHtml}</div>
              ${cliHtml}
              <ol class="api-guide-steps">${stepsHtml}</ol>
              <div class="ref-card-tip">建议：${escapeHtml(o.tip)}</div>
            </div>`;
        })
        .join("") +
      `</div>`;

    body.innerHTML = html || `<div class="muted-hint">未找到匹配的 TeX 引擎说明。</div>`;
    body.querySelectorAll(".api-copy-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const txt = btn.dataset.copy || "";
        try {
          await navigator.clipboard.writeText(txt);
          const old = btn.textContent;
          btn.textContent = "已复制";
          setTimeout(() => (btn.textContent = old), 1500);
          showToast(`已复制：${txt}`, 1800);
        } catch {
          showToast(`请手动复制：${txt}`, 2600);
        }
      });
    });
    return;
  }

  if (tabName === "symbols") {
    let html = "";
    for (const grp of ref.SYMBOL_GROUPS) {
      const items = grp.items.filter(
        (it) => !kw || `${grp.group} ${it.glyph} ${it.code} ${it.name}`.toLowerCase().includes(kw)
      );
      if (!items.length) continue;
      html += `<div class="ref-group-title">${escapeHtml(grp.group)}</div><div class="ref-sym-grid">` +
        items
          .map(
            (it) => `
            <button type="button" class="ref-sym-tile" data-code="${escapeHtml(it.code)}" title="点击插入 ${escapeHtml(it.code)}">
              <span class="ref-sym-glyph">${escapeHtml(it.glyph)}</span>
              <span class="ref-sym-code">${escapeHtml(it.code.trim())}</span>
              <span class="ref-sym-name">${escapeHtml(it.name)}</span>
            </button>`
          )
          .join("") +
        `</div>`;
    }
    body.innerHTML = html || `<div class="muted-hint">未找到匹配的数学符号，换个英文命令或中文名称试试。</div>`;
    body.querySelectorAll(".ref-sym-tile").forEach((btn) => {
      btn.addEventListener("click", () => insertSnippetAtCursor(btn.dataset.code, btn.dataset.code.trim()));
    });
    return;
  }

  if (tabName === "syntax") {
    const tpls = ref.SYNTAX_TEMPLATES.filter((t) => !kw || `${t.title} ${t.desc} ${t.code}`.toLowerCase().includes(kw));
    if (!tpls.length) {
      body.innerHTML = `<div class="muted-hint">未找到匹配的语法模板。</div>`;
      return;
    }
    body.innerHTML =
      `<div class="ref-card-grid">` +
      tpls
        .map(
          (t, idx) => `
          <div class="ref-card">
            <div class="ref-card-head">
              <span class="ref-card-title">${escapeHtml(t.title)}</span>
              <button type="button" class="btn btn-xs btn-tinted btn-ref-insert-tpl" data-idx="${idx}">插入光标处</button>
            </div>
            <div class="ref-card-desc">${escapeHtml(adaptShortcuts(t.desc))}</div>
            <pre class="ref-code-pre">${escapeHtml(t.code.trimEnd())}</pre>
          </div>`
        )
        .join("") +
      `</div>`;
    body.querySelectorAll(".btn-ref-insert-tpl").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tpl = tpls[Number(btn.dataset.idx)];
        if (tpl) insertSnippetAtCursor(tpl.code, tpl.title);
      });
    });
    return;
  }

  if (tabName === "packages") {
    const pkgs = ref.PACKAGES.filter(
      (p) => !kw || `${p.pkg} ${p.cat} ${p.desc} ${p.tip} ${p.snippet}`.toLowerCase().includes(kw)
    );
    if (!pkgs.length) {
      body.innerHTML = `<div class="muted-hint">未找到匹配的宏包说明。</div>`;
      return;
    }
    body.innerHTML =
      `<div class="ref-card-grid">` +
      pkgs
        .map(
          (p, idx) => `
          <div class="ref-card">
            <div class="ref-card-head">
              <div style="display:flex;align-items:center;gap:6px;min-width:0;">
                <span class="ref-card-title" style="font-family:var(--font-mono);">${escapeHtml(p.pkg)}</span>
                <span class="badge badge-muted">${escapeHtml(p.cat)}</span>
              </div>
              <button type="button" class="btn btn-xs btn-tinted btn-ref-inject-pkg" data-idx="${idx}">写入导言区</button>
            </div>
            <div class="ref-card-desc">${escapeHtml(p.desc)}</div>
            <pre class="ref-code-pre">${escapeHtml(p.snippet)}</pre>
            <div class="ref-card-tip">注意：${escapeHtml(p.tip)}</div>
          </div>`
        )
        .join("") +
      `</div>`;
    body.querySelectorAll(".btn-ref-inject-pkg").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = pkgs[Number(btn.dataset.idx)];
        if (p) injectPackageIntoPreamble(p.pkg, p.snippet);
      });
    });
    return;
  }

  if (tabName === "errors") {
    const errs = ref.ERROR_GUIDE.filter((e) => !kw || `${e.err} ${e.cause} ${e.fix}`.toLowerCase().includes(kw));
    if (!errs.length) {
      body.innerHTML = `<div class="muted-hint">未找到匹配的报错说明。</div>`;
      return;
    }
    body.innerHTML =
      `<div class="ref-card-grid">` +
      errs
        .map(
          (e) => `
          <div class="ref-card">
            <div class="ref-card-head">
              <span class="ref-card-title" style="font-family:var(--font-mono);color:var(--err);">${escapeHtml(e.err)}</span>
            </div>
            <div class="ref-card-desc"><strong>常见原因：</strong>${escapeHtml(e.cause)}</div>
            <div class="ref-card-desc"><strong>解决方法：</strong>${escapeHtml(adaptShortcuts(e.fix))}</div>
          </div>`
        )
        .join("") +
      `</div>`;
  }
}

/* ---------- In-App Check for Updates & Lightweight Hot Updater ---------- */
function formatBytesShort(bytes) {
  const n = Number(bytes || 0);
  if (!n || n <= 0) return "约 150 KB";
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function updateTopbarUpdatePill() {
  const pill = $("btnUpdateNotice");
  const label = $("updateNoticeLabel");
  if (!pill || !label) return;
  const info = state.updateInfo;
  const pendingRestart = state.updateAppliedPendingRestart || Boolean(info && info.pending_restart);
  if (pendingRestart) {
    label.textContent = "重启";
    pill.classList.remove("hidden");
    pill.classList.add("ready-restart");
    pill.dataset.tip = "更新已就绪，点击重启";
  } else if (info && info.has_update) {
    label.textContent = info.latest_tag || "更新";
    pill.classList.remove("hidden");
    pill.classList.remove("ready-restart");
    pill.dataset.tip = `更新至 ${info.latest_tag || "新版"}`;
  } else {
    pill.classList.add("hidden");
    pill.classList.remove("ready-restart");
  }
}

function renderUpdateModal(errorMsg = "") {
  const curEl = $("updateCurrentVer");
  const latEl = $("updateLatestVer");
  const badgeEl = $("updateStatusBadge");
  const msgEl = $("updateStatusMsg");
  const notesWrap = $("updateNotesWrap");
  const notesBody = $("updateNotesBody");
  const btnCheck = $("btnRunCheckUpdate");
  const btnApply = $("btnApplyHotUpdate");
  const btnRelaunch = $("btnRelaunchAfterUpdate");
  if (!curEl || !latEl || !badgeEl || !msgEl) return;

  curEl.textContent = `v${state.appVersion || "0.9.0"}`;
  if (btnCheck) btnCheck.disabled = state.checkingUpdate || state.applyingUpdate;

  if (state.checkingUpdate) {
    latEl.textContent = "检查中…";
    badgeEl.className = "badge badge-muted";
    badgeEl.textContent = "检查中";
    msgEl.textContent = "正在连接云端更新服务器（hachimitex.pages.dev），通常不到 1 秒…";
    if (btnApply) btnApply.classList.add("hidden");
    if (btnRelaunch) btnRelaunch.classList.add("hidden");
    return;
  }

  if (errorMsg) {
    latEl.textContent = "检查失败";
    badgeEl.className = "badge badge-err";
    badgeEl.textContent = "网络异常";
    msgEl.textContent = errorMsg;
    if (btnApply) btnApply.classList.add("hidden");
    if (btnRelaunch) btnRelaunch.classList.add("hidden");
    return;
  }

  const info = state.updateInfo;
  if (!info) return;

  const latestTag = info.latest_tag || (info.latest_version ? `v${info.latest_version}` : "—");
  latEl.textContent = latestTag;

  if (info.notes && info.notes.trim()) {
    notesWrap.classList.remove("hidden");
    notesBody.textContent = info.notes.trim();
  } else {
    notesWrap.classList.add("hidden");
  }

  const pendingRestart = state.updateAppliedPendingRestart || Boolean(info.pending_restart);

  if (pendingRestart) {
    badgeEl.className = "badge badge-ok";
    badgeEl.textContent = "待重启生效";
    msgEl.textContent = `✅ 已完成增量更新至 v${info.installed_version || info.latest_version}！点击「立即重启生效」即可使用最新版本，你的本地项目、API Key 与 GitHub 登录状态全部保留。`;
    if (btnApply) btnApply.classList.add("hidden");
    if (btnRelaunch) btnRelaunch.classList.remove("hidden");
  } else if (info.has_update) {
    badgeEl.className = "badge badge-ok";
    badgeEl.textContent = "发现新版本";
    if (info.hot_update_available) {
      const sz = formatBytesShort(info.hot_update_size);
      msgEl.textContent = `发现新版本 ${latestTag}！本次支持秒级增量热更新（仅需下载 ${sz}），不用重新下载上百 MB 的完整安装包，项目与配置自动保留。`;
      if (btnApply) {
        btnApply.textContent = `一键增量更新（${sz}）`;
        btnApply.classList.remove("hidden");
        btnApply.disabled = state.applyingUpdate;
      }
    } else {
      msgEl.textContent = `发现新版本 ${latestTag}。该版本包含底层运行时升级，请点击左下角「前往官网下载完整版」覆盖安装（项目与登录信息自动保留）。`;
      if (btnApply) btnApply.classList.add("hidden");
    }
    if (btnRelaunch) btnRelaunch.classList.add("hidden");
  } else {
    badgeEl.className = "badge badge-ok";
    badgeEl.textContent = "已是最新";
    msgEl.textContent = `当前 v${state.appVersion} 已是最新正式版本，无需更新。以后每次小版本迭代均可通过此处 1 秒增量升级。`;
    if (btnApply) btnApply.classList.add("hidden");
    if (btnRelaunch) btnRelaunch.classList.add("hidden");
  }
}

function openUpdateModal() {
  openModal("modalUpdate");
  if (state.updateInfo && !state.checkingUpdate) {
    renderUpdateModal();
    // Refresh in background unless already pending restart
    if (!state.updateAppliedPendingRestart) {
      runCheckUpdate({ silent: false });
    }
  } else {
    runCheckUpdate({ silent: false });
  }
}

async function runCheckUpdate({ silent = false } = {}) {
  if (state.checkingUpdate) return;
  state.checkingUpdate = true;
  if (!silent) renderUpdateModal();
  try {
    const res = await api("GET", "/api/update/check");
    state.updateInfo = res;
    if (res.current_version) state.appVersion = res.current_version;
    if (res.pending_restart) state.updateAppliedPendingRestart = true;
    updateTopbarUpdatePill();
    if (!silent) renderUpdateModal();
  } catch (err) {
    if (!silent) {
      renderUpdateModal(`检查更新失败：${err.message}`);
    }
  } finally {
    state.checkingUpdate = false;
    if (!silent && state.updateInfo) renderUpdateModal();
  }
}

async function runApplyHotUpdate() {
  if (state.applyingUpdate) return;
  state.applyingUpdate = true;
  const btn = $("btnApplyHotUpdate");
  const msgEl = $("updateStatusMsg");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "正在下载并校验更新…";
  }
  if (msgEl) {
    msgEl.textContent = "正在通过 Cloudflare 边缘节点下载约 150 KB 增量包并进行语法完整性校验…";
  }
  try {
    const tag = (state.updateInfo && state.updateInfo.latest_tag) || "";
    const res = await api("POST", "/api/update/apply", { tag });
    state.updateAppliedPendingRestart = true;
    if (state.updateInfo) {
      state.updateInfo.pending_restart = true;
      state.updateInfo.installed_version = res.installed_version || state.updateInfo.latest_version;
      state.updateInfo.has_update = false;
    }
    updateTopbarUpdatePill();
    renderUpdateModal();
    showToast(`✅ ${res.message || "增量更新完成，重启后生效"}`, 3600);
  } catch (err) {
    if (msgEl) msgEl.textContent = `增量更新失败：${err.message}（可点击左下角前往官网下载完整版）`;
    showToast(`更新失败：${err.message}`, 4200);
  } finally {
    state.applyingUpdate = false;
    if (btn && !state.updateAppliedPendingRestart) {
      btn.disabled = false;
      const sz = formatBytesShort(state.updateInfo && state.updateInfo.hot_update_size);
      btn.textContent = `一键增量更新（${sz}）`;
    }
  }
}

async function relaunchApp() {
  if (state.dirty) {
    try { await saveCurrentFile(true); } catch {}
  }
  showToast("正在重启 Hachimitex 并加载新版本…", 3000);
  try {
    const res = await api("POST", "/api/update/relaunch", {});
    if (res && res.relaunching) return;
  } catch {}

  if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.windowControl) {
    try {
      window.webkit.messageHandlers.windowControl.postMessage("relaunch");
      return;
    } catch {}
  }
  showToast("请手动关闭并重新打开 Hachimitex，新版本即刻生效", 4500);
}

window.HachimitexApp = {
  state,
  $,
  api,
  showToast,
  escapeHtml,
  adaptShortcuts,
  openModal,
  closeModal,
  selectProject,
  loadFile,
  saveCurrentFile,
  runCompile,
  refreshProjects,
  populateTemplateDropdown,
  createBlankProject,
  updateEmptyWorkspaceState,
  renderFileList,
  renderOutlineTree,
  expandFoldsInText,
  toggleFoldProofs,
  syncPdfToTex,
  jumpToLine,
  applyTextPatch,
  recordEditorHistory,
  updateLineNumbers,
  updateCursorPos,
  runAnalyze,
  scheduleAnalyze,
  switchDrawerTab,
  openBibSearchModal,
  switchBibModalTab,
  refreshProjectBibInfo,
  insertCiteAtCursor,
  insertSnippetAtCursor,
  injectPackageIntoPreamble,
  saveAndApplyEditorPrefs,
  uploadAndInsertImageBlob,
  readBlobAsDataURL,
  renderBuildResults,
  renderPdfPane,
  broadcastPdfState,
  applySettingsToUI,
  refreshGitHubRepos,
  refreshGitStatus,
  refreshGitHubStatus,
  refreshSnapshots,
  syncTexToPdf,
  applyLayoutMode,
  getCursorLineCol,
};

window.__hachimitexOpenSettings = () => openSettingsModal("editor");
window.__hachimitexOpenHelp = () => openHelpModal();
window.__hachimitexOpenUpdate = () => openUpdateModal();

init().catch((err) => {
  console.error(err);
  showToast(`初始化失败：${err.message}`, 5000);
});
