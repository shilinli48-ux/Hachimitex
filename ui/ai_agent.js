/* Hachimitex AI Research Assistant Controller (tailored for Mathematics & Academic Writing)
 * - Right collapsible AI Drawer (⌘L) with live SSE streaming + live Token counter
 * - Targeted @context pills (@selection / @section / @errors / @bib / @file) to minimize tokens
 * - Visual Red-Del / Green-Add Diff Patch Cards with fuzzy apply, ⌘Z undo, and Apply & Recompile
 * - Floating Inline Edit Bar (⌘I)
 * - Autonomous 3-Round Self-Healing Compile Error Loop
 * - Anti-Hallucination Grounded Related Work Agent (DBLP/Crossref/arXiv/S2 -> .bib -> verified \cite{})
 * - Multimodal Image Drag/Paste into AI Drawer -> LaTeX code & Patch Card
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
    adaptShortcuts,
    loadFile,
    saveCurrentFile,
    runCompile,
    jumpToLine,
    recordEditorHistory,
    updateLineNumbers,
    updateCursorPos,
    runAnalyze,
    expandFoldsInText,
    refreshProjectBibInfo,
    readBlobAsDataURL,
    renderBuildResults,
    applySettingsToUI,
    getCursorLineCol,
  } = App;

  const agState = {
    open: false,
    mode: "chat", // "chat" | "research" | "rebuttal"
    streaming: false,
    abortCtrl: null,
    activeProjectId: "",
    history: [], // [{role, content}]
    messages: [], // rich UI messages
    activeContexts: new Set(["section"]),
    extraFiles: new Set(), // additional project files attached via +@文件
    attachedImages: [], // [{id, dataUrl, mime}]
    projectRules: "", // per-project persistent writing rules / memory
    sessionUsage: { prompt: 0, completion: 0, total: 0 },
    streamRafId: null,
    streamTargetMsg: null,
    inlineEdit: {
      open: false,
      start: 0,
      end: 0,
      original: "",
      revised: "",
      running: false,
    },
  };

  /* ---------- Token Estimation & Session Counter ---------- */
  function estTokens(text) {
    if (!text) return 0;
    let cjk = 0;
    for (let i = 0; i < text.length; i++) {
      const c = text.charCodeAt(i);
      if (c >= 0x4e00 && c <= 0x9fff) cjk++;
    }
    const other = text.length - cjk;
    return Math.max(1, Math.round(cjk * 1.15 + other * 0.28));
  }

  function renderSessionTokenPill() {
    const pill = $("aiSessionTokens");
    if (!pill) return;
    const tot = agState.sessionUsage.total || 0;
    pill.textContent = tot >= 1000 ? `${(tot / 1000).toFixed(1)}k tok` : `${tot} tok`;
    pill.dataset.tip = `本会话累计消耗：输入 ${agState.sessionUsage.prompt || 0} tok · 输出 ${agState.sessionUsage.completion || 0} tok · 共 ${tot} tok`;
  }

  function addSessionUsage(u) {
    if (!u) return;
    agState.sessionUsage.prompt += Number(u.prompt_tokens || 0);
    agState.sessionUsage.completion += Number(u.completion_tokens || 0);
    agState.sessionUsage.total += Number(u.total_tokens || 0);
    renderSessionTokenPill();
  }

  function updateModelChip() {
    const chip = $("aiModelStatusChip");
    if (!chip) return;
    const llm = (state.settings && state.settings.llm) || {};
    const prov = llm.provider || "demo";
    const label = prov === "demo" ? "离线演示" : (llm.model || prov);
    chip.textContent = `${label} ▾`;
  }

  /* ---------- Per-Project Persisted AI Chat History ---------- */
  async function persistChatForProject(projectId = null) {
    const pid = projectId || agState.activeProjectId || (state.currentProject && state.currentProject.id) || "";
    if (!pid) return;
    try {
      await api("PUT", `/api/projects/${encodeURIComponent(pid)}/ai-chat`, {
        messages: agState.messages.slice(-40),
        history: agState.history.slice(-40),
        usage: agState.sessionUsage,
      });
    } catch {}
  }

  async function onProjectChanged(projectId) {
    const nextId = String(projectId || "");
    if (agState.activeProjectId === nextId && nextId) {
      refreshContextState();
      return;
    }
    if (agState.streaming && agState.abortCtrl) {
      agState.abortCtrl.abort();
    }
    agState.activeProjectId = nextId;
    agState.extraFiles.clear();
    agState.attachedImages = [];
    agState.messages = [];
    agState.history = [];
    agState.projectRules = "";
    agState.sessionUsage = { prompt: 0, completion: 0, total: 0 };
    updateRulesIndicator();
    if ($("aiRulesPopover")) $("aiRulesPopover").classList.add("hidden");
    renderAttachedImages();
    renderExtraFilesStrip();
    renderSessionTokenPill();

    if (nextId) {
      try {
        const [chatRes, rulesRes] = await Promise.all([
          api("GET", `/api/projects/${encodeURIComponent(nextId)}/ai-chat`).catch(() => null),
          api("GET", `/api/projects/${encodeURIComponent(nextId)}/ai-rules`).catch(() => null),
        ]);
        if (agState.activeProjectId === nextId && chatRes && chatRes.ok) {
          agState.messages = Array.isArray(chatRes.messages) ? chatRes.messages : [];
          agState.history = Array.isArray(chatRes.history) ? chatRes.history : [];
          const u = chatRes.usage || {};
          agState.sessionUsage = {
            prompt: Number(u.prompt || 0),
            completion: Number(u.completion || 0),
            total: Number(u.total || 0),
          };
          renderSessionTokenPill();
        }
        if (agState.activeProjectId === nextId && rulesRes && rulesRes.ok) {
          agState.projectRules = String(rulesRes.rules || "");
          updateRulesIndicator();
        }
      } catch {}
    }
    renderMessages();
    refreshContextState();
  }

  /* ---------- Per-Project AI Writing Rules / Persistent Memory ---------- */
  function updateRulesIndicator() {
    const btn = $("btnAiRules");
    if (!btn) return;
    const has = Boolean(agState.projectRules && agState.projectRules.trim());
    btn.classList.toggle("has-rules", has);
    btn.dataset.tip = has ? "项目写作规则与记忆（已启用）" : "项目写作规则与记忆";
  }

  function toggleRulesPopover() {
    const pop = $("aiRulesPopover");
    if (!pop) return;
    const willOpen = pop.classList.contains("hidden");
    closeComposerPopovers();
    pop.classList.toggle("hidden", !willOpen);
    if (willOpen && $("aiRulesInput")) {
      $("aiRulesInput").value = agState.projectRules || "";
      $("aiRulesInput").focus();
    }
  }

  async function saveProjectRules(rulesText) {
    const pid = agState.activeProjectId || (state.currentProject && state.currentProject.id) || "";
    if (!pid) return showToast("请先打开一个项目");
    try {
      const res = await api("PUT", `/api/projects/${encodeURIComponent(pid)}/ai-rules`, { rules: rulesText });
      agState.projectRules = String((res && res.rules) || "");
      updateRulesIndicator();
      if ($("aiRulesPopover")) $("aiRulesPopover").classList.add("hidden");
      showToast(agState.projectRules ? "已保存本项目 AI 写作规则" : "已清空本项目 AI 写作规则");
    } catch (err) {
      showToast(`保存规则失败：${err.message}`, 3500);
    }
  }

  async function rememberRuleFromMessage(text) {
    const pid = agState.activeProjectId || (state.currentProject && state.currentProject.id) || "";
    if (!pid) return showToast("请先打开一个项目");
    const clean = String(text || "").trim();
    if (!clean) return;
    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(pid)}/ai-rules/append`, { rule: clean });
      agState.projectRules = String((res && res.rules) || "");
      updateRulesIndicator();
      if ($("aiRulesInput") && $("aiRulesPopover") && !$("aiRulesPopover").classList.contains("hidden")) {
        $("aiRulesInput").value = agState.projectRules;
      }
      showToast(res && res.added ? "已记住到本项目写作规则" : "该条规则已在记忆中");
    } catch (err) {
      showToast(`记住规则失败：${err.message}`, 3200);
    }
  }

  /* ---------- Quick Model Switcher & Multi-File @Subfile Popovers ---------- */
  function closeComposerPopovers() {
    if ($("aiModelPickerPopover")) $("aiModelPickerPopover").classList.add("hidden");
    if ($("aiSubfilePopover")) $("aiSubfilePopover").classList.add("hidden");
  }

  function renderExtraFilesStrip() {
    const strip = $("aiExtraFilesStrip");
    if (!strip) return;
    const files = Array.from(agState.extraFiles);
    if (files.length === 0) {
      strip.classList.add("hidden");
      strip.innerHTML = "";
      return;
    }
    strip.classList.remove("hidden");
    strip.innerHTML = files
      .map(
        (f) => `<span class="ai-extra-file-chip">@${escapeHtml(f)}<button type="button" data-rmf="${escapeHtml(f)}" title="移除">×</button></span>`
      )
      .join("");
    strip.querySelectorAll("button[data-rmf]").forEach((b) => {
      b.addEventListener("click", () => {
        agState.extraFiles.delete(b.dataset.rmf);
        renderExtraFilesStrip();
        refreshContextState();
      });
    });
  }

  function toggleSubfilePopover() {
    const pop = $("aiSubfilePopover");
    if (!pop) return;
    const willOpen = pop.classList.contains("hidden");
    closeComposerPopovers();
    if (!willOpen) return;

    const others = (state.files || []).filter(
      (f) => f.editable && f.path !== state.currentFile && /\.(tex|sty|cls|bib)$/i.test(f.path)
    );
    if (others.length === 0) {
      showToast("当前项目暂无其他可附加的 .tex / .sty 子文件");
      return;
    }
    pop.innerHTML =
      `<div class="ai-pop-head"><span>附加项目子文件到本次上下文</span><span class="muted-hint" style="padding:0;">最多 6 个</span></div>` +
      others
        .map((f) => {
          const on = agState.extraFiles.has(f.path);
          return `<button type="button" class="ai-pop-item${on ? " active" : ""}" data-sf="${escapeHtml(f.path)}">
            <span style="font-family:var(--font-mono);font-size:11.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(f.path)}</span>
            <span>${on ? "✓" : "+"}</span>
          </button>`;
        })
        .join("");
    pop.querySelectorAll("[data-sf]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = btn.dataset.sf;
        if (agState.extraFiles.has(p)) agState.extraFiles.delete(p);
        else if (agState.extraFiles.size < 6) agState.extraFiles.add(p);
        else return showToast("单次最多附加 6 个子文件");
        btn.classList.toggle("active", agState.extraFiles.has(p));
        btn.lastElementChild.textContent = agState.extraFiles.has(p) ? "✓" : "+";
        renderExtraFilesStrip();
        refreshContextState();
      });
    });
    pop.classList.remove("hidden");
  }

  function toggleModelPickerPopover() {
    const pop = $("aiModelPickerPopover");
    if (!pop) return;
    const willOpen = pop.classList.contains("hidden");
    closeComposerPopovers();
    if (!willOpen) return;

    const llm = (state.settings && state.settings.llm) || {};
    const curProv = llm.provider || "demo";
    const curModel = llm.model || "";
    const presets = llm.provider_presets || {};
    const profiles = llm.profiles || {};

    // Show providers that have a saved key (or ollama/demo) first so user can switch models in 1 click!
    const readyProvs = Object.keys(presets).filter((pid) => {
      if (pid === "demo" || pid === "ollama") return true;
      const prof = profiles[pid];
      return Boolean(prof && prof.has_key);
    });

    let html = `<div class="ai-pop-head"><span>快速切换模型</span><button type="button" id="btnAiOpenFullApi" class="ai-regen-btn" style="color:var(--primary);">配置 API…</button></div>`;
    for (const pid of readyProvs) {
      const pInfo = presets[pid] || {};
      const prof = profiles[pid] || {};
      const fetched = (state.fetchedModelsByProvider && state.fetchedModelsByProvider[pid]) || [];
      const rawModels = fetched.length > 0 ? fetched : (pInfo.models || []);
      const models = rawModels.length > 0
        ? rawModels.slice(0, 6)
        : [{ id: prof.model || pInfo.model || pid, label: pInfo.name || pid }];
      html += `<div class="ai-pop-group-label">${escapeHtml(pInfo.name || pid)}</div>`;
      for (const m of models) {
        const mid = m.id || "";
        const isActive = pid === curProv && (pid === "demo" || mid === curModel || (!curModel && mid === pInfo.model));
        html += `<button type="button" class="ai-pop-item${isActive ? " active" : ""}" data-swprov="${escapeHtml(pid)}" data-swmodel="${escapeHtml(mid)}">
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(mid || pInfo.name)}</span>
          <span>${isActive ? "✓" : ""}</span>
        </button>`;
      }
    }
    pop.innerHTML = html;
    if ($("btnAiOpenFullApi")) {
      $("btnAiOpenFullApi").addEventListener("click", () => {
        closeComposerPopovers();
        if ($("btnApiSettings")) $("btnApiSettings").click();
      });
    }
    pop.querySelectorAll("[data-swprov]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const prov = btn.dataset.swprov;
        const model = btn.dataset.swmodel;
        closeComposerPopovers();
        try {
          const updated = await api("PUT", "/api/settings", {
            llm: { provider: prov, model, switch_active: true },
          });
          state.settings = updated;
          if (typeof applySettingsToUI === "function") applySettingsToUI(updated);
          updateModelChip();
          showToast(`已切换模型：${prov === "demo" ? "离线演示" : model}`, 2200);
        } catch (err) {
          showToast(`切换模型失败：${err.message}`, 3200);
        }
      });
    });
    pop.classList.remove("hidden");
  }

  /* ---------- Drawer Open / Close (⌘L) ---------- */
  function setDrawerOpen(open, { focusInput = false } = {}) {
    agState.open = Boolean(open);
    document.body.classList.toggle("ai-drawer-open", agState.open);
    const btn = $("btnToggleAiDrawer");
    if (btn) btn.classList.toggle("active", agState.open);
    try {
      localStorage.setItem("hachimitex_ai_drawer", agState.open ? "1" : "0");
    } catch {}
    if (agState.open) {
      refreshContextState();
      updateModelChip();
      if (focusInput && $("aiInput")) setTimeout(() => $("aiInput").focus(), 90);
    }
  }

  function toggleDrawer() {
    setDrawerOpen(!agState.open, { focusInput: !agState.open });
  }

  function setAgentMode(mode) {
    agState.mode = mode === "research" ? "research" : mode === "rebuttal" ? "rebuttal" : "chat";
    document.querySelectorAll("#aiModeTabs .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.aimode === agState.mode);
    });
    const inp = $("aiInput");
    if (inp) {
      if (agState.mode === "research") {
        inp.placeholder = "输入主题，检索真实文献写入 .bib 并写综述…";
      } else if (agState.mode === "rebuttal") {
        inp.placeholder = "粘贴审稿人意见生成 Rebuttal + 论文修改补丁，或输入「模拟审稿挑刺」…";
      } else {
        inp.placeholder = "输入需求（支持整节替换），或拖入公式 / 表格截图…";
      }
    }
    if (agState.mode === "research") {
      agState.activeContexts.add("bib");
      refreshContextState();
    }
  }

  /* ---------- Targeted @Context Pills (Saves Tokens!) ---------- */
  function getEditorSelectionText() {
    const ed = $("codeEditor");
    if (!ed) return "";
    if (ed.selectionStart === ed.selectionEnd) return "";
    return ed.value.slice(ed.selectionStart, ed.selectionEnd);
  }

  function hasCompileErrorsNow() {
    const src = state.lastBuild && state.lastBuild.source_build;
    if (!src) return false;
    return !src.success || !src.has_pdf || ((src.diagnostics || []).some((d) => d.severity === "error"));
  }

  function refreshContextState() {
    const sel = getEditorSelectionText();
    const hasErr = hasCompileErrorsNow();
    const edVal = ($("codeEditor") && $("codeEditor").value) || "";

    // Smart auto-toggle @选区 when user selects code
    if (sel.trim().length > 0) {
      agState.activeContexts.add("selection");
    } else {
      agState.activeContexts.delete("selection");
    }

    document.querySelectorAll("#aiCtxPills .ai-ctx-pill[data-ctx]").forEach((pill) => {
      const k = pill.dataset.ctx;
      pill.classList.toggle("active", agState.activeContexts.has(k));
      if (k === "errors") pill.classList.toggle("has-err", hasErr);
      if (k === "selection") {
        pill.textContent = sel.trim() ? `@选区(${sel.length})` : "@选区";
      }
      if (k === "bib") {
        const cnt = ((state.bibInfo && state.bibInfo.entries) || []).length;
        pill.textContent = cnt > 0 ? `@文献(${cnt})` : "@文献";
      }
    });

    // Show +@文件 button whenever project has multiple editable text/TeX files
    const otherEditable = (state.files || []).filter(
      (f) => f.editable && f.path !== state.currentFile && /\.(tex|sty|cls|bib)$/i.test(f.path)
    );
    if ($("btnAiPickSubfiles")) {
      $("btnAiPickSubfiles").classList.toggle("hidden", otherEditable.length === 0);
      $("btnAiPickSubfiles").classList.toggle("active", agState.extraFiles.size > 0);
      $("btnAiPickSubfiles").textContent = agState.extraFiles.size > 0 ? `@文件(${agState.extraFiles.size})` : "+@文件";
    }

    // Estimate compact context token cost right now
    let est = 0;
    if (agState.activeContexts.has("selection") && sel.trim()) est += estTokens(sel.slice(0, 6000));
    if (agState.activeContexts.has("section")) est += Math.min(2200, Math.max(120, Math.round(estTokens(edVal) * 0.25)));
    if (agState.activeContexts.has("file")) est += estTokens(edVal.slice(0, 45000));
    if (agState.activeContexts.has("errors") && hasErr) est += 320;
    if (agState.activeContexts.has("bib")) est += Math.min(900, ((state.bibInfo && state.bibInfo.entries) || []).length * 24);
    est += agState.extraFiles.size * 800;
    est += agState.attachedImages.length * 280;

    if ($("aiCtxEstTokens")) {
      $("aiCtxEstTokens").textContent = `~${est} tok`;
    }
    updateModelChip();
  }

  /* ---------- Attached Multimodal Images in AI Drawer ---------- */
  function renderAttachedImages() {
    const strip = $("aiImgStrip");
    if (!strip) return;
    if (agState.attachedImages.length === 0) {
      strip.classList.add("hidden");
      strip.innerHTML = "";
      refreshContextState();
      return;
    }
    strip.classList.remove("hidden");
    strip.innerHTML = agState.attachedImages
      .map(
        (im) => `
        <div class="ai-img-chip" data-id="${escapeHtml(im.id)}">
          <img src="${im.dataUrl}" alt="截图" />
          <button type="button" data-rm="${escapeHtml(im.id)}" title="移除截图">×</button>
        </div>`
      )
      .join("");
    strip.querySelectorAll("button[data-rm]").forEach((btn) => {
      btn.addEventListener("click", () => {
        agState.attachedImages = agState.attachedImages.filter((x) => x.id !== btn.dataset.rm);
        renderAttachedImages();
      });
    });
    refreshContextState();
  }

  async function addImageFileToComposer(file) {
    if (!file) return;
    const dataUrl = await readBlobAsDataURL(file);
    agState.attachedImages.push({
      id: `img_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      dataUrl,
      mime: file.type || "image/png",
    });
    if (agState.attachedImages.length > 4) agState.attachedImages = agState.attachedImages.slice(-4);
    renderAttachedImages();
    if (!agState.open) setDrawerOpen(true, { focusInput: true });
    showToast("已附带截图到 AI 抽屉，直接发消息即可生成 LaTeX 代码", 2200);
  }

  /* ---------- Rich Message Rendering + Visual Diff Patch Cards ---------- */
  function renderDiffRowsHtml(diffObj) {
    if (!diffObj || !diffObj.hunks || diffObj.hunks.length === 0) {
      return `<div class="muted-hint" style="padding:8px;">（无行级差异）</div>`;
    }
    return diffObj.hunks
      .map((h) =>
        (h.rows || [])
          .map((r) => {
            const cls = r.kind === "eq" ? "ctx" : r.kind;
            const sign = r.kind === "del" ? "-" : r.kind === "add" ? "+" : " ";
            return `<div class="diff-line ${escapeHtml(cls)}"><span class="diff-line-sign">${sign}</span><span>${escapeHtml(r.text || "")}</span></div>`;
          })
          .join("")
      )
      .join("");
  }

  function renderProseMarkdown(rawText, isStreaming = false) {
    // Strip completed <hachimitex_patch> and <hachimitex_tool> blocks so raw XML never clutters prose
    let cleaned = String(rawText || "")
      .replace(/<hachimitex_patch[\s\S]*?<\/hachimitex_patch>/gi, "")
      .replace(/<hachimitex_tool\s+[^>]*?(?:\/>|>[\s\S]*?<\/hachimitex_tool>)/gi, "");
    const openToolIdx = cleaned.search(/<hachimitex_tool/i);
    if (openToolIdx !== -1) {
      cleaned = cleaned.slice(0, openToolIdx).trimEnd();
      if (isStreaming) {
        cleaned += (cleaned ? "\n\n" : "") + "*正在调用项目工具自主查阅资料…*";
      }
    }
    const openIdx = cleaned.search(/<hachimitex_patch/i);
    if (openIdx !== -1) {
      const patchChars = Math.max(0, cleaned.length - openIdx);
      cleaned = cleaned.slice(0, openIdx).trimEnd();
      if (isStreaming) {
        cleaned += `\n\n*正在生成代码修改补丁…（已生成 ${patchChars} 字符）*`;
      }
    }
    cleaned = cleaned.trim();
    if (!cleaned) return "";

    // Split fenced code blocks first
    const parts = cleaned.split(/(```[\w-]*\n[\s\S]*?```)/g);
    return parts
      .map((seg) => {
        if (seg.startsWith("```") && seg.endsWith("```")) {
          const body = seg.replace(/^```[\w-]*\n?/, "").replace(/\n?```$/, "");
          return `<pre class="ai-code-block">${escapeHtml(body)}</pre>`;
        }
        // Render math cleanly with HachimitexMath, plus lightweight bold & inline code
        let html =
          window.HachimitexMath && typeof window.HachimitexMath.renderLatexProse === "function"
            ? window.HachimitexMath.renderLatexProse(seg)
            : escapeHtml(seg).replace(/\n/g, "<br>");
        html = html
          .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
          .replace(/`([^`\n]+)`/g, "<code>$1</code>");
        return html;
      })
      .join("");
  }

  function applyPatchLocallyInEditor(search, replace) {
    const ed = $("codeEditor");
    if (!ed) return { ok: false, reason: "编辑器未就绪" };
    // Expand any folded proof placeholders before applying patch so section replacements match 100%
    if (state.foldedProofs && state.foldedProofs.size > 0 && typeof expandFoldsInText === "function") {
      ed.value = expandFoldsInText(ed.value);
      state.foldedProofs.clear();
    }
    const orig = ed.value;

    // Pure insertion: insert at current cursor position or before \end{document}
    if (!String(search || "").trim()) {
      const pos = ed.selectionEnd;
      const snippet = (orig && pos > 0 && orig[pos - 1] !== "\n" ? "\n" : "") + replace + "\n";
      recordEditorHistory({ force: true, kind: "pre_ai_patch" });
      ed.value = orig.slice(0, pos) + snippet + orig.slice(pos);
      const endPos = pos + snippet.length;
      ed.focus();
      ed.setSelectionRange(pos, endPos);
      state.dirty = true;
      $("saveStatus").textContent = "未保存";
      recordEditorHistory({ force: true, kind: "ai_patch" });
      updateLineNumbers();
      updateCursorPos();
      runAnalyze();
      return { ok: true, mode: "inserted_at_cursor" };
    }

    // 1. Exact match
    let idx = orig.indexOf(search);
    if (idx !== -1) {
      recordEditorHistory({ force: true, kind: "pre_ai_patch" });
      ed.value = orig.slice(0, idx) + replace + orig.slice(idx + search.length);
      ed.focus();
      ed.setSelectionRange(idx, idx + replace.length);
      state.dirty = true;
      $("saveStatus").textContent = "未保存";
      recordEditorHistory({ force: true, kind: "ai_patch" });
      updateLineNumbers();
      updateCursorPos();
      runAnalyze();
      return { ok: true, mode: "exact" };
    }

    // 2. Line-trimmed fuzzy match
    const srcLines = orig.replace(/\r\n/g, "\n").split("\n");
    const sLines = search.replace(/\r\n/g, "\n").split("\n").map((l) => l.trim()).filter(Boolean);
    if (sLines.length > 0) {
      for (let i = 0; i < srcLines.length; i++) {
        if (srcLines[i].trim() !== sLines[0]) continue;
        let j = i;
        let k = 0;
        while (j < srcLines.length && k < sLines.length) {
          if (!srcLines[j].trim()) {
            j++;
            continue;
          }
          if (srcLines[j].trim() === sLines[k]) {
            k++;
            j++;
          } else {
            break;
          }
        }
        if (k === sLines.length) {
          const repLines = replace.replace(/\r\n/g, "\n").split("\n");
          const nextLines = [...srcLines.slice(0, i), ...repLines, ...srcLines.slice(j)];
          recordEditorHistory({ force: true, kind: "pre_ai_patch" });
          ed.value = nextLines.join("\n");
          state.dirty = true;
          $("saveStatus").textContent = "未保存";
          recordEditorHistory({ force: true, kind: "ai_patch" });
          updateLineNumbers();
          updateCursorPos();
          runAnalyze();
          return { ok: true, mode: "fuzzy" };
        }
      }
    }
    return { ok: false, reason: "当前文件中未找到待替换原文（可能已修改），可点击「复制」手动粘贴" };
  }

  async function applySinglePatch(patch, { recompile = false } = {}) {
    if (!state.currentProject || !patch) return false;
    const targetFile = patch.file || state.currentFile;
    let appliedOk = false;

    if (targetFile === state.currentFile) {
      const r = applyPatchLocallyInEditor(patch.search, patch.replace);
      if (!r.ok) {
        showToast(`⚠️ ${r.reason}`, 3800);
        return false;
      }
      appliedOk = true;
      await saveCurrentFile(true);
    } else {
      try {
        await api("POST", "/api/ai/agent/apply-patch", {
          project_id: state.currentProject.id,
          file: targetFile,
          search: patch.search,
          replace: patch.replace,
        });
        appliedOk = true;
      } catch (err) {
        showToast(`应用补丁到 ${targetFile} 失败：${err.message}`, 4000);
        return false;
      }
    }

    if (appliedOk) {
      patch._applied = true;
      renderMessages();
      showToast(adaptShortcuts(`✅ 已应用修改到 ${targetFile}（按 ⌘Z 可随时撤回）`), 2800);
      if (recompile) {
        await runCompile();
      }
    }
    return appliedOk;
  }

  async function locatePatchInEditor(patch) {
    if (!patch || !state.currentProject) return;
    const targetFile = patch.file || state.currentFile;
    if (targetFile !== state.currentFile) {
      if (state.dirty) await saveCurrentFile(true);
      await loadFile(targetFile);
    }
    const ed = $("codeEditor");
    if (!ed) return;
    const text = ed.value;
    const needle = String(patch.search || "").trim();
    if (!needle) {
      jumpToLine(1, { flash: true });
      return;
    }
    let idx = text.indexOf(needle);
    if (idx === -1) {
      const firstLine = needle.split(/\r?\n/).map((l) => l.trim()).find(Boolean);
      if (firstLine) idx = text.indexOf(firstLine);
    }
    if (idx >= 0) {
      const ln = text.slice(0, idx).split("\n").length;
      jumpToLine(ln, { flash: true });
      showToast(`已定位到 ${targetFile} 第 ${ln} 行`, 1800);
    } else {
      showToast("未在当前编辑器中找到原片段（可能已被修改或折叠）", 2400);
    }
  }

  function renderWelcomeView() {
    const container = $("aiMessages");
    if (!container) return;
    container.innerHTML = `
      <div class="ai-welcome">
        <div class="ai-welcome-title">AI 数学与科研助手</div>
        <div class="ai-welcome-sub">检查证明逻辑、整节无回显替换、多文件引用、真文献调研与审稿回复。</div>
        <div class="ai-starter-list">
          <button type="button" class="ai-starter-btn" data-starter="proof_check">检查当前证明逻辑、假设条件与符号一致性</button>
          <button type="button" class="ai-starter-btn" data-starter="derive">补全公式推导与不等式放缩，规范 align 排版</button>
          <button type="button" class="ai-starter-btn" data-starter="rebuttal">模拟严苛数学期刊审稿人挑刺 / 找逻辑漏洞</button>
          <button type="button" class="ai-starter-btn" data-starter="research">检索真实数学文献写入 .bib 并梳理背景</button>
        </div>
      </div>
    `;
    container.querySelectorAll(".ai-starter-btn").forEach((b) => {
      b.addEventListener("click", () => {
        const s = b.dataset.starter;
        if (s === "proof_check") {
          setAgentMode("chat");
          sendAgentMessage("请逐行审阅当前章节的定理陈述与证明过程：检查假设条件是否充分、边界/正则性要求有无遗漏、前后数学符号与引用编号是否一致；如有笔误或可严谨化之处，请给出精确的 Diff 补丁。");
        } else if (s === "derive") {
          setAgentMode("chat");
          sendAgentMessage("请帮我检查并补全当前章节中的关键公式推导与不等式放缩步骤，使用规范的 align / aligned 排版和 \\eqref 引用，并输出可直接替换的 Diff 补丁。");
        } else if (s === "rebuttal") {
          setAgentMode("rebuttal");
          sendAgentMessage("请以顶级数学期刊资深审稿人的眼光严格审阅当前章节，按 Major Concerns（逻辑跳跃、隐含假设、反例风险）和 Minor Comments（记号与引用）逐条挑刺，并对明显笔误附带修复补丁。");
        } else if (s === "research") {
          setAgentMode("research");
          if ($("aiInput")) {
            $("aiInput").value = "请结合当前论文主题检索 5 篇代表性真实数学文献写入 .bib，并撰写一段严谨的文献背景与动机梳理补丁";
            $("aiInput").focus();
          }
        }
      });
    });
  }

  /* ---------- Zero-Jank rAF Incremental Streaming DOM Updater ---------- */
  function flushStreamingDomUpdate() {
    agState.streamRafId = null;
    const msg = agState.streamTargetMsg;
    const container = $("aiMessages");
    if (!msg || !container) return;
    const nearBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 80;

    if (msg.reasoning) {
      const thinkEl = container.querySelector('[data-stream-thinking="1"]');
      if (thinkEl) {
        const sumEl = thinkEl.querySelector("summary");
        const bodyEl = thinkEl.querySelector(".ai-thinking-body");
        if (sumEl) sumEl.textContent = `深度思考中…（${msg.reasoning.length} 字）`;
        if (bodyEl) bodyEl.textContent = msg.reasoning;
        thinkEl.classList.remove("hidden");
      }
    }

    const proseEl = container.querySelector('[data-stream-prose="1"]');
    if (proseEl) {
      proseEl.innerHTML = renderProseMarkdown(msg.content, true) || (msg.reasoning ? "正在整理结论与补丁…" : "正在思考…");
    }
    if (nearBottom) {
      container.scrollTop = container.scrollHeight;
    }
  }

  function scheduleStreamingDomUpdate(msg) {
    agState.streamTargetMsg = msg;
    if (!agState.streamRafId) {
      agState.streamRafId = requestAnimationFrame(flushStreamingDomUpdate);
    }
  }

  function renderMessages() {
    const container = $("aiMessages");
    if (!container) return;
    if (agState.messages.length === 0) {
      renderWelcomeView();
      return;
    }

    container.innerHTML = agState.messages
      .map((m, mIdx) => {
        if (m.role === "user") {
          const imgsHtml = (m.images || []).length
            ? `<div class="ai-msg-imgs">${m.images.map((im) => `<img src="${im.dataUrl}" alt="附图"/>`).join("")}</div>`
            : "";
          const ctxNote = (m.contexts || []).length
            ? `<div class="ai-msg-meta">${m.contexts.map((c) => `<span>@${escapeHtml(c)}</span>`).join("")}</div>`
            : "";
          return `<div class="ai-msg user">
            <div class="ai-user-meta-row">
              ${ctxNote}
              <button type="button" class="ai-remember-btn" data-remember-idx="${mIdx}" title="把这条要求记住为本项目 AI 写作规则">记住规则</button>
            </div>
            <div class="ai-msg-bubble">${imgsHtml}${escapeHtml(m.content).replace(/\n/g, "<br>")}</div>
          </div>`;
        }

        // Assistant message (supports live streaming, tool/paper cards, hallucination guard, diff patch cards)
        let toolsHtml = "";
        for (const t of m.tools || []) {
          const papersHtml = (t.papers || []).length
            ? `<details open><summary style="cursor:pointer;color:var(--primary);font-size:11px;">查看已核验并写入 .bib 的 ${t.papers.length} 篇真实论文</summary>
                <div style="display:flex;flex-direction:column;gap:4px;margin-top:5px;">
                  ${t.papers
                    .map(
                      (p) => `<div class="ai-verified-paper">
                        <span class="ai-verified-key">@${escapeHtml(p.cite_key || "")}</span>
                        <span> (${escapeHtml(p.year || "—")}${p.venue ? " · " + escapeHtml(p.venue) : ""})</span><br>
                        <strong>${p.url ? `<a href="${escapeHtml(p.url)}" target="_blank" rel="noopener" style="color:inherit;">${escapeHtml(p.title || "")} ↗</a>` : escapeHtml(p.title || "")}</strong>
                      </div>`
                    )
                    .join("")}
                </div>
              </details>`
            : "";
          toolsHtml += `<div class="ai-tool-card">
            <div class="ai-tool-head">
              <span>${t.done ? "✅" : "⏳"} ${escapeHtml(t.title || "")}</span>
            </div>
            ${papersHtml}
          </div>`;
        }

        const guardHtml =
          m.strippedCites && m.strippedCites.length
            ? `<div class="ai-hallucination-guard">🛡️ 防幻觉门禁已拦截并移除未在 .bib 中核验的引用：<code>${escapeHtml(m.strippedCites.join(", "))}</code></div>`
            : "";

        const proseHtml = renderProseMarkdown(m.content, Boolean(m.streaming));
        const cursorCls = m.streaming ? "ai-stream-cursor" : "";
        const isLastAssistant = !m.streaming && mIdx === agState.messages.length - 1 && !m.isAutofix;

        const hasReasoning = Boolean(m.reasoning && m.reasoning.trim());
        const thinkingHtml = m.streaming
          ? `<details class="ai-thinking-box${hasReasoning ? "" : " hidden"}" data-stream-thinking="1">
              <summary>${hasReasoning ? `深度思考中…（${m.reasoning.length} 字）` : "深度思考中…"}</summary>
              <div class="ai-thinking-body">${escapeHtml(m.reasoning || "")}</div>
            </details>`
          : hasReasoning
            ? `<details class="ai-thinking-box">
                <summary>查看深度思考过程（${m.reasoning.length} 字）</summary>
                <div class="ai-thinking-body">${escapeHtml(m.reasoning)}</div>
              </details>`
            : "";

        let truncatedHtml = "";
        let tp = m.truncatedPatch || null;
        if (!m.streaming && !tp && /<hachimitex_patch/i.test(m.content || "") && (!m.patches || m.patches.length === 0)) {
          const stripped = String(m.content || "").replace(/<hachimitex_patch[\s\S]*?<\/hachimitex_patch>/gi, "");
          const mOpen = stripped.match(/<hachimitex_patch[^>]*>([\s\S]*)$/i);
          if (mOpen) {
            let partial = (mOpen[1] || "").trim();
            if (partial.includes("===\n")) partial = partial.split("===\n", 2)[1];
            else partial = partial.replace(/^[\s\S]*?<<<REPLACE_SECTION\r?\n?/i, "");
            partial = partial.replace(/\r?\n?(?:>>>REPLACE|>>>END_SECTION)\s*$/i, "").trim();
            tp = { reason: "连接中断或未闭合", partial_code: partial };
            m.truncatedPatch = tp;
          }
        }
        if (!m.streaming && tp) {
          const partial = tp.partial_code || "";
          truncatedHtml = `<div class="ai-patch-card">
            <div class="ai-patch-head">
              <span class="ai-patch-reason">⚠️ 补丁输出被长度上限截断或未闭合（${escapeHtml(tp.reason || "请重试或分段输出")}）</span>
              <span class="badge badge-warn">未闭合</span>
            </div>
            ${partial ? `<pre class="ai-code-block" style="max-height:180px;overflow:auto;margin:6px 8px;">${escapeHtml(partial)}</pre>` : ""}
            <div class="ai-patch-actions">
              ${partial ? `<button type="button" class="btn btn-xs btn-subtle btn-copy-trunc" data-midx="${mIdx}">复制已生成代码</button>` : "<span></span>"}
              <button type="button" class="btn btn-xs btn-primary btn-continue-trunc" data-midx="${mIdx}">继续分段续写</button>
            </div>
          </div>`;
        }

        const autoCtxHtml =
          m.autoContextLabels && m.autoContextLabels.length
            ? `<div class="ai-auto-ctx-strip">${m.autoContextLabels.map((lbl) => `<span class="ai-auto-ctx-pill">${escapeHtml(lbl)}</span>`).join("")}</div>`
            : "";

        const patches = m.patches || [];
        let patchesHtml = "";
        if (patches.length > 0) {
          if (patches.length >= 2 && !m.isAutofix) {
            patchesHtml += `<div class="ai-batch-apply-bar">
              <span>共生成 ${patches.length} 处修改补丁</span>
              <button type="button" class="btn btn-xs btn-primary btn-apply-all-patches" data-midx="${mIdx}">全部应用并重编</button>
            </div>`;
          }
          patchesHtml += patches
            .map((p, pIdx) => {
              const pc = p.precheck || null;
              let pcBadge = "";
              let pcWarnHtml = "";
              if (pc) {
                if (pc.ok) {
                  pcBadge = `<span class="badge badge-ok" title="已通过 AST 语法、括号闭合与原文匹配预检">${pc.auto_repaired ? "✓ 已自修通过" : "✓ 已预检"}</span>`;
                } else {
                  const issTxt = (pc.issues || []).join("；");
                  pcBadge = `<span class="badge badge-warn" title="${escapeHtml(issTxt)}">⚠️ 预检警告</span>`;
                  if (issTxt) {
                    pcWarnHtml = `<div class="ai-patch-warn-strip">⚠️ ${escapeHtml(issTxt)}</div>`;
                  }
                }
                if (pc.ok && pc.warnings && pc.warnings.length) {
                  pcWarnHtml = `<div class="ai-patch-warn-strip">ℹ️ ${escapeHtml(pc.warnings.join("；"))}</div>`;
                }
              }
              return `
              <div class="ai-patch-card ${p._applied ? "applied" : ""}">
                <div class="ai-patch-head">
                  <span class="ai-patch-reason" title="${escapeHtml(p.reason || "")}">${p.kind === "replace_section" && p.section ? `[整节替换 · ${escapeHtml(p.section)}] ` : ""}${escapeHtml(p.reason || "代码修改补丁")}</span>
                  <div class="ai-patch-badges">
                    ${pcBadge}
                    <span class="badge ${p._applied ? "badge-ok" : "badge-muted"}">${p._applied ? "✓ 已应用" : escapeHtml(p.file || state.currentFile)}</span>
                  </div>
                </div>
                <div class="ai-patch-diff">${renderDiffRowsHtml(p.diff)}</div>
                ${pcWarnHtml}
                ${
                  m.isAutofix
                    ? ""
                    : `<div class="ai-patch-actions">
                        <div style="display:flex;gap:5px;">
                          <button type="button" class="btn btn-xs btn-subtle btn-locate-patch" data-midx="${mIdx}" data-pidx="${pIdx}">定位</button>
                          <button type="button" class="btn btn-xs btn-subtle btn-copy-patch" data-midx="${mIdx}" data-pidx="${pIdx}">复制</button>
                        </div>
                        <div style="display:flex;gap:5px;">
                          <button type="button" class="btn btn-xs btn-tinted btn-apply-patch" data-midx="${mIdx}" data-pidx="${pIdx}" ${p._applied ? "disabled" : ""}>${p._applied ? "已替换" : "应用替换"}</button>
                          <button type="button" class="btn btn-xs btn-primary btn-apply-patch-compile" data-midx="${mIdx}" data-pidx="${pIdx}">应用并重编</button>
                        </div>
                      </div>`
                }
              </div>`;
            })
            .join("");
        }

        const usageHtml = (m.usage || isLastAssistant)
          ? `<div class="ai-msg-actions-row">
              <div class="ai-msg-meta">
                ${m.usage ? `<span>${escapeHtml(m.usage.mode || "AI")}</span><span>· ↑${m.usage.prompt_tokens || 0} / ↓${m.usage.completion_tokens || 0} tok</span>${m.usage.tool_calls ? `<span>· 自主工具 ${m.usage.tool_calls} 次</span>` : ""}${m.usage.continuation_rounds ? `<span>· 自动续写 ${m.usage.continuation_rounds} 轮</span>` : ""}${m.usage.elapsed_ms ? `<span>· ${(m.usage.elapsed_ms / 1000).toFixed(1)}s</span>` : ""}` : ""}
              </div>
              ${isLastAssistant ? `<button type="button" class="ai-regen-btn" data-regen="1" title="重新生成此回答">↻ 重新生成</button>` : ""}
            </div>`
          : "";

        return `<div class="ai-msg assistant">
          ${autoCtxHtml}
          ${toolsHtml}
          ${thinkingHtml}
          ${guardHtml}
          ${proseHtml || m.streaming ? `<div class="ai-msg-bubble ${cursorCls}"${m.streaming ? ' data-stream-prose="1"' : ""}>${proseHtml || (hasReasoning ? "正在整理结论与补丁…" : "正在思考…")}</div>` : ""}
          ${patchesHtml}
          ${truncatedHtml}
          ${usageHtml}
        </div>`;
      })
      .join("");

    // Bind patch buttons
    container.querySelectorAll(".btn-apply-patch").forEach((b) => {
      b.addEventListener("click", () => {
        const msg = agState.messages[Number(b.dataset.midx)];
        const patch = msg && msg.patches && msg.patches[Number(b.dataset.pidx)];
        applySinglePatch(patch, { recompile: false });
      });
    });
    container.querySelectorAll(".btn-apply-patch-compile").forEach((b) => {
      b.addEventListener("click", () => {
        const msg = agState.messages[Number(b.dataset.midx)];
        const patch = msg && msg.patches && msg.patches[Number(b.dataset.pidx)];
        applySinglePatch(patch, { recompile: true });
      });
    });
    container.querySelectorAll(".btn-locate-patch").forEach((b) => {
      b.addEventListener("click", () => {
        const msg = agState.messages[Number(b.dataset.midx)];
        const patch = msg && msg.patches && msg.patches[Number(b.dataset.pidx)];
        locatePatchInEditor(patch);
      });
    });
    container.querySelectorAll("[data-regen]").forEach((b) => {
      b.addEventListener("click", () => regenerateLastTurn());
    });
    container.querySelectorAll("[data-remember-idx]").forEach((b) => {
      b.addEventListener("click", () => {
        const msg = agState.messages[Number(b.dataset.rememberIdx)];
        if (msg && msg.content) rememberRuleFromMessage(msg.content);
      });
    });
    container.querySelectorAll(".btn-copy-patch").forEach((b) => {
      b.addEventListener("click", async () => {
        const msg = agState.messages[Number(b.dataset.midx)];
        const patch = msg && msg.patches && msg.patches[Number(b.dataset.pidx)];
        if (!patch) return;
        try {
          await navigator.clipboard.writeText(patch.replace || "");
          showToast("已复制替换代码");
        } catch {}
      });
    });
    container.querySelectorAll(".btn-copy-trunc").forEach((b) => {
      b.addEventListener("click", async () => {
        const msg = agState.messages[Number(b.dataset.midx)];
        const code = msg && msg.truncatedPatch && msg.truncatedPatch.partial_code;
        if (!code) return;
        try {
          await navigator.clipboard.writeText(code);
          showToast("已复制截断前生成的代码");
        } catch {}
      });
    });
    container.querySelectorAll(".btn-continue-trunc").forEach((b) => {
      b.addEventListener("click", () => {
        if (agState.streaming) return;
        sendAgentMessage("请紧接着上一条未闭合的补丁末尾继续输出剩余 LaTeX 代码，并用完整闭合的 <hachimitex_patch> 给出最终可应用的修改补丁。");
      });
    });
    container.querySelectorAll(".btn-apply-all-patches").forEach((b) => {
      b.addEventListener("click", async () => {
        const msg = agState.messages[Number(b.dataset.midx)];
        if (!msg || !msg.patches) return;
        let okCnt = 0;
        for (const p of msg.patches) {
          if (!p._applied) {
            const ok = await applySinglePatch(p, { recompile: false });
            if (ok) okCnt++;
          }
        }
        if (okCnt > 0) await runCompile();
      });
    });

    container.scrollTop = container.scrollHeight;
  }

  /* ---------- Fetch SSE Stream Reader ---------- */
  async function consumeSsePost(url, body, onEvent, signal) {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
    if (!resp.ok) {
      let msg = `HTTP ${resp.status}`;
      try {
        const j = await resp.json();
        if (j && j.error) msg = j.error;
      } catch {}
      throw new Error(msg);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    let curEvent = "message";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() || "";
      for (const rawLine of lines) {
        if (rawLine.startsWith("event:")) {
          curEvent = rawLine.slice(6).trim();
        } else if (rawLine.startsWith("data:")) {
          const dataStr = rawLine.slice(5).trim();
          try {
            onEvent(curEvent, JSON.parse(dataStr));
          } catch {
            onEvent(curEvent, { raw: dataStr });
          }
        } else if (rawLine === "") {
          curEvent = "message";
        }
      }
    }
  }

  /* ---------- Send Streaming Agent Turn ---------- */
  const ICON_SEND = `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M8 12.5v-9M4.5 7 8 3.5 11.5 7"/></svg>`;
  const ICON_STOP = `<svg viewBox="0 0 16 16" fill="currentColor"><rect x="4.2" y="4.2" width="7.6" height="7.6" rx="1.5"/></svg>`;

  function setSendBtnStreaming(streaming) {
    agState.streaming = streaming;
    const btn = $("btnAiSend");
    if (!btn) return;
    btn.innerHTML = streaming ? ICON_STOP : ICON_SEND;
    btn.dataset.tip = streaming ? "停止" : "发送|Enter";
    btn.className = streaming ? "icon-btn icon-btn-sm" : "icon-btn icon-btn-sm icon-btn-primary";
  }

  function regenerateLastTurn() {
    if (agState.streaming) return;
    // Find last user message, pop trailing assistant reply + last user turn, and re-send!
    let lastUserText = "";
    while (agState.messages.length > 0 && agState.messages[agState.messages.length - 1].role === "assistant") {
      agState.messages.pop();
    }
    if (agState.messages.length > 0 && agState.messages[agState.messages.length - 1].role === "user") {
      lastUserText = agState.messages.pop().content || "";
    }
    while (agState.history.length > 0 && agState.history[agState.history.length - 1].role === "assistant") {
      agState.history.pop();
    }
    if (agState.history.length > 0 && agState.history[agState.history.length - 1].role === "user") {
      agState.history.pop();
    }
    if (lastUserText) {
      sendAgentMessage(lastUserText);
    }
  }

  async function sendAgentMessage(overridePrompt = null) {
    if (agState.streaming) {
      if (agState.abortCtrl) agState.abortCtrl.abort();
      return;
    }
    closeComposerPopovers();
    const inp = $("aiInput");
    const text = (overridePrompt !== null ? overridePrompt : (inp ? inp.value : "")).trim();
    const imgs = agState.attachedImages.slice();
    if (!text && imgs.length === 0) return;
    const finalPrompt = text || "请识别这张图片中的数学公式或实验表格，并输出可直接编译的 LaTeX 代码补丁。";

    if (overridePrompt === null && inp) inp.value = "";
    agState.attachedImages = [];
    renderAttachedImages();

    // Auto-detect @mentions typed directly in the prompt
    if (/@选区|@当前选区/.test(finalPrompt)) agState.activeContexts.add("selection");
    if (/@章节|@当前章节/.test(finalPrompt)) agState.activeContexts.add("section");
    if (/@报错|@编译报错/.test(finalPrompt)) agState.activeContexts.add("errors");
    if (/@bib|@refs\.bib/i.test(finalPrompt)) agState.activeContexts.add("bib");
    if (/@全文|@当前文件/.test(finalPrompt)) agState.activeContexts.add("file");

    const extraFilesList = Array.from(agState.extraFiles);
    const usedContexts = [...Array.from(agState.activeContexts), ...extraFilesList];
    const uiUserMsg = { role: "user", content: finalPrompt, images: imgs, contexts: usedContexts };
    agState.messages.push(uiUserMsg);
    agState.history.push({ role: "user", content: finalPrompt });

    const assistantMsg = {
      role: "assistant",
      content: "",
      reasoning: "",
      streaming: true,
      tools: [],
      patches: [],
      strippedCites: [],
      usage: null,
    };
    agState.messages.push(assistantMsg);
    renderMessages();

    setSendBtnStreaming(true);
    agState.abortCtrl = new AbortController();

    const { line } = getCursorLineCol();
    const srcBuild = state.lastBuild && state.lastBuild.source_build;
    const payload = {
      project_id: state.currentProject ? state.currentProject.id : "",
      current_file: state.currentFile,
      source: ($("codeEditor") && (typeof expandFoldsInText === "function" ? expandFoldsInText($("codeEditor").value) : $("codeEditor").value)) || "",
      cursor_line: line,
      selection: getEditorSelectionText(),
      messages: agState.history.slice(-10),
      contexts: Array.from(agState.activeContexts),
      extra_files: extraFilesList,
      mode: agState.mode,
      compile_errors: (srcBuild && srcBuild.diagnostics) || [],
      raw_log: state.lastCompileLog || "",
      images: imgs.map((im) => ({ data_base64: im.dataUrl, mime_type: im.mime })),
    };

    try {
      await consumeSsePost(
        "/api/ai/agent/stream",
        payload,
        (event, data) => {
          if (event === "context") {
            const parts = (data && Array.isArray(data.parts) ? data.parts : []).filter((pt) =>
              ["rules", "dep_chain", "macros"].includes(pt.id)
            );
            if (parts.length > 0) {
              assistantMsg.autoContextLabels = parts.map((pt) => pt.label).filter(Boolean);
              renderMessages();
            }
          } else if (event === "clear_stream_prose") {
            assistantMsg.content = "";
            scheduleStreamingDomUpdate(assistantMsg);
          } else if (event === "tool_start") {
            const existingCont =
              data.tool === "auto_continue"
                ? assistantMsg.tools.find((t) => t.tool === "auto_continue")
                : null;
            if (existingCont) {
              existingCont.done = false;
              existingCont.title = data.title || existingCont.title;
            } else {
              assistantMsg.tools.push({ tool: data.tool, title: data.title, done: false, papers: [] });
            }
            renderMessages();
          } else if (event === "tool_done") {
            const targetTool =
              data.tool === "auto_continue"
                ? assistantMsg.tools.find((t) => t.tool === "auto_continue")
                : assistantMsg.tools[assistantMsg.tools.length - 1];
            if (targetTool) {
              targetTool.done = true;
              targetTool.title = data.title || targetTool.title;
              targetTool.papers = data.papers || targetTool.papers || [];
            } else {
              assistantMsg.tools.push({ tool: data.tool, title: data.title, done: true, papers: data.papers || [] });
            }
            if ((data.papers || []).length > 0) {
              refreshProjectBibInfo().catch(() => {});
            }
            renderMessages();
          } else if (event === "reasoning") {
            assistantMsg.reasoning += data.text || "";
            scheduleStreamingDomUpdate(assistantMsg);
          } else if (event === "delta") {
            assistantMsg.content += data.text || "";
            scheduleStreamingDomUpdate(assistantMsg);
          } else if (event === "usage") {
            assistantMsg.usage = data;
            addSessionUsage(data);
          } else if (event === "done") {
            if (agState.streamRafId) {
              cancelAnimationFrame(agState.streamRafId);
              agState.streamRafId = null;
            }
            assistantMsg.streaming = false;
            if (typeof data.reply === "string" && data.reply) assistantMsg.content = data.reply;
            if (data.reasoning && !assistantMsg.reasoning) assistantMsg.reasoning = data.reasoning;
            assistantMsg.patches = data.patches || [];
            assistantMsg.truncatedPatch = data.truncated_patch || null;
            assistantMsg.strippedCites = data.hallucinated_keys_stripped || [];
            if (data.usage && !assistantMsg.usage) {
              assistantMsg.usage = data.usage;
              addSessionUsage(data.usage);
            }
            agState.history.push({ role: "assistant", content: assistantMsg.content });
            renderMessages();
            persistChatForProject();
          } else if (event === "error") {
            assistantMsg.streaming = false;
            assistantMsg.content += `\n\n⚠️ ${data.error || "请求失败"}`;
            renderMessages();
          }
        },
        agState.abortCtrl.signal
      );
    } catch (err) {
      assistantMsg.streaming = false;
      if (err.name === "AbortError") {
        assistantMsg.content += "\n\n*（已停止生成）*";
      } else {
        assistantMsg.content += `\n\n❌ 请求失败：${err.message}`;
      }
      renderMessages();
    } finally {
      if (agState.streamRafId) {
        cancelAnimationFrame(agState.streamRafId);
        agState.streamRafId = null;
      }
      agState.streamTargetMsg = null;
      assistantMsg.streaming = false;
      setSendBtnStreaming(false);
      agState.abortCtrl = null;
      renderMessages();
      persistChatForProject();
    }
  }

  /* ---------- Autonomous 3-Round Self-Healing Compile Error Loop ---------- */
  async function runAutofixLoop() {
    if (!state.currentProject) return showToast("请先打开一个项目");
    if (agState.streaming) return showToast("当前有 AI 任务正在运行，请稍候");
    if (!agState.open) setDrawerOpen(true);
    if (state.dirty) await saveCurrentFile(true);

    agState.messages.push({
      role: "user",
      content: "自动修复当前编译报错（最多 3 轮自愈验证）",
      contexts: ["errors"],
    });
    const botMsg = {
      role: "assistant",
      content: "",
      streaming: true,
      isAutofix: true,
      tools: [{ tool: "autofix", title: "正在初始化自愈闭环…", done: false, papers: [] }],
      patches: [],
      usage: null,
    };
    agState.messages.push(botMsg);
    renderMessages();

    setSendBtnStreaming(true);
    agState.abortCtrl = new AbortController();

    try {
      await consumeSsePost(
        "/api/ai/agent/autofix-loop",
        {
          project_id: state.currentProject.id,
          main_file: state.currentProject.main_file,
          current_file: state.currentFile,
          source: ($("codeEditor") && $("codeEditor").value) || "",
          engine: ($("engineSelect") && $("engineSelect").value) || "auto",
          max_rounds: 3,
        },
        async (event, data) => {
          const toolCard = botMsg.tools[0];
          if (event === "status" || event === "round_start") {
            if (toolCard) toolCard.title = data.message || toolCard.title;
            renderMessages();
          } else if (event === "patch_applied") {
            botMsg.patches.push({ ...data, _applied: true });
            renderMessages();
          } else if (event === "done") {
            botMsg.streaming = false;
            if (toolCard) {
              toolCard.done = true;
              toolCard.title = data.message || "自动修复流程结束";
            }
            botMsg.content = data.message || "";
            if (data.usage) {
              botMsg.usage = data.usage;
              addSessionUsage(data.usage);
            }
            // Reload main_file OR patched subfile into editor with ⌘Z undo preserved!
            const updatedForActive =
              (data.updated_files && typeof data.updated_files[state.currentFile] === "string"
                ? data.updated_files[state.currentFile]
                : null) ||
              (typeof data.updated_source === "string" &&
              state.currentProject &&
              state.currentFile === state.currentProject.main_file
                ? data.updated_source
                : null);
            if (updatedForActive !== null && $("codeEditor").value !== updatedForActive) {
              recordEditorHistory({ force: true, kind: "pre_autofix_loop" });
              $("codeEditor").value = updatedForActive;
              state.dirty = false;
              $("saveStatus").textContent = "已保存";
              recordEditorHistory({ force: true, kind: "autofix_loop" });
              updateLineNumbers();
              runAnalyze();
            }
            // Immediately display freshly compiled PDF!
            if (data.source_build) {
              state.lastBuild = { source_build: data.source_build, target_build: null, translation: null };
              state.buildStamp = Date.now();
              renderBuildResults(state.lastBuild);
            }
            renderMessages();
            persistChatForProject();
            showToast(data.fixed ? "✅ AI 自动修报错成功，PDF 已更新！" : "已完成最多 3 轮自愈尝试，请查看抽屉详情", 3600);
          } else if (event === "error") {
            botMsg.streaming = false;
            if (toolCard) toolCard.title = `❌ ${data.error}`;
            botMsg.content = `❌ 自动修复中止：${data.error}`;
            renderMessages();
          }
        },
        agState.abortCtrl.signal
      );
    } catch (err) {
      botMsg.streaming = false;
      botMsg.content = err.name === "AbortError" ? "已中止自动修复。" : `❌ 自动修复失败：${err.message}`;
      renderMessages();
    } finally {
      botMsg.streaming = false;
      setSendBtnStreaming(false);
      agState.abortCtrl = null;
      renderMessages();
    }
  }

  /* ---------- Floating Inline Edit Bar (⌘I) ---------- */
  function openInlineEdit() {
    if (!state.currentFile.endsWith(".tex")) {
      showToast("请先打开一个 .tex 文件后再使用行内改写（⌘I）");
      return;
    }
    const ed = $("codeEditor");
    const bar = $("inlineEditBar");
    if (!ed || !bar) return;

    let s = ed.selectionStart;
    let e = ed.selectionEnd;
    // If nothing selected, auto-select the current non-empty line!
    if (s === e) {
      const val = ed.value;
      const lineStart = val.lastIndexOf("\n", Math.max(0, s - 1)) + 1;
      let lineEnd = val.indexOf("\n", s);
      if (lineEnd === -1) lineEnd = val.length;
      s = lineStart;
      e = lineEnd;
      ed.setSelectionRange(s, e);
    }
    const selText = ed.value.slice(s, e);
    if (!selText.trim()) {
      showToast("当前行为空，请先选中一段 LaTeX 文本或公式再按 ⌘I");
      return;
    }

    const startLine = ed.value.slice(0, s).split("\n").length;
    const endLine = ed.value.slice(0, e).split("\n").length;
    agState.inlineEdit = { open: true, start: s, end: e, original: selText, revised: "", running: false };

    $("inlineEditMeta").textContent = startLine === endLine ? `L${startLine} · ${selText.length}字` : `L${startLine}–${endLine} · ${selText.length}字`;
    $("inlineEditTokBadge").classList.add("hidden");
    $("inlineEditStatus").classList.add("hidden");
    $("inlineEditDiffBox").classList.add("hidden");
    $("inlineEditActions").classList.add("hidden");
    $("inlineEditInput").value = "";
    bar.classList.remove("hidden");
    setTimeout(() => $("inlineEditInput").focus(), 40);
  }

  function closeInlineEdit() {
    agState.inlineEdit.open = false;
    if ($("inlineEditBar")) $("inlineEditBar").classList.add("hidden");
  }

  async function executeInlineEdit(overrideInst = null) {
    if (agState.inlineEdit.running) return;
    const inst = (overrideInst !== null ? overrideInst : $("inlineEditInput").value).trim();
    if (!inst) return showToast("请输入想让 AI 怎么改的指令");
    if (overrideInst !== null) $("inlineEditInput").value = inst;

    agState.inlineEdit.running = true;
    $("btnRunInlineEdit").disabled = true;
    $("btnRunInlineEdit").textContent = "生成中…";
    $("inlineEditStatus").textContent = "正在生成 Diff…";
    $("inlineEditStatus").classList.remove("hidden");
    $("inlineEditDiffBox").classList.add("hidden");
    $("inlineEditActions").classList.add("hidden");

    const ed = $("codeEditor");
    const s = agState.inlineEdit.start;
    const e = agState.inlineEdit.end;
    const fullExpanded = ed ? (typeof expandFoldsInText === "function" ? expandFoldsInText(ed.value) : ed.value) : "";
    const surrounding = ed ? ed.value.slice(Math.max(0, s - 600), Math.min(ed.value.length, e + 600)) : "";

    try {
      let streamedChars = 0;
      let finalRes = null;
      await consumeSsePost(
        "/api/ai/inline-edit/stream",
        {
          project_id: state.currentProject ? state.currentProject.id : "",
          current_file: state.currentFile,
          source: fullExpanded,
          selection: agState.inlineEdit.original,
          instruction: inst,
          surrounding_context: surrounding,
        },
        (event, data) => {
          if (event === "delta") {
            streamedChars += (data.text || "").length;
            $("inlineEditStatus").textContent = `正在流式改写…（已生成 ${streamedChars} 字）`;
          } else if (event === "done") {
            finalRes = data;
          } else if (event === "error") {
            throw new Error(data.error || "行内改写失败");
          }
        }
      );
      if (!finalRes) throw new Error("未收到模型返回");
      agState.inlineEdit.revised = finalRes.revised || agState.inlineEdit.original;
      if (finalRes.usage) {
        addSessionUsage(finalRes.usage);
        $("inlineEditTokBadge").textContent = `${finalRes.usage.total_tokens || 0} tok · ${finalRes.elapsed_ms || 0}ms`;
        $("inlineEditTokBadge").classList.remove("hidden");
      }
      $("inlineEditStatus").classList.add("hidden");
      $("inlineEditDiffBox").innerHTML = renderDiffRowsHtml(finalRes.diff);
      $("inlineEditDiffBox").classList.remove("hidden");
      $("inlineEditActions").classList.remove("hidden");
    } catch (err) {
      $("inlineEditStatus").textContent = `❌ 行内改写失败：${err.message}`;
    } finally {
      agState.inlineEdit.running = false;
      $("btnRunInlineEdit").disabled = false;
      $("btnRunInlineEdit").textContent = "生成";
    }
  }

  async function acceptInlineEdit({ recompile = false } = {}) {
    const ie = agState.inlineEdit;
    const ed = $("codeEditor");
    if (!ie.open || !ed || !ie.revised) return;
    recordEditorHistory({ force: true, kind: "pre_inline_edit" });
    ed.value = ed.value.slice(0, ie.start) + ie.revised + ed.value.slice(ie.end);
    ed.focus();
    ed.setSelectionRange(ie.start, ie.start + ie.revised.length);
    state.dirty = true;
    $("saveStatus").textContent = "未保存";
    recordEditorHistory({ force: true, kind: "inline_edit" });
    updateLineNumbers();
    updateCursorPos();
    runAnalyze();
    closeInlineEdit();
    showToast(adaptShortcuts("✅ 已接受行内改写（按 ⌘Z 可随时撤回）"), 2600);
    if (recompile) {
      await saveCurrentFile(true);
      await runCompile();
    }
  }

  /* ---------- Event Wiring ---------- */
  function bindAgentEvents() {
    if ($("btnToggleAiDrawer")) $("btnToggleAiDrawer").addEventListener("click", toggleDrawer);
    if ($("btnCloseAiDrawer")) $("btnCloseAiDrawer").addEventListener("click", () => setDrawerOpen(false));
    if ($("btnAiClearChat")) {
      $("btnAiClearChat").addEventListener("click", async () => {
        if (agState.streaming && agState.abortCtrl) agState.abortCtrl.abort();
        agState.history = [];
        agState.messages = [];
        agState.attachedImages = [];
        agState.sessionUsage = { prompt: 0, completion: 0, total: 0 };
        renderAttachedImages();
        renderSessionTokenPill();
        renderMessages();
        const pid = agState.activeProjectId || (state.currentProject && state.currentProject.id) || "";
        if (pid) {
          try { await api("POST", `/api/projects/${encodeURIComponent(pid)}/ai-chat/clear`, {}); } catch {}
        }
        showToast("已开启新对话");
      });
    }

    document.querySelectorAll("#aiModeTabs .seg-btn").forEach((b) => {
      b.addEventListener("click", () => setAgentMode(b.dataset.aimode));
    });

    if ($("btnAiRules")) {
      $("btnAiRules").addEventListener("click", (e) => {
        e.stopPropagation();
        toggleRulesPopover();
      });
    }
    if ($("btnCloseAiRules")) {
      $("btnCloseAiRules").addEventListener("click", () => {
        if ($("aiRulesPopover")) $("aiRulesPopover").classList.add("hidden");
      });
    }
    if ($("btnSaveAiRules")) {
      $("btnSaveAiRules").addEventListener("click", () => {
        saveProjectRules(($("aiRulesInput") && $("aiRulesInput").value) || "");
      });
    }
    if ($("btnClearAiRules")) {
      $("btnClearAiRules").addEventListener("click", () => {
        if ($("aiRulesInput")) $("aiRulesInput").value = "";
        saveProjectRules("");
      });
    }
    document.querySelectorAll("#aiRulesPresets .ie-chip[data-rule]").forEach((chip) => {
      chip.addEventListener("click", () => {
        const ta = $("aiRulesInput");
        if (!ta) return;
        const rule = `- ${chip.dataset.rule}`;
        const cur = ta.value.trim();
        if (cur.includes(chip.dataset.rule)) return;
        ta.value = cur ? `${cur}\n${rule}` : rule;
        ta.focus();
      });
    });

    if ($("btnAiAutofixLoop")) $("btnAiAutofixLoop").addEventListener("click", runAutofixLoop);
    if ($("btnAiPickSubfiles")) {
      $("btnAiPickSubfiles").addEventListener("click", (e) => {
        e.stopPropagation();
        toggleSubfilePopover();
      });
    }
    if ($("aiModelStatusChip")) {
      $("aiModelStatusChip").addEventListener("click", (e) => {
        e.stopPropagation();
        toggleModelPickerPopover();
      });
    }
    document.addEventListener("click", (e) => {
      if (!e.target.closest("#aiComposerWrap")) closeComposerPopovers();
    });

    document.querySelectorAll("#aiCtxPills .ai-ctx-pill[data-ctx]").forEach((pill) => {
      pill.addEventListener("click", () => {
        const k = pill.dataset.ctx;
        if (agState.activeContexts.has(k)) agState.activeContexts.delete(k);
        else agState.activeContexts.add(k);
        refreshContextState();
      });
    });

    if ($("btnAiSend")) $("btnAiSend").addEventListener("click", () => sendAgentMessage());
    if ($("aiInput")) {
      $("aiInput").addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          sendAgentMessage();
        }
      });
      $("aiInput").addEventListener("paste", (e) => {
        const items = (e.clipboardData && e.clipboardData.items) || [];
        for (const it of items) {
          if (it.type && it.type.startsWith("image/")) {
            const f = it.getAsFile();
            if (f) {
              e.preventDefault();
              addImageFileToComposer(f);
              return;
            }
          }
        }
      });
    }

    // Image attach button + drag & drop onto entire AI Drawer
    if ($("btnAiAttachImg") && $("aiImgFileInput")) {
      $("btnAiAttachImg").addEventListener("click", () => $("aiImgFileInput").click());
      $("aiImgFileInput").addEventListener("change", async () => {
        const files = Array.from($("aiImgFileInput").files || []);
        $("aiImgFileInput").value = "";
        for (const f of files) await addImageFileToComposer(f);
      });
    }
    const drawer = $("aiDrawer");
    if (drawer) {
      let dDepth = 0;
      const hasFiles = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
      drawer.addEventListener("dragenter", (e) => {
        if (!hasFiles(e)) return;
        e.preventDefault();
        dDepth++;
        if ($("aiDropHint")) $("aiDropHint").classList.remove("hidden");
      });
      drawer.addEventListener("dragover", (e) => {
        if (!hasFiles(e)) return;
        e.preventDefault();
      });
      drawer.addEventListener("dragleave", (e) => {
        if (!hasFiles(e)) return;
        dDepth = Math.max(0, dDepth - 1);
        if (dDepth === 0 && $("aiDropHint")) $("aiDropHint").classList.add("hidden");
      });
      drawer.addEventListener("drop", async (e) => {
        if (!hasFiles(e)) return;
        e.preventDefault();
        dDepth = 0;
        if ($("aiDropHint")) $("aiDropHint").classList.add("hidden");
        const imgs = Array.from((e.dataTransfer && e.dataTransfer.files) || []).filter(
          (f) => (f.type && f.type.startsWith("image/")) || /\.(png|jpe?g|webp)$/i.test(f.name)
        );
        if (imgs.length === 0) return showToast("请拖入 PNG / JPG / WebP 格式的公式或表格截图");
        for (const im of imgs) await addImageFileToComposer(im);
      });
    }

    // Inline Edit Bar (⌘I) bindings
    if ($("btnCloseInlineEdit")) $("btnCloseInlineEdit").addEventListener("click", closeInlineEdit);
    if ($("btnInlineReject")) $("btnInlineReject").addEventListener("click", closeInlineEdit);
    if ($("btnRunInlineEdit")) $("btnRunInlineEdit").addEventListener("click", () => executeInlineEdit());
    if ($("btnInlineAccept")) $("btnInlineAccept").addEventListener("click", () => acceptInlineEdit({ recompile: false }));
    if ($("btnInlineAcceptCompile")) $("btnInlineAcceptCompile").addEventListener("click", () => acceptInlineEdit({ recompile: true }));
    if ($("inlineEditInput")) {
      $("inlineEditInput").addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          if (agState.inlineEdit.revised && !$("inlineEditActions").classList.contains("hidden")) {
            acceptInlineEdit({ recompile: false });
          } else {
            executeInlineEdit();
          }
        } else if (e.key === "Escape") {
          e.preventDefault();
          closeInlineEdit();
        }
      });
    }
    document.querySelectorAll(".inline-edit-presets .ie-chip").forEach((c) => {
      c.addEventListener("click", () => executeInlineEdit(c.dataset.ie));
    });

    // Track editor selection changes so @选区 pill updates live
    const ed = $("codeEditor");
    if (ed) {
      ed.addEventListener("select", refreshContextState);
      ed.addEventListener("mouseup", () => setTimeout(refreshContextState, 10));
      ed.addEventListener("keyup", () => setTimeout(refreshContextState, 10));
    }

    // Restore saved drawer state (default closed on small screens, open if user opened it)
    try {
      const saved = localStorage.getItem("hachimitex_ai_drawer");
      if (saved === "1") setDrawerOpen(true);
    } catch {}
    renderMessages();
    refreshContextState();
  }

  bindAgentEvents();

  window.HachimitexAgent = {
    toggleDrawer,
    setDrawerOpen,
    openInlineEdit,
    closeInlineEdit,
    isInlineEditOpen: () => agState.inlineEdit.open,
    runAutofixLoop,
    refreshContextState,
    onProjectChanged,
    openRebuttalMode: () => {
      setDrawerOpen(true, { focusInput: true });
      setAgentMode("rebuttal");
    },
    askPrompt: (prompt, { autoSend = false } = {}) => {
      setDrawerOpen(true, { focusInput: true });
      setAgentMode("chat");
      if (autoSend && prompt) {
        sendAgentMessage(prompt);
      } else if ($("aiInput") && prompt) {
        $("aiInput").value = prompt;
        $("aiInput").focus();
      }
    },
    askWithImage: ({ dataUrl, mime = "image/png", prompt = "", autoSend = false } = {}) => {
      setDrawerOpen(true, { focusInput: true });
      setAgentMode("chat");
      if (dataUrl) {
        agState.attachedImages.push({
          id: `img_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
          dataUrl,
          mime,
        });
        if (agState.attachedImages.length > 4) agState.attachedImages = agState.attachedImages.slice(-4);
        renderAttachedImages();
      }
      if (autoSend && prompt) {
        sendAgentMessage(prompt);
      } else if ($("aiInput")) {
        if (prompt) $("aiInput").value = prompt;
        $("aiInput").focus();
      }
    },
    openResearchMode: () => {
      setDrawerOpen(true, { focusInput: true });
      setAgentMode("research");
    },
  };
})();
