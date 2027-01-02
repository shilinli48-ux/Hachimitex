/* Hachimitex Math Studio Controller
 * - Cross-file Math Index (\label / Theorem / Lemma / Proof / Notation Table / Conflict Detector)
 * - Dual Outline Toggle (Sections | Theorems)
 * - Instant Caret & Hover Peek for \eqref{} / \ref{} / \cite{} with offline MathML preview
 * - Math-Mode-Aware Safe Symbol Rename with live Red/Green Diff preview
 * - PDF Full-Text Bounding-Box Search
 * - PDF Region Box-Select -> High-DPI Crop + SyncTeX Context -> Ask AI Drawer
 * - Export Word (.docx) Tab inside unified Export Modal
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
    loadFile,
    saveCurrentFile,
    jumpToLine,
    recordEditorHistory,
    updateLineNumbers,
    updateCursorPos,
    runAnalyze,
    renderOutlineTree,
    expandFoldsInText,
    insertSnippetAtCursor,
    getCursorLineCol,
  } = App;

  const ms = {
    indexTimer: null,
    peekTimer: null,
    lastPeekKey: "",
    peekTarget: null, // { kind: "ref"|"bib", file, line, key }
    pdfSearchOpen: false,
    pdfSearchMatches: [],
    pdfSearchIdx: -1,
    pdfRegionMode: false,
    currentPdfBuild: null,
    renameLastPreview: null,
  };

  /* =========================================================================
   * 1. Project-Wide Math Index + Dual Outline Mode (Sections | Theorems)
   * ========================================================================= */
  async function refreshMathIndex() {
    if (!state.currentProject) {
      state.mathIndex = null;
      return null;
    }
    try {
      const activeSrc =
        state.currentFile && state.currentFile.endsWith(".tex") && $("codeEditor")
          ? expandFoldsInText($("codeEditor").value)
          : null;
      const res = await api(
        "POST",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/math-index`,
        {
          active_file: state.currentFile || "",
          active_source: activeSrc,
        }
      );
      state.mathIndex = res;
      if (state.outlineMode === "theorems") {
        renderOutlineTree(state.outline);
      }
      return res;
    } catch {
      return null;
    }
  }

  function scheduleMathIndexRefresh() {
    clearTimeout(ms.indexTimer);
    ms.indexTimer = setTimeout(() => {
      refreshMathIndex();
    }, 450);
  }

  function bindOutlineModeToggle() {
    document.querySelectorAll("#outlineModeToggle .seg-btn").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        state.outlineMode = btn.dataset.omode || "sections";
        document.querySelectorAll("#outlineModeToggle .seg-btn").forEach((b) => {
          b.classList.toggle("active", b.dataset.omode === state.outlineMode);
        });
        if (state.outlineMode === "theorems" && !state.mathIndex) {
          refreshMathIndex().then(() => renderOutlineTree(state.outline));
        } else {
          renderOutlineTree(state.outline);
        }
      });
    });
  }

  /* =========================================================================
   * 2. Ref / Cite Caret Peek Popover (Zero-Token Instant Formula & Theorem Peek)
   * ========================================================================= */
  function hideRefPeek() {
    const pop = $("refPeekPopover");
    if (pop) pop.classList.add("hidden");
    ms.lastPeekKey = "";
    ms.peekTarget = null;
  }

  function findRefOrCiteAtCaret(text, pos) {
    if (!text || pos < 0) return null;
    const lineStart = text.lastIndexOf("\n", pos - 1) + 1;
    const nl = text.indexOf("\n", pos);
    const lineEnd = nl === -1 ? text.length : nl;
    const line = text.slice(lineStart, lineEnd);
    const col = pos - lineStart;

    const re = /\\(eqref|ref|cref|Cref|autoref|pageref|cite[a-zA-Z]*|parencite|textcite|autocite)(?:\[[^\]]*\])*\{([^{}\n]+)\}/g;
    let m;
    while ((m = re.exec(line)) !== null) {
      const s = m.index;
      const e = s + m[0].length;
      if (col >= s && col <= e) {
        const cmd = m[1];
        const rawKeys = m[2];
        const isCite = /cite/i.test(cmd);
        // If multiple comma-separated keys (e.g. \cite{a, b}), pick the key closest to caret
        const braceStart = line.indexOf("{", s) + 1;
        let chosen = rawKeys.split(",")[0].trim();
        let cursor = braceStart;
        for (const part of rawKeys.split(",")) {
          const pEnd = cursor + part.length;
          if (col >= cursor - 1 && col <= pEnd + 1) {
            chosen = part.trim();
            break;
          }
          cursor = pEnd + 1;
        }
        return { kind: isCite ? "bib" : "ref", cmd, key: chosen };
      }
    }
    return null;
  }

  function updateRefPeek() {
    const editor = $("codeEditor");
    const pop = $("refPeekPopover");
    if (!editor || !pop || !state.currentFile.endsWith(".tex")) return hideRefPeek();
    if (document.activeElement !== editor || editor.selectionStart !== editor.selectionEnd) return hideRefPeek();
    if (state.acState && state.acState.open) return hideRefPeek();

    const hit = findRefOrCiteAtCaret(editor.value, editor.selectionStart);
    if (!hit || !hit.key) return hideRefPeek();

    const sig = `${hit.kind}:${hit.key}`;
    if (sig === ms.lastPeekKey && !pop.classList.contains("hidden")) return;

    if (hit.kind === "ref") {
      const labels = (state.mathIndex && state.mathIndex.labels) || [];
      const found = labels.find((l) => l.key === hit.key);
      if (!found) return hideRefPeek();
      ms.lastPeekKey = sig;
      ms.peekTarget = { kind: "ref", file: found.file, line: found.line, key: found.key };

      $("refPeekBadge").textContent = (found.kind || "REF").toUpperCase();
      $("refPeekTitle").textContent = found.title || found.key;
      $("refPeekLoc").textContent = `${found.file}:L${found.line}`;
      $("btnRefPeekJump").textContent = "跳转定义 →";
      const preview = found.preview_tex || "";
      $("refPeekBody").innerHTML =
        window.HachimitexMath && typeof window.HachimitexMath.renderLatexProse === "function"
          ? window.HachimitexMath.renderLatexProse(preview)
          : `<pre class="ai-code-block">${escapeHtml(preview)}</pre>`;
      pop.classList.remove("hidden");
    } else {
      const entries = (state.bibInfo && state.bibInfo.entries) || [];
      const entry = entries.find((e) => e.key === hit.key);
      if (!entry) return hideRefPeek();
      ms.lastPeekKey = sig;
      ms.peekTarget = { kind: "bib", file: (state.bibInfo && state.bibInfo.primary_bib) || "refs.bib", line: 1, key: entry.key };

      $("refPeekBadge").textContent = "BIB";
      $("refPeekTitle").textContent = entry.key;
      $("refPeekLoc").textContent = entry.year ? String(entry.year) : "";
      $("btnRefPeekJump").textContent = "打开 .bib →";
      $("refPeekBody").innerHTML = `
        <div class="ref-peek-bib-title">${escapeHtml(entry.title || "(无标题)")}</div>
        <div class="ref-peek-bib-meta">${escapeHtml(entry.author || "")}${entry.venue ? ` · <em>${escapeHtml(entry.venue)}</em>` : ""}${entry.year ? ` (${escapeHtml(entry.year)})` : ""}</div>`;
      pop.classList.remove("hidden");
    }
  }

  function onCursorMoved() {
    clearTimeout(ms.peekTimer);
    ms.peekTimer = setTimeout(updateRefPeek, 130);
  }

  function bindRefPeekPopover() {
    if ($("btnCloseRefPeek")) $("btnCloseRefPeek").addEventListener("click", hideRefPeek);
    if ($("btnRefPeekJump")) {
      $("btnRefPeekJump").addEventListener("click", async () => {
        const tgt = ms.peekTarget;
        hideRefPeek();
        if (!tgt) return;
        if (tgt.file && tgt.file !== state.currentFile) {
          if (state.dirty) await saveCurrentFile(true);
          await loadFile(tgt.file);
        }
        if (tgt.kind === "bib") {
          const ed = $("codeEditor");
          const idx = ed ? ed.value.indexOf(tgt.key) : -1;
          if (idx >= 0) {
            const ln = ed.value.slice(0, idx).split("\n").length;
            jumpToLine(ln, { flash: true });
          }
        } else {
          jumpToLine(tgt.line || 1, { flash: true });
        }
      });
    }
  }

  /* =========================================================================
   * 3. Math Tools Modal (Notation Table + Conflicts + Math-Aware Safe Rename)
   * ========================================================================= */
  function switchMathToolsTab(tab) {
    document.querySelectorAll("#mathToolsTabs .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.mathtab === tab);
    });
    ["notation", "rename", "thmgraph", "tikzcd", "snippets"].forEach((t) => {
      const pane = $(`mathTab-${t}`);
      if (pane) pane.classList.toggle("hidden", tab !== t);
    });
    if (window.HachimitexV07 && typeof window.HachimitexV07.onMathToolsTabShown === "function") {
      window.HachimitexV07.onMathToolsTabShown(tab);
    }
  }

  function renderMathToolsContent(data) {
    if (!data) return;
    const c = data.counts || {};
    if ($("mathToolsSummary")) {
      $("mathToolsSummary").textContent = `已扫描：${c.macros || 0} 个自定义宏 · ${c.symbols || 0} 个数学符号 · ${c.theorems || 0} 个定理环境 · ${c.conflicts || 0} 条提醒`;
    }

    // Conflicts
    const cbox = $("mathConflictsBox");
    const conflicts = data.conflicts || [];
    if (cbox) {
      if (conflicts.length === 0) {
        cbox.innerHTML = `<div class="info-box" style="margin:0 0 10px;">未检测到重复宏定义或跨章节符号重定义冲突。</div>`;
      } else {
        cbox.innerHTML = conflicts
          .map(
            (cf, idx) => `
            <div class="hc-issue-row ${escapeHtml(cf.severity)}" data-cfidx="${idx}" style="margin-bottom:6px;cursor:pointer;">
              <div style="flex:1;min-width:0;">
                <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                  <span class="badge ${cf.severity === "warning" ? "badge-warn" : "badge-muted"}">${escapeHtml(cf.symbol || "提醒")}</span>
                  <strong style="font-size:12.5px;">${escapeHtml(cf.title)}</strong>
                  <span class="diag-meta">${escapeHtml(cf.file || "")}:L${cf.line || 1}</span>
                </div>
                <div class="diag-sug" style="margin-top:3px;">${escapeHtml(cf.detail || "")}</div>
              </div>
              <span class="btn btn-xs btn-subtle">定位 →</span>
            </div>`
          )
          .join("");
        cbox.querySelectorAll("[data-cfidx]").forEach((row) => {
          row.addEventListener("click", async () => {
            const cf = conflicts[Number(row.dataset.cfidx)];
            if (!cf) return;
            closeModal("modalMathTools");
            if (cf.file && cf.file !== state.currentFile) {
              if (state.dirty) await saveCurrentFile(true);
              await loadFile(cf.file);
            }
            jumpToLine(cf.line || 1, { flash: true });
          });
        });
      }
    }

    // Custom Macros
    const mBox = $("mathMacrosList");
    const macros = data.macros || [];
    if (mBox) {
      if (macros.length === 0) {
        mBox.innerHTML = `<div class="muted-hint">暂未定义 \\newcommand 或 \\DeclareMathOperator。</div>`;
      } else {
        mBox.innerHTML = macros
          .map(
            (m) => `
            <div class="math-sym-row" data-sym="${escapeHtml(m.cmd)}">
              <div class="math-sym-main">
                <code>${escapeHtml(m.cmd)}${m.arity ? `[${m.arity}]` : ""}</code>
                <span class="math-sym-def">${escapeHtml(m.definition)}</span>
              </div>
              <span class="badge badge-muted">${m.usage_count} 次</span>
            </div>`
          )
          .join("");
      }
    }

    // Ranked Symbols
    const sBox = $("mathSymbolsList");
    const syms = data.symbols || [];
    if (sBox) {
      if (syms.length === 0) {
        sBox.innerHTML = `<div class="muted-hint">暂未扫描到数学符号。</div>`;
      } else {
        sBox.innerHTML = syms
          .map((s) => {
            const rendered =
              window.HachimitexMath && typeof window.HachimitexMath.texMathToMathML === "function"
                ? window.HachimitexMath.texMathToMathML(s.symbol, false)
                : `<code>${escapeHtml(s.symbol)}</code>`;
            const secs = (s.sections || []).slice(0, 2).join(" / ");
            return `
            <div class="math-sym-row" data-sym="${escapeHtml(s.symbol)}" title="点击填入安全重命名">
              <div class="math-sym-main">
                <span class="math-sym-glyph">${rendered}</span>
                <code>${escapeHtml(s.symbol)}</code>
                <span class="math-sym-def">${escapeHtml(secs)}</span>
              </div>
              <span class="badge badge-muted">${s.count} 次</span>
            </div>`;
          })
          .join("");
      }
    }

    // Clicking any macro or symbol prefills Safe Rename tab!
    document.querySelectorAll("#modalMathTools .math-sym-row").forEach((row) => {
      row.addEventListener("click", () => {
        const sym = row.dataset.sym || "";
        if ($("mathRenameOld")) $("mathRenameOld").value = sym;
        switchMathToolsTab("rename");
        if ($("mathRenameNew")) $("mathRenameNew").focus();
      });
    });
  }

  async function openMathToolsModal(initialTab = "notation") {
    if (!state.currentProject) return showToast("请先打开一个项目");
    switchMathToolsTab(initialTab);
    ms.renameLastPreview = null;
    if ($("btnApplyMathRename")) $("btnApplyMathRename").disabled = true;
    // Prefill old symbol if editor has a short selection
    const ed = $("codeEditor");
    if (ed && ed.selectionStart !== ed.selectionEnd) {
      const sel = ed.value.slice(ed.selectionStart, ed.selectionEnd).trim();
      if (sel && sel.length <= 24 && !sel.includes("\n") && $("mathRenameOld")) {
        $("mathRenameOld").value = sel;
      }
    }
    openModal("modalMathTools");
    const data = await refreshMathIndex();
    if (data) renderMathToolsContent(data);
  }

  async function runMathRename(applyChanges) {
    if (!state.currentProject) return;
    const oldSym = ($("mathRenameOld") ? $("mathRenameOld").value : "").trim();
    const newSym = ($("mathRenameNew") ? $("mathRenameNew").value : "").trim();
    const scope = $("mathRenameScope") ? $("mathRenameScope").value : "file";
    if (!oldSym || !newSym) return showToast("请输入原符号与目标符号");
    if (oldSym === newSym) return showToast("新旧符号相同");

    const { line } = getCursorLineCol();
    const activeSrc =
      state.currentFile.endsWith(".tex") && $("codeEditor")
        ? expandFoldsInText($("codeEditor").value)
        : null;

    const previewBox = $("mathRenamePreview");
    if (previewBox) previewBox.innerHTML = `<div class="muted-hint">${applyChanges ? "正在安全重命名并备份快照…" : "正在扫描数学模式匹配…"}</div>`;

    try {
      const res = await api(
        "POST",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/math-rename`,
        {
          old_symbol: oldSym,
          new_symbol: newSym,
          scope,
          current_file: state.currentFile,
          current_source: activeSrc,
          cursor_line: line,
          apply: applyChanges,
        }
      );

      const files = res.changed_files || [];
      if (res.total_replacements === 0) {
        if (previewBox) {
          previewBox.innerHTML = `<div class="muted-hint">在选定范围的数学模式内未找到符号 <code>${escapeHtml(oldSym)}</code>（正文普通英文单词与注释已自动保护跳过）。</div>`;
        }
        if ($("btnApplyMathRename")) $("btnApplyMathRename").disabled = true;
        return;
      }

      if (applyChanges) {
        if (res.updated_current_source !== null && res.updated_current_source !== undefined && $("codeEditor")) {
          recordEditorHistory({ force: true, kind: "pre_math_rename" });
          state.foldedProofs.clear();
          $("codeEditor").value = res.updated_current_source;
          state.dirty = false;
          $("saveStatus").textContent = "已保存";
          recordEditorHistory({ force: true, kind: "math_rename" });
          updateLineNumbers();
          updateCursorPos();
          runAnalyze();
        }
        if ($("btnApplyMathRename")) $("btnApplyMathRename").disabled = true;
        showToast(`✅ 已安全替换 ${res.total_replacements} 处数学符号（涉及 ${files.length} 个文件，已自动创建快照）`, 3800);
        await refreshMathIndex();
        closeModal("modalMathTools");
        return;
      }

      ms.renameLastPreview = res;
      if ($("btnApplyMathRename")) $("btnApplyMathRename").disabled = false;
      if (previewBox) {
        previewBox.innerHTML =
          `<div class="info-box" style="margin:0 0 8px;">共将在 <strong>${files.length}</strong> 个文件的数学模式中安全替换 <strong>${res.total_replacements}</strong> 处（<code>${escapeHtml(oldSym)}</code> → <code>${escapeHtml(newSym)}</code>）：</div>` +
          files
            .map(
              (f) => `
              <div class="gs-file-group">
                <div class="gs-file-head"><span>${escapeHtml(f.file)}</span><span class="badge badge-muted">${f.replacements} 处</span></div>
                ${(f.previews || [])
                  .map(
                    (pr) => `
                    <div class="math-diff-pair">
                      <div class="diff-line del"><span class="diff-line-sign">-</span><span>L${pr.line}: ${escapeHtml(pr.before)}</span></div>
                      <div class="diff-line add"><span class="diff-line-sign">+</span><span>L${pr.line}: ${escapeHtml(pr.after)}</span></div>
                    </div>`
                  )
                  .join("")}
              </div>`
            )
            .join("");
      }
    } catch (err) {
      if (previewBox) previewBox.innerHTML = `<div class="muted-hint">❌ ${escapeHtml(err.message)}</div>`;
    }
  }

  function bindMathToolsModal() {
    document.querySelectorAll("#mathToolsTabs .seg-btn").forEach((b) => {
      b.addEventListener("click", () => switchMathToolsTab(b.dataset.mathtab));
    });
    if ($("btnInsertNotationTable")) {
      $("btnInsertNotationTable").addEventListener("click", () => {
        const tex = state.mathIndex && state.mathIndex.notation_table_tex;
        if (!tex) return showToast("暂未生成符号表");
        closeModal("modalMathTools");
        insertSnippetAtCursor("\n" + tex, "数学符号表");
      });
    }
    if ($("btnAiCheckNotation")) {
      $("btnAiCheckNotation").addEventListener("click", () => {
        const idx = state.mathIndex;
        if (!idx) return;
        const macSummary = (idx.macros || []).slice(0, 20).map((m) => `${m.cmd} := ${m.definition}`).join("; ");
        const symSummary = (idx.symbols || []).slice(0, 30).map((s) => `${s.symbol}(${s.count})`).join(", ");
        const confSummary = (idx.conflicts || []).map((c) => `- ${c.title}: ${c.detail}`).join("\n");
        const prompt =
          `请结合以下从全论文提取的数学符号与宏清单，帮我深度核查是否存在符号冲突、记号不统一或容易引起审稿人混淆之处，并给出具体修正建议：\n` +
          `自定义宏：${macSummary || "无"}\n` +
          `高频符号：${symSummary || "无"}\n` +
          (confSummary ? `本地初筛提醒：\n${confSummary}` : "");
        closeModal("modalMathTools");
        window.HachimitexAgent?.askPrompt?.(prompt, { autoSend: true });
      });
    }
    if ($("btnPreviewMathRename")) $("btnPreviewMathRename").addEventListener("click", () => runMathRename(false));
    if ($("btnApplyMathRename")) $("btnApplyMathRename").addEventListener("click", () => runMathRename(true));
  }

  /* =========================================================================
   * 4. PDF Full-Text Bounding-Box Search
   * ========================================================================= */
  function clearPdfSearchOverlays() {
    document.querySelectorAll("#srcPages .pdf-search-overlay").forEach((el) => el.remove());
  }

  function renderPdfSearchOverlays() {
    clearPdfSearchOverlays();
    const container = $("srcPages");
    if (!container || !ms.pdfSearchMatches.length) return;

    const byPage = new Map();
    ms.pdfSearchMatches.forEach((m, idx) => {
      if (!byPage.has(m.page)) byPage.set(m.page, []);
      byPage.get(m.page).push({ ...m, idx });
    });

    for (const [pageNum, list] of byPage.entries()) {
      const wrap = container.querySelector(`.pdf-page-wrap[data-page="${pageNum}"]`);
      if (!wrap) continue;
      const ov = document.createElement("div");
      ov.className = "pdf-search-overlay";
      for (const m of list) {
        const box = document.createElement("div");
        box.className = `pdf-search-box${m.idx === ms.pdfSearchIdx ? " active" : ""}`;
        box.style.left = `${m.left_pct}%`;
        box.style.top = `${m.top_pct}%`;
        box.style.width = `${m.width_pct}%`;
        box.style.height = `${m.height_pct}%`;
        ov.appendChild(box);
      }
      wrap.appendChild(ov);
    }

    const active = ms.pdfSearchMatches[ms.pdfSearchIdx];
    if (active) {
      const wrap = container.querySelector(`.pdf-page-wrap[data-page="${active.page}"]`);
      if (wrap) {
        const pr = wrap.getBoundingClientRect();
        const cr = container.getBoundingClientRect();
        const topInScroll = container.scrollTop + (pr.top - cr.top) + (active.top_pct / 100) * pr.height;
        container.scrollTo({ top: Math.max(0, topInScroll - cr.height * 0.35), behavior: "smooth" });
      }
    }
  }

  async function runPdfSearch() {
    const q = ($("pdfSearchInput") ? $("pdfSearchInput").value : "").trim();
    const cntEl = $("pdfSearchCount");
    const build = ms.currentPdfBuild || (state.lastBuild && state.lastBuild.source_build);
    if (!q) {
      ms.pdfSearchMatches = [];
      ms.pdfSearchIdx = -1;
      if (cntEl) cntEl.textContent = "0/0";
      clearPdfSearchOverlays();
      return;
    }
    if (!build || !build.build_id) return showToast("请先编译生成 PDF 后再搜索");
    if (state.previewMode !== "rendered") {
      showToast("已切换到高清分页视图以高亮 PDF 搜索结果", 2000);
    }

    try {
      const res = await api("POST", "/api/pdf/search", { build_id: build.build_id, query: q });
      if (!res.ok) {
        if (cntEl) cntEl.textContent = "0/0";
        return showToast(res.error || "PDF 检索不可用", 3400);
      }
      ms.pdfSearchMatches = res.matches || [];
      ms.pdfSearchIdx = ms.pdfSearchMatches.length > 0 ? 0 : -1;
      if (cntEl) {
        cntEl.textContent = ms.pdfSearchMatches.length > 0 ? `1/${ms.pdfSearchMatches.length}` : "无匹配";
        cntEl.classList.toggle("no-match", ms.pdfSearchMatches.length === 0);
      }
      renderPdfSearchOverlays();
    } catch (err) {
      showToast(`PDF 搜索失败：${err.message}`, 3400);
    }
  }

  function stepPdfSearch(delta) {
    if (!ms.pdfSearchMatches.length) {
      runPdfSearch();
      return;
    }
    ms.pdfSearchIdx = (ms.pdfSearchIdx + delta + ms.pdfSearchMatches.length) % ms.pdfSearchMatches.length;
    if ($("pdfSearchCount")) {
      $("pdfSearchCount").textContent = `${ms.pdfSearchIdx + 1}/${ms.pdfSearchMatches.length}`;
    }
    renderPdfSearchOverlays();
  }

  function setPdfSearchOpen(open) {
    ms.pdfSearchOpen = Boolean(open);
    const bar = $("pdfSearchBar");
    const btn = $("btnPdfSearchToggle");
    if (bar) bar.classList.toggle("hidden", !ms.pdfSearchOpen);
    if (btn) btn.classList.toggle("active", ms.pdfSearchOpen);
    if (ms.pdfSearchOpen) {
      setTimeout(() => {
        if ($("pdfSearchInput")) {
          $("pdfSearchInput").focus();
          $("pdfSearchInput").select();
        }
      }, 30);
    } else {
      ms.pdfSearchMatches = [];
      ms.pdfSearchIdx = -1;
      clearPdfSearchOverlays();
    }
  }

  /* =========================================================================
   * 5. PDF Region Box-Select -> High-DPI Crop + SyncTeX Source -> Ask AI
   * ========================================================================= */
  function setPdfRegionMode(on) {
    ms.pdfRegionMode = Boolean(on);
    const btn = $("btnPdfRegionAsk");
    if (btn) btn.classList.toggle("active", ms.pdfRegionMode);
    document.querySelectorAll("#srcPages .pdf-page-wrap").forEach((w) => {
      w.classList.toggle("region-select-mode", ms.pdfRegionMode);
    });
    if (ms.pdfRegionMode) {
      showToast("在 PDF 页面上按住拖动框选任意推导或公式，松手直接发给 AI 助手", 2800);
    }
  }

  async function cropAndAskAiFromPdfWrap(wrap, rectPx) {
    const img = wrap.querySelector(".pdf-page-img");
    if (!img || !img.naturalWidth || !img.naturalHeight) return;
    const wr = wrap.getBoundingClientRect();
    const scaleX = img.naturalWidth / Math.max(1, wr.width);
    const scaleY = img.naturalHeight / Math.max(1, wr.height);
    const sx = Math.max(0, Math.round(rectPx.x * scaleX));
    const sy = Math.max(0, Math.round(rectPx.y * scaleY));
    const sw = Math.min(img.naturalWidth - sx, Math.max(24, Math.round(rectPx.w * scaleX)));
    const sh = Math.min(img.naturalHeight - sy, Math.max(24, Math.round(rectPx.h * scaleY)));

    const canvas = document.createElement("canvas");
    canvas.width = sw;
    canvas.height = sh;
    const ctx2d = canvas.getContext("2d");
    ctx2d.fillStyle = "#ffffff";
    ctx2d.fillRect(0, 0, sw, sh);
    ctx2d.drawImage(img, sx, sy, sw, sh, 0, 0, sw, sh);
    const dataUrl = canvas.toDataURL("image/png");

    // Also resolve matching .tex lines via SyncTeX inverse lookup at region center!
    let texContextNote = "";
    const build = ms.currentPdfBuild || (state.lastBuild && state.lastBuild.source_build);
    if (build && build.build_id && build.has_synctex) {
      try {
        const page = Number(wrap.dataset.page || 1);
        const ptW = Number(wrap.dataset.ptWidth || 612);
        const ptH = Number(wrap.dataset.ptHeight || 792);
        const cx = ((rectPx.x + rectPx.w * 0.5) / Math.max(1, wr.width)) * ptW;
        const cy = ((rectPx.y + rectPx.h * 0.5) / Math.max(1, wr.height)) * ptH;
        const inv = await api("POST", "/api/synctex/inverse", { build_id: build.build_id, page, x: cx, y: cy });
        if (inv && inv.ok && inv.line) {
          texContextNote = `（对应源码约 ${inv.file || state.currentFile} 第 ${inv.line} 行）`;
        }
      } catch {}
    }

    const pageNum = wrap.dataset.page || "?";
    const prompt = `请结合这张 PDF 第 ${pageNum} 页框选区域截图${texContextNote}，详细解释其中的数学推导步骤，并检查是否存在逻辑跳跃、符号笔误或隐含假设。`;
    window.HachimitexAgent?.askWithImage?.({ dataUrl, mime: "image/png", prompt, autoSend: false });
    setPdfRegionMode(false);
    showToast("已截取 PDF 区域并附带至 AI 助手，按 Enter 即可提问", 2600);
  }

  function bindPdfRegionDragOnContainer() {
    const container = $("srcPages");
    if (!container) return;

    let dragWrap = null;
    let startX = 0;
    let startY = 0;
    let boxEl = null;

    container.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      const wrap = e.target && e.target.closest(".pdf-page-wrap");
      if (!wrap) return;
      if (!ms.pdfRegionMode && !e.shiftKey) return;
      e.preventDefault();
      e.stopPropagation();

      const wr = wrap.getBoundingClientRect();
      dragWrap = wrap;
      startX = Math.max(0, Math.min(wr.width, e.clientX - wr.left));
      startY = Math.max(0, Math.min(wr.height, e.clientY - wr.top));
      boxEl = document.createElement("div");
      boxEl.className = "pdf-region-marquee";
      boxEl.style.left = `${startX}px`;
      boxEl.style.top = `${startY}px`;
      boxEl.style.width = "0px";
      boxEl.style.height = "0px";
      wrap.appendChild(boxEl);
    });

    window.addEventListener("mousemove", (e) => {
      if (!dragWrap || !boxEl) return;
      const wr = dragWrap.getBoundingClientRect();
      const curX = Math.max(0, Math.min(wr.width, e.clientX - wr.left));
      const curY = Math.max(0, Math.min(wr.height, e.clientY - wr.top));
      const x = Math.min(startX, curX);
      const y = Math.min(startY, curY);
      const w = Math.abs(curX - startX);
      const h = Math.abs(curY - startY);
      boxEl.style.left = `${x}px`;
      boxEl.style.top = `${y}px`;
      boxEl.style.width = `${w}px`;
      boxEl.style.height = `${h}px`;
    });

    window.addEventListener("mouseup", () => {
      if (!dragWrap || !boxEl) return;
      const rectPx = {
        x: parseFloat(boxEl.style.left) || 0,
        y: parseFloat(boxEl.style.top) || 0,
        w: parseFloat(boxEl.style.width) || 0,
        h: parseFloat(boxEl.style.height) || 0,
      };
      const targetWrap = dragWrap;
      boxEl.remove();
      dragWrap = null;
      boxEl = null;
      if (rectPx.w >= 18 && rectPx.h >= 14) {
        cropAndAskAiFromPdfWrap(targetWrap, rectPx);
      }
    });
  }

  function onPdfRendered(effectiveBuild) {
    ms.currentPdfBuild = effectiveBuild || null;
    if (ms.pdfRegionMode) {
      document.querySelectorAll("#srcPages .pdf-page-wrap").forEach((w) => w.classList.add("region-select-mode"));
    }
    if (ms.pdfSearchOpen && $("pdfSearchInput") && $("pdfSearchInput").value.trim()) {
      runPdfSearch();
    }
  }

  function bindPdfToolbarExtras() {
    if ($("btnPdfSearchToggle")) {
      $("btnPdfSearchToggle").addEventListener("click", () => setPdfSearchOpen(!ms.pdfSearchOpen));
    }
    if ($("btnClosePdfSearch")) $("btnClosePdfSearch").addEventListener("click", () => setPdfSearchOpen(false));
    if ($("btnPdfSearchNext")) $("btnPdfSearchNext").addEventListener("click", () => stepPdfSearch(1));
    if ($("btnPdfSearchPrev")) $("btnPdfSearchPrev").addEventListener("click", () => stepPdfSearch(-1));
    if ($("pdfSearchInput")) {
      $("pdfSearchInput").addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          if (ms.pdfSearchMatches.length && $("pdfSearchInput").value.trim() === (ms.pdfSearchMatches[0] && ms.pdfSearchLastQuery)) {
            stepPdfSearch(e.shiftKey ? -1 : 1);
          } else {
            ms.pdfSearchLastQuery = $("pdfSearchInput").value.trim();
            runPdfSearch();
          }
        } else if (e.key === "Escape") {
          setPdfSearchOpen(false);
        }
      });
    }
    if ($("btnPdfRegionAsk")) {
      $("btnPdfRegionAsk").addEventListener("click", () => setPdfRegionMode(!ms.pdfRegionMode));
    }
    bindPdfRegionDragOnContainer();
  }

  /* =========================================================================
   * 6. Export Word (.docx) Tab inside unified Export Modal
   * ========================================================================= */
  function switchExportTab(tab) {
    document.querySelectorAll("#exportModalTabs .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.exptab === tab);
    });
    if ($("exportTab-zip")) $("exportTab-zip").classList.toggle("hidden", tab !== "zip");
    if ($("exportTab-docx")) $("exportTab-docx").classList.toggle("hidden", tab !== "docx");
    if ($("btnConfirmExportZip")) $("btnConfirmExportZip").classList.toggle("hidden", tab !== "zip");
    if ($("btnConfirmExportDocx")) $("btnConfirmExportDocx").classList.toggle("hidden", tab !== "docx");

    if (tab === "docx" && $("docxPandocBadge")) {
      const isMac = /Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent || "");
      const cmd = isMac ? "brew install pandoc" : "winget install JohnMacFarlane.Pandoc";
      $("docxPandocBadge").innerHTML = state.hasPandoc
        ? `✅ <strong>已检测到 Pandoc</strong>：导出 Word 时将自动把所有 LaTeX 数学公式转为 Word 原生可编辑公式（OMML）并处理参考文献。`
        : `ℹ️ <strong>当前使用内置兼容模式</strong>（可直接导出 .docx）。如需将复杂公式转为 Word 原生可编辑公式，可在终端执行 <code>${cmd}</code> 安装 Pandoc 后自动升级。`;
    }
  }

  function bindExportDocxTab() {
    document.querySelectorAll("#exportModalTabs .seg-btn").forEach((b) => {
      b.addEventListener("click", () => switchExportTab(b.dataset.exptab));
    });
    if ($("btnConfirmExportDocx")) {
      $("btnConfirmExportDocx").addEventListener("click", async () => {
        if (!state.currentProject) return showToast("请先打开一个项目");
        if (state.dirty) await saveCurrentFile(true);
        const btn = $("btnConfirmExportDocx");
        const box = $("exportDocxResult");
        btn.disabled = true;
        btn.textContent = "导出 Word 中…";
        if (box) box.classList.add("hidden");
        try {
          const res = await api(
            "POST",
            `/api/projects/${encodeURIComponent(state.currentProject.id)}/export-docx`,
            { reveal: Boolean($("chkExportDocxReveal") && $("chkExportDocxReveal").checked) }
          );
          if (box) {
            const kb = Math.max(1, Math.round((res.size_bytes || 0) / 1024));
            box.className = "test-result ok";
            box.innerHTML = `${escapeHtml(res.message || "导出成功")}（${escapeHtml(res.filename)} · ${kb} KB） <a href="${escapeHtml(res.download_url)}" download="${escapeHtml(res.filename)}" style="margin-left:6px;color:var(--primary);">直接下载</a>`;
            box.classList.remove("hidden");
          }
          showToast(`✅ 已导出 Word：${res.filename}`, 3400);
        } catch (err) {
          if (box) {
            box.className = "test-result err";
            box.textContent = `❌ 导出失败：${err.message}`;
            box.classList.remove("hidden");
          }
        } finally {
          btn.disabled = false;
          btn.textContent = "导出 Word (.docx)";
        }
      });
    }
  }

  /* ---------- Init ---------- */
  bindOutlineModeToggle();
  bindRefPeekPopover();
  bindMathToolsModal();
  bindPdfToolbarExtras();
  bindExportDocxTab();

  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      hideRefPeek();
      if (ms.pdfRegionMode) setPdfRegionMode(false);
    }
  });

  window.HachimitexMathStudio = {
    refreshMathIndex,
    scheduleMathIndexRefresh,
    onCursorMoved,
    onPdfRendered,
    openMathToolsModal,
    setPdfSearchOpen,
    setPdfRegionMode,
  };
})();
