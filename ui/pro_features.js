/* Hachimitex Pro Features Controller (v0.4.0)
 * - Instant Cursor Math Hover Preview (offline MathML)
 * - Formatting Micro-Toolbar & Excel/HTML Table -> booktabs auto-paste
 * - Smart Screenshot Paste Chooser & AI Vision OCR (Formula / Table)
 * - Cross-File Global Find & Replace (⇧⌘F)
 * - File Tree Right-Click Menu, Multi-File Drag-Drop & QuickLook Image Preview
 * - Visual History Diff & One-Click latexdiff Red-Del / Blue-Add PDF
 * - Visual Academic Templates Gallery (11 Curated Templates)
 * - Pre-Submission Paper Health Check
 * - Non-Intrusive Comments & Inline TODOs
 * - Local Zotero 1-Click Sync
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
    openModal,
    closeModal,
    selectProject,
    loadFile,
    saveCurrentFile,
    runCompile,
    refreshProjects,
    renderFileList,
    jumpToLine,
    applyTextPatch,
    recordEditorHistory,
    updateLineNumbers,
    updateCursorPos,
    runAnalyze,
    scheduleAnalyze,
    switchDrawerTab,
    openBibSearchModal,
    refreshProjectBibInfo,
    insertCiteAtCursor,
    insertSnippetAtCursor,
    uploadAndInsertImageBlob,
    readBlobAsDataURL,
    renderPdfPane,
    broadcastPdfState,
    refreshGitHubRepos,
    refreshSnapshots,
    getCursorLineCol,
  } = App;

  const proState = {
    mathPreviewTimer: null,
    lastMathKey: "",
    pendingPasteBlob: null,
    pendingPasteDataUrl: "",
    ocrImageDataUrl: "",
    ocrMimeType: "image/png",
    ocrMode: "auto",
    ocrRunning: false,
    ctxTargetPath: "",
    previewImagePath: "",
    historyData: null,
    lastDiffRes: null,
    diffTargetFile: "",
    diffBaseline: null,
    tplCategory: "全部",
    selectedTplId: "elsevier_journal",
    commentsData: { comments: [], inline_todos: [] },
    pendingCommentQuote: "",
    zoteroSources: [],
    zoteroItems: [],
    zoteroCollections: [],
    zoteroLoaded: false,
  };

  /* =========================================================================
   * 1. Instant Cursor Math Hover Preview (Zero-Compile Offline MathML)
   * ========================================================================= */
  function findMathSpanAtCursor(text, pos) {
    if (!text || pos < 0 || pos > text.length) return null;
    // Limit search window around caret for instant O(1) latency even on 10,000-line papers
    const winStart = Math.max(0, pos - 2400);
    const winEnd = Math.min(text.length, pos + 2400);
    const slice = text.slice(winStart, winEnd);
    const relPos = pos - winStart;

    // Strip comment portion on the caret's line check
    const lineStart = slice.lastIndexOf("\n", Math.max(0, relPos - 1)) + 1;
    const beforeCaretInLine = slice.slice(lineStart, relPos);
    if (/(^|[^\\])%/.test(beforeCaretInLine)) return null;

    const patterns = [
      {
        re: /\\begin\{(equation\*?|align\*?|gather\*?|multline\*?|eqnarray\*?)\}([\s\S]*?)\\end\{\1\}/g,
        display: true,
        label: (m) => m[1],
        extract: (m) => m[0],
      },
      {
        re: /\$\$([\s\S]+?)\$\$/g,
        display: true,
        label: () => "行间 $$",
        extract: (m) => m[1],
      },
      {
        re: /\\\[([\s\S]+?)\\\]/g,
        display: true,
        label: () => "行间 \\[\\]",
        extract: (m) => m[1],
      },
      {
        re: /\\\(([\s\S]+?)\\\)/g,
        display: false,
        label: () => "行内 \\(\\)",
        extract: (m) => m[1],
      },
      {
        re: /(?<!\\)\$(?!\$)([^$\n]+?)(?<!\\)\$/g,
        display: false,
        label: () => "行内 $",
        extract: (m) => m[1],
      },
    ];

    for (const pat of patterns) {
      pat.re.lastIndex = 0;
      let m;
      while ((m = pat.re.exec(slice)) !== null) {
        const s = m.index;
        const e = s + m[0].length;
        if (relPos >= s && relPos <= e) {
          const inner = (pat.extract(m) || "").trim();
          if (!inner) return null;
          return {
            inner,
            display: pat.display,
            label: pat.label(m),
          };
        }
      }
    }
    return null;
  }

  function hideMathHoverPopover() {
    const pop = $("mathHoverPopover");
    if (pop) pop.classList.add("hidden");
    proState.lastMathKey = "";
  }

  function updateMathHoverPreview() {
    const pop = $("mathHoverPopover");
    if (!pop || !window.HachimitexMath || !state.currentFile.endsWith(".tex")) {
      hideMathHoverPopover();
      return;
    }
    // Never overlap floating translation card, paste chooser, or autocomplete popup
    const paraOpen = $("paraTransCard") && !$("paraTransCard").classList.contains("hidden");
    const pasteOpen = $("pasteChoicePopover") && !$("pasteChoicePopover").classList.contains("hidden");
    if (paraOpen || pasteOpen || state.acState.open) {
      hideMathHoverPopover();
      return;
    }
    const ed = $("codeEditor");
    if (!ed) return;
    const found = findMathSpanAtCursor(ed.value, ed.selectionStart);
    if (!found) {
      hideMathHoverPopover();
      return;
    }
    const key = `${found.display ? "D" : "I"}::${found.inner}`;
    if (key === proState.lastMathKey && !pop.classList.contains("hidden")) return;
    proState.lastMathKey = key;

    try {
      const mml = window.HachimitexMath.texMathToMathML(found.inner, found.display);
      $("mathHoverEnv").textContent = found.label;
      $("mathHoverBody").innerHTML = found.display ? `<div class="tex-math-display">${mml}</div>` : mml;
      pop.classList.remove("hidden");
    } catch {
      hideMathHoverPopover();
    }
  }

  function onCursorMoved() {
    clearTimeout(proState.mathPreviewTimer);
    proState.mathPreviewTimer = setTimeout(updateMathHoverPreview, 90);
  }

  /* =========================================================================
   * 2. Formatting Micro-Toolbar & Excel / HTML Table -> booktabs Auto-Paste
   * ========================================================================= */
  function wrapOrInsertSelection(prefix, suffix, placeholder) {
    const ed = $("codeEditor");
    if (!ed) return;
    const s = ed.selectionStart;
    const e = ed.selectionEnd;
    const selected = ed.value.slice(s, e);
    const body = selected || placeholder;
    const replacement = `${prefix}${body}${suffix}`;
    recordEditorHistory({ force: true, kind: "pre_fmt" });
    ed.value = ed.value.slice(0, s) + replacement + ed.value.slice(e);
    ed.focus();
    if (selected) {
      ed.setSelectionRange(s + replacement.length, s + replacement.length);
    } else {
      ed.setSelectionRange(s + prefix.length, s + prefix.length + body.length);
    }
    state.dirty = true;
    $("saveStatus").textContent = "未保存";
    recordEditorHistory({ force: true, kind: "fmt" });
    updateLineNumbers();
    updateCursorPos();
    scheduleAnalyze();
  }

  function escapeLatexCell(cell) {
    const s = String(cell || "").trim();
    if (!s) return "";
    // Preserve inline $...$ math verbatim while escaping prose cells
    const parts = s.split(/(\$[^$]+\$)/g);
    return parts
      .map((part) => {
        if (part.startsWith("$") && part.endsWith("$") && part.length >= 2) return part;
        return part
          .replace(/\\/g, "\\textbackslash{}")
          .replace(/([%&#_{}])/g, "\\$1");
      })
      .join("");
  }

  function rowsToBooktabsLatex(rows) {
    const cleanRows = rows
      .map((r) => r.map((c) => String(c ?? "").trim()))
      .filter((r) => r.some((c) => c.length > 0));
    if (cleanRows.length < 2) return null;
    const colCount = Math.max(...cleanRows.map((r) => r.length));
    if (colCount < 2) return null;

    const normalized = cleanRows.map((r) => {
      const copy = r.slice();
      while (copy.length < colCount) copy.push("");
      return copy;
    });

    // Align numeric columns right/center, first column left
    const aligns = [];
    for (let c = 0; c < colCount; c++) {
      if (c === 0) {
        aligns.push("l");
      } else {
        const bodyCells = normalized.slice(1).map((r) => r[c]).filter(Boolean);
        const numericRatio =
          bodyCells.length > 0
            ? bodyCells.filter((v) => /^[-+]?\d+(\.\d+)?(%|±|\s*\\pm)?/.test(v)).length / bodyCells.length
            : 0;
        aligns.push(numericRatio >= 0.6 ? "c" : "c");
      }
    }

    const headerLine = normalized[0].map((c) => `\\textbf{${escapeLatexCell(c)}}`).join(" & ") + " \\\\";
    const bodyLines = normalized
      .slice(1)
      .map((r) => "    " + r.map((c) => escapeLatexCell(c)).join(" & ") + " \\\\")
      .join("\n");

    return (
      `\n\\begin{table}[htbp]\n` +
      `  \\centering\n` +
      `  \\caption{实验结果对比}\n` +
      `  \\label{tab:results}\n` +
      `  \\begin{tabular}{${aligns.join("")}}\n` +
      `    \\toprule\n` +
      `    ${headerLine}\n` +
      `    \\midrule\n` +
      `${bodyLines}\n` +
      `    \\bottomrule\n` +
      `  \\end{tabular}\n` +
      `\\end{table}\n`
    );
  }

  function tryParseClipboardTable(clipboardData) {
    if (!clipboardData) return null;
    // 1. Check HTML <table> (Excel / Google Sheets / Notion / Webpage table copy)
    const html = clipboardData.getData("text/html") || "";
    if (html && /<table[\s>]/i.test(html)) {
      try {
        const doc = new DOMParser().parseFromString(html, "text/html");
        const table = doc.querySelector("table");
        if (table) {
          const rows = Array.from(table.querySelectorAll("tr")).map((tr) =>
            Array.from(tr.querySelectorAll("th, td")).map((td) => (td.textContent || "").replace(/\s+/g, " ").trim())
          );
          const tex = rowsToBooktabsLatex(rows);
          if (tex) return tex;
        }
      } catch {}
    }
    // 2. Check plain TSV (Excel / Numbers / CSV-tabbed text with >= 2 rows and >= 1 tab per row)
    const plain = clipboardData.getData("text/plain") || "";
    if (plain && plain.includes("\t") && !plain.includes("\\begin{")) {
      const lines = plain.replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n").filter((l) => l.trim().length > 0);
      if (lines.length >= 2) {
        const tabbedLines = lines.filter((l) => l.includes("\t"));
        if (tabbedLines.length >= 2 && tabbedLines.length >= lines.length * 0.7) {
          const rows = lines.map((l) => l.split("\t"));
          const tex = rowsToBooktabsLatex(rows);
          if (tex) return tex;
        }
      }
    }
    return null;
  }

  function closePasteChoicePopover() {
    if ($("pasteChoicePopover")) $("pasteChoicePopover").classList.add("hidden");
    proState.pendingPasteBlob = null;
    proState.pendingPasteDataUrl = "";
  }

  function showPasteChoicePopover(blob) {
    proState.pendingPasteBlob = blob;
    readBlobAsDataURL(blob)
      .then((dataUrl) => {
        proState.pendingPasteDataUrl = dataUrl;
        if ($("pasteChoiceThumb")) $("pasteChoiceThumb").src = dataUrl;
        hideMathHoverPopover();
        if ($("pasteChoicePopover")) $("pasteChoicePopover").classList.remove("hidden");
      })
      .catch(() => {
        uploadAndInsertImageBlob(blob);
      });
  }

  function handleEditorPaste(e) {
    if (!state.currentFile.endsWith(".tex") || !e.clipboardData) return false;

    // A. Clipboard image -> show 1-click smart chooser (Insert Figure vs Vision OCR Formula vs OCR Table)
    const items = e.clipboardData.items || [];
    for (const item of items) {
      if (item.type && item.type.startsWith("image/")) {
        const blob = item.getAsFile();
        if (blob) {
          e.preventDefault();
          showPasteChoicePopover(blob);
          return true;
        }
      }
    }

    // B. Excel / HTML / TSV table -> instant booktabs three-line table!
    const booktabsTex = tryParseClipboardTable(e.clipboardData);
    if (booktabsTex) {
      e.preventDefault();
      insertSnippetAtCursor(booktabsTex, "");
      showToast(adaptShortcuts("✅ 已自动将表格转换为 booktabs 三线表（按 ⌘Z 可撤回）"), 3400);
      return true;
    }

    return false;
  }

  function bindFormatToolbar() {
    const bar = $("editorFormatBar");
    if (!bar) return;

    const figInput = document.createElement("input");
    figInput.type = "file";
    figInput.accept = "image/*";
    figInput.className = "hidden";
    document.body.appendChild(figInput);
    figInput.addEventListener("change", () => {
      const f = figInput.files && figInput.files[0];
      figInput.value = "";
      if (f) uploadAndInsertImageBlob(f, f.name);
    });

    bar.querySelectorAll("[data-fmt]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const act = btn.dataset.fmt;
        if (act === "bold") wrapOrInsertSelection("\\textbf{", "}", "加粗文本");
        else if (act === "italic") wrapOrInsertSelection("\\emph{", "}", "强调文本");
        else if (act === "inline_math") wrapOrInsertSelection("$", "$", "x_i");
        else if (act === "equation") {
          wrapOrInsertSelection("\n\\begin{equation}\n  ", "\n  \\label{eq:new}\n\\end{equation}\n", "y = f(x)");
        } else if (act === "cite") {
          openBibSearchModal();
        } else if (act === "figure") {
          figInput.click();
        } else if (act === "table") {
          const tpl =
            "\n\\begin{table}[htbp]\n" +
            "  \\centering\n" +
            "  \\caption{实验结果对比}\n" +
            "  \\label{tab:comparison}\n" +
            "  \\begin{tabular}{lcc}\n" +
            "    \\toprule\n" +
            "    \\textbf{方法} & \\textbf{指标 A} & \\textbf{指标 B} \\\\\n" +
            "    \\midrule\n" +
            "    Baseline & 82.4 & 79.1 \\\\\n" +
            "    \\textbf{Ours} & \\textbf{88.7} & \\textbf{85.3} \\\\\n" +
            "    \\bottomrule\n" +
            "  \\end{tabular}\n" +
            "\\end{table}\n";
          insertSnippetAtCursor(tpl, "booktabs 三线表");
        } else if (act === "ocr") {
          openVisionOcrModal();
        } else if (act === "inline_edit") {
          window.HachimitexAgent?.openInlineEdit?.();
        } else if (act === "fold_proofs") {
          App.toggleFoldProofs?.();
        } else if (act === "math_tools") {
          window.HachimitexMathStudio?.openMathToolsModal?.("notation");
        } else if (act === "beamer_frame") {
          window.HachimitexV07?.runBeamerFramePreview?.();
        } else if (act === "journal_convert") {
          window.HachimitexV07?.openJournalConvertModal?.();
        } else if (act === "global_search") {
          openGlobalSearch();
        } else if (act === "comment") {
          openQuickAddComment();
        } else if (act === "diff") {
          openHistoryDiffModal();
        } else if (act === "health") {
          openHealthCheckModal();
        }
      });
    });

    // Paste choice popover actions
    if ($("btnClosePasteChoice")) $("btnClosePasteChoice").addEventListener("click", closePasteChoicePopover);
    if ($("btnPasteAsFigure")) {
      $("btnPasteAsFigure").addEventListener("click", () => {
        const blob = proState.pendingPasteBlob;
        closePasteChoicePopover();
        if (blob) uploadAndInsertImageBlob(blob);
      });
    }
    if ($("btnPasteOcrFormula")) {
      $("btnPasteOcrFormula").addEventListener("click", () => {
        const dataUrl = proState.pendingPasteDataUrl;
        const mime = (proState.pendingPasteBlob && proState.pendingPasteBlob.type) || "image/png";
        closePasteChoicePopover();
        openVisionOcrModal({ dataUrl, mime, mode: "formula", autoRun: true });
      });
    }
    if ($("btnPasteOcrTable")) {
      $("btnPasteOcrTable").addEventListener("click", () => {
        const dataUrl = proState.pendingPasteDataUrl;
        const mime = (proState.pendingPasteBlob && proState.pendingPasteBlob.type) || "image/png";
        closePasteChoicePopover();
        openVisionOcrModal({ dataUrl, mime, mode: "table", autoRun: true });
      });
    }
  }

  /* =========================================================================
   * 3. AI Vision OCR Modal (Single or Multi-Page Handwritten Derivation -> LaTeX)
   * ========================================================================= */
  proState.ocrImages = []; // [{id, dataUrl, mime}]

  function setOcrMode(mode) {
    proState.ocrMode = mode;
    document.querySelectorAll("#ocrModeGroup .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.ocrmode === mode);
    });
    if ($("ocrVerifyRow")) {
      $("ocrVerifyRow").classList.toggle("hidden", mode !== "derivation");
    }
  }

  function renderOcrPagesUI() {
    const imgs = proState.ocrImages || [];
    const primary = imgs[0] || null;
    proState.ocrImageDataUrl = primary ? primary.dataUrl : "";
    proState.ocrMimeType = primary ? primary.mime : "image/png";

    const imgEl = $("ocrPreviewImg");
    const ph = $("ocrDropPlaceholder");
    const btn = $("btnRunVisionOcr");
    const strip = $("ocrPageStrip");

    if (primary) {
      imgEl.src = imgs[imgs.length - 1].dataUrl;
      imgEl.classList.remove("hidden");
      ph.classList.add("hidden");
      btn.disabled = false;
      btn.textContent = imgs.length > 1 ? `识别全部 ${imgs.length} 页` : "开始识别";
    } else {
      imgEl.src = "";
      imgEl.classList.add("hidden");
      ph.classList.remove("hidden");
      btn.disabled = true;
      btn.textContent = "开始识别";
    }

    if (strip) {
      if (imgs.length === 0) {
        strip.classList.add("hidden");
        strip.innerHTML = "";
      } else {
        strip.classList.remove("hidden");
        strip.innerHTML =
          imgs
            .map(
              (im, idx) => `
              <div class="ocr-page-thumb" data-id="${escapeHtml(im.id)}">
                <img src="${im.dataUrl}" alt="第 ${idx + 1} 页" />
                <span class="ocr-page-idx">P${idx + 1}</span>
                <button type="button" class="ocr-page-rm" data-rm="${escapeHtml(im.id)}" title="移除">×</button>
              </div>`
            )
            .join("") +
          `<button type="button" id="btnOcrClearAll" class="btn btn-xs btn-subtle" style="align-self:center;">清空</button>`;
        strip.querySelectorAll(".ocr-page-rm").forEach((b) => {
          b.addEventListener("click", (e) => {
            e.stopPropagation();
            proState.ocrImages = proState.ocrImages.filter((x) => x.id !== b.dataset.rm);
            renderOcrPagesUI();
          });
        });
        strip.querySelectorAll(".ocr-page-thumb img").forEach((imEl, i) => {
          imEl.addEventListener("click", () => {
            if (proState.ocrImages[i] && $("ocrPreviewImg")) {
              $("ocrPreviewImg").src = proState.ocrImages[i].dataUrl;
            }
          });
        });
        if ($("btnOcrClearAll")) {
          $("btnOcrClearAll").addEventListener("click", () => {
            proState.ocrImages = [];
            renderOcrPagesUI();
          });
        }
      }
    }
  }

  function addOcrPageImage(dataUrl, mime = "image/png", { replace = false } = {}) {
    if (!dataUrl) {
      if (replace) {
        proState.ocrImages = [];
        renderOcrPagesUI();
      }
      return;
    }
    const item = { id: `ocr_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`, dataUrl, mime: mime || "image/png" };
    if (replace) {
      proState.ocrImages = [item];
    } else {
      proState.ocrImages.push(item);
      if (proState.ocrImages.length > 6) {
        proState.ocrImages = proState.ocrImages.slice(-6);
        showToast("单次最多同时识别 6 页图片", 2200);
      }
      if (proState.ocrImages.length >= 2 && proState.ocrMode === "auto") {
        setOcrMode("derivation");
      }
    }
    renderOcrPagesUI();
  }

  function setOcrPreviewImage(dataUrl, mime = "image/png") {
    addOcrPageImage(dataUrl, mime, { replace: true });
  }

  function refreshOcrMathPreview() {
    const code = ($("ocrResultCode") ? $("ocrResultCode").value : "").trim();
    const box = $("ocrMathPreview");
    if (!box || !window.HachimitexMath) return;
    if (!code || code.includes("\\begin{table") || code.includes("\\begin{tabular") || code.includes("\\begin{tikzcd") || code.includes("\\begin{tikzpicture")) {
      box.classList.add("hidden");
      box.innerHTML = "";
      return;
    }
    try {
      if (code.includes("\\begin{theorem") || code.includes("\\begin{proof") || code.includes("\\begin{lemma")) {
        box.innerHTML = window.HachimitexMath.renderLatexProse(code);
      } else {
        let inner = code;
        if (inner.startsWith("$$") && inner.endsWith("$$")) inner = inner.slice(2, -2).trim();
        else if (inner.startsWith("\\[") && inner.endsWith("\\]")) inner = inner.slice(2, -2).trim();
        else if (inner.startsWith("$") && inner.endsWith("$")) inner = inner.slice(1, -1).trim();
        box.innerHTML = window.HachimitexMath.texMathToMathML(inner, true);
      }
      box.classList.remove("hidden");
    } catch {
      box.classList.add("hidden");
    }
  }

  async function runVisionOcr() {
    const imgs = proState.ocrImages || [];
    if (proState.ocrRunning || imgs.length === 0) return;
    proState.ocrRunning = true;
    const btn = $("btnRunVisionOcr");
    const note = $("ocrStatusNote");
    const revCard = $("ocrReviewCard");
    if (revCard) revCard.classList.add("hidden");
    btn.disabled = true;
    btn.textContent = imgs.length > 1 ? `识别 ${imgs.length} 页中…` : "视觉识别中…";
    note.classList.remove("hidden");
    note.textContent =
      imgs.length > 1
        ? `正在将 ${imgs.length} 页手写推导按顺序发送给视觉大模型合并转写为 LaTeX，请稍候…`
        : "正在调用已绑定的多模态大模型识别图片中的公式、推导或表格，请稍候…";

    try {
      const verify = proState.ocrMode === "derivation" && Boolean($("chkOcrVerifyDeriv") && $("chkOcrVerifyDeriv").checked);
      const res = await api("POST", "/api/ai/vision-ocr", {
        image_base64: imgs[0].dataUrl,
        mime_type: imgs[0].mime,
        extra_images: imgs.slice(1).map((x) => ({ image_base64: x.dataUrl, mime_type: x.mime })),
        mode: proState.ocrMode,
        verify_derivation: verify,
      });
      if (!res.ok) {
        note.textContent = `⚠️ ${res.error || "识别未成功"}`;
        if (res.latex) {
          $("ocrResultCode").value = res.latex;
          $("ocrResultWrap").classList.remove("hidden");
          $("btnInsertOcrLatex").classList.remove("hidden");
          $("btnCopyOcrLatex").classList.remove("hidden");
          refreshOcrMathPreview();
        }
        return;
      }
      note.classList.add("hidden");
      $("ocrResultCode").value = res.latex || "";
      const pgInfo = (res.page_count || 1) > 1 ? ` · ${res.page_count} 页` : "";
      $("ocrElapsedBadge").textContent = `${res.mode || "AI"}${pgInfo} · ${res.elapsed_ms || 0}ms`;
      $("ocrResultWrap").classList.remove("hidden");
      $("btnInsertOcrLatex").classList.remove("hidden");
      $("btnCopyOcrLatex").classList.remove("hidden");
      if (revCard && res.review_notes) {
        revCard.innerHTML = `<div class="ocr-review-title">推导核查与符号检查报告</div><div class="ocr-review-body">${
          window.HachimitexMath ? window.HachimitexMath.renderLatexProse(res.review_notes) : escapeHtml(res.review_notes).replace(/\n/g, "<br>")
        }</div>`;
        revCard.classList.remove("hidden");
      }
      refreshOcrMathPreview();
    } catch (err) {
      note.textContent = `❌ 识别失败：${err.message}`;
    } finally {
      proState.ocrRunning = false;
      renderOcrPagesUI();
    }
  }

  function openVisionOcrModal({ dataUrl = "", mime = "image/png", mode = "auto", autoRun = false } = {}) {
    setOcrMode(mode);
    $("ocrStatusNote").classList.add("hidden");
    $("ocrResultWrap").classList.add("hidden");
    if ($("ocrReviewCard")) $("ocrReviewCard").classList.add("hidden");
    $("btnInsertOcrLatex").classList.add("hidden");
    $("btnCopyOcrLatex").classList.add("hidden");
    setOcrPreviewImage(dataUrl, mime);
    openModal("modalVisionOcr");
    setTimeout(() => {
      if ($("ocrDropZone")) $("ocrDropZone").focus();
      if (autoRun && dataUrl) runVisionOcr();
    }, 60);
  }

  function bindVisionOcrModal() {
    document.querySelectorAll("#ocrModeGroup .seg-btn").forEach((b) => {
      b.addEventListener("click", () => setOcrMode(b.dataset.ocrmode));
    });

    const loadOcrFiles = async (fileList) => {
      const files = Array.from(fileList || []).filter((f) => f && f.type && f.type.startsWith("image/"));
      for (const f of files) {
        const dataUrl = await readBlobAsDataURL(f);
        addOcrPageImage(dataUrl, f.type || "image/png", { replace: false });
      }
    };

    if ($("ocrFileInput")) {
      $("ocrFileInput").addEventListener("change", () => {
        const files = $("ocrFileInput").files;
        if (files && files.length) loadOcrFiles(files);
        $("ocrFileInput").value = "";
      });
    }

    const dz = $("ocrDropZone");
    if (dz) {
      dz.addEventListener("click", () => {
        if ((!proState.ocrImages || proState.ocrImages.length === 0) && $("ocrFileInput")) $("ocrFileInput").click();
      });
      dz.addEventListener("dragover", (e) => {
        e.preventDefault();
        dz.classList.add("drag-over");
      });
      dz.addEventListener("dragleave", () => dz.classList.remove("drag-over"));
      dz.addEventListener("drop", (e) => {
        e.preventDefault();
        dz.classList.remove("drag-over");
        loadOcrFiles(e.dataTransfer && e.dataTransfer.files);
      });
    }

    window.addEventListener("paste", (e) => {
      const modal = $("modalVisionOcr");
      if (!modal || modal.classList.contains("hidden")) return;
      const items = (e.clipboardData && e.clipboardData.items) || [];
      const blobs = [];
      for (const item of items) {
        if (item.type && item.type.startsWith("image/")) {
          const blob = item.getAsFile();
          if (blob) blobs.push(blob);
        }
      }
      if (blobs.length) {
        e.preventDefault();
        loadOcrFiles(blobs);
      }
    });

    if ($("btnRunVisionOcr")) $("btnRunVisionOcr").addEventListener("click", runVisionOcr);
    if ($("ocrResultCode")) $("ocrResultCode").addEventListener("input", refreshOcrMathPreview);
    if ($("btnCopyOcrLatex")) {
      $("btnCopyOcrLatex").addEventListener("click", async () => {
        const code = ($("ocrResultCode").value || "").trim();
        if (!code) return;
        try {
          await navigator.clipboard.writeText(code);
          showToast("已复制识别的 LaTeX 代码");
        } catch {
          showToast("复制失败，请手动全选复制");
        }
      });
    }
    if ($("btnInsertOcrLatex")) {
      $("btnInsertOcrLatex").addEventListener("click", () => {
        const code = ($("ocrResultCode").value || "").trim();
        if (!code) return;
        closeModal("modalVisionOcr");
        insertSnippetAtCursor(code + "\n", "AI 识别的 LaTeX");
      });
    }
  }

  /* =========================================================================
   * 4. Cross-File Global Find & Replace (⇧⌘F)
   * ========================================================================= */
  function openGlobalSearch(prefill = "") {
    if (!state.currentProject) return showToast("请先打开一个项目");
    const ed = $("codeEditor");
    let q = prefill;
    if (!q && ed && ed.selectionStart !== ed.selectionEnd) {
      const sel = ed.value.slice(ed.selectionStart, ed.selectionEnd);
      if (!sel.includes("\n") && sel.length <= 80) q = sel;
    }
    if (q && $("globalSearchInput")) $("globalSearchInput").value = q;
    openModal("modalGlobalSearch");
    setTimeout(() => {
      if ($("globalSearchInput")) {
        $("globalSearchInput").focus();
        $("globalSearchInput").select();
        if ($("globalSearchInput").value.trim()) runGlobalSearch();
      }
    }, 50);
  }

  async function runGlobalSearch() {
    if (!state.currentProject) return;
    const query = ($("globalSearchInput").value || "").trim();
    if (!query) return showToast("请输入要跨文件搜索的关键词");
    if (state.dirty) await saveCurrentFile(true);

    $("globalSearchSummary").textContent = "正在扫描项目全部源码文件…";
    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/search`, {
        query,
        case_sensitive: Boolean($("chkGlobalCase").checked),
        regex: Boolean($("chkGlobalRegex").checked),
      });
      const groups = res.matches || [];
      $("globalSearchSummary").textContent =
        groups.length === 0
          ? `未在项目文件中找到 “${query}”。`
          : `共在 ${groups.length} 个文件中找到 ${res.total_matches} 处匹配，点击任意行直接打开文件并跳转：`;

      if (groups.length === 0) {
        $("globalSearchResults").innerHTML = `<div class="muted-hint">没有匹配结果。</div>`;
        return;
      }

      let html = "";
      for (const grp of groups) {
        const fpath = grp.file || "";
        const list = grp.hits || [];
        html += `<div class="gs-file-group">
          <div class="gs-file-head"><span>${escapeHtml(fpath)}</span><span class="badge badge-muted">${list.length}</span></div>`;
        for (const m of list) {
          const raw = m.preview || "";
          const c0 = Math.max(0, (m.col || 1) - 1);
          const mLen = Boolean($("chkGlobalRegex").checked) ? Math.min(20, Math.max(1, raw.length - c0)) : query.length;
          const pre = escapeHtml(raw.slice(0, c0));
          const hit = escapeHtml(raw.slice(c0, c0 + mLen));
          const post = escapeHtml(raw.slice(c0 + mLen));
          html += `<div class="gs-hit-row" data-file="${escapeHtml(fpath)}" data-line="${m.line}">
            <span class="gs-line-no">L${m.line}</span>
            <span class="gs-line-txt">${pre}<mark class="gs-hit-mark">${hit}</mark>${post}</span>
          </div>`;
        }
        html += `</div>`;
      }
      $("globalSearchResults").innerHTML = html;
      $("globalSearchResults").querySelectorAll(".gs-hit-row").forEach((row) => {
        row.addEventListener("click", async () => {
          const f = row.dataset.file;
          const ln = Number(row.dataset.line || 1);
          closeModal("modalGlobalSearch");
          if (f !== state.currentFile) {
            if (state.dirty) await saveCurrentFile(true);
            await loadFile(f);
          }
          jumpToLine(ln, { flash: true });
        });
      });
    } catch (err) {
      $("globalSearchSummary").textContent = `❌ 搜索失败：${err.message}`;
    }
  }

  async function runGlobalReplaceAll() {
    if (!state.currentProject) return;
    const query = ($("globalSearchInput").value || "").trim();
    const replacement = $("globalReplaceInput").value || "";
    if (!query) return showToast("请先输入查找关键词");
    if (!window.confirm(`确定在全项目所有源码文件中将「${query}」替换为「${replacement}」吗？（系统会自动先创建一个安全快照）`)) {
      return;
    }
    if (state.dirty) await saveCurrentFile(true);

    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/replace-all`, {
        query,
        replacement,
        case_sensitive: Boolean($("chkGlobalCase").checked),
        regex: Boolean($("chkGlobalRegex").checked),
      });
      const changedList = res.changed_files || [];
      if (changedList.some((c) => c.file === state.currentFile)) {
        await loadFile(state.currentFile);
      }
      showToast(`✅ 已替换 ${res.total_replacements || 0} 处（涉及 ${changedList.length} 个文件，已自动备份快照）`, 4000);
      await runGlobalSearch();
    } catch (err) {
      showToast(`全局替换失败：${err.message}`, 4000);
    }
  }

  function bindGlobalSearchModal() {
    if ($("btnRunGlobalSearch")) $("btnRunGlobalSearch").addEventListener("click", runGlobalSearch);
    if ($("btnRunGlobalReplace")) $("btnRunGlobalReplace").addEventListener("click", runGlobalReplaceAll);
    if ($("globalSearchInput")) {
      $("globalSearchInput").addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          runGlobalSearch();
        }
      });
    }
  }

  /* =========================================================================
   * 5. File Tree Right-Click Menu, Multi-File Drag-Drop & Image Lightbox
   * ========================================================================= */
  const IMAGE_EXTS = new Set([".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"]);

  function closeFileContextMenu() {
    if ($("fileContextMenu")) $("fileContextMenu").classList.add("hidden");
  }

  function openFileContextMenu(e, relPath) {
    e.preventDefault();
    e.stopPropagation();
    proState.ctxTargetPath = relPath;
    const menu = $("fileContextMenu");
    if (!menu) return;
    const isTex = relPath.toLowerCase().endsWith(".tex");
    const ext = relPath.includes(".") ? "." + relPath.split(".").pop().toLowerCase() : "";
    const isImg = IMAGE_EXTS.has(ext);
    const setMainBtn = menu.querySelector('[data-act="set-main"]');
    const prevImgBtn = menu.querySelector('[data-act="preview-img"]');
    const insImgBtn = menu.querySelector('[data-act="insert-img"]');
    if (setMainBtn) setMainBtn.classList.toggle("hidden", !isTex);
    if (prevImgBtn) prevImgBtn.classList.toggle("hidden", !isImg);
    if (insImgBtn) insImgBtn.classList.toggle("hidden", !isImg);

    menu.classList.remove("hidden");
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const mw = menu.offsetWidth || 190;
    const mh = menu.offsetHeight || 200;
    menu.style.left = `${Math.min(e.clientX, vw - mw - 10)}px`;
    menu.style.top = `${Math.min(e.clientY, vh - mh - 10)}px`;
  }

  function insertImagePathSnippet(relPath) {
    const stem = relPath.split("/").pop().replace(/\.[^.]+$/, "").replace(/[^a-zA-Z0-9_-]/g, "_");
    const snippet = `\n\\begin{figure}[htbp]\n  \\centering\n  \\includegraphics[width=0.85\\linewidth]{${relPath}}\n  \\caption{在此输入图注}\n  \\label{fig:${stem || "figure"}}\n\\end{figure}\n`;
    insertSnippetAtCursor(snippet, relPath);
  }

  function openImagePreview(relPath) {
    if (!state.currentProject) return;
    proState.previewImagePath = relPath;
    $("imgPreviewTitle").textContent = `图片预览 · ${relPath}`;
    const img = $("imgPreviewEl");
    const meta = $("imgPreviewMeta");
    meta.textContent = "正在加载图片…";
    img.onload = () => {
      const w = img.naturalWidth || 0;
      const h = img.naturalHeight || 0;
      const lowNote = w > 0 && h > 0 && Math.max(w, h) < 600 ? " · ⚠️ 分辨率偏低（投稿建议 ≥ 600px 或矢量 PDF/EPS）" : " · 分辨率良好";
      meta.textContent = w ? `${relPath} · ${w} × ${h} px${lowNote}` : relPath;
    };
    img.src = `/api/projects/${encodeURIComponent(state.currentProject.id)}/raw?path=${encodeURIComponent(relPath)}&v=${Date.now()}`;
    openModal("modalImagePreview");
  }

  async function uploadMultipleProjectFiles(fileList) {
    if (!state.currentProject || !fileList || !fileList.length) return;
    const files = Array.from(fileList);
    let okCount = 0;
    for (const f of files) {
      try {
        const dataUrl = await readBlobAsDataURL(f);
        const ext = f.name.includes(".") ? "." + f.name.split(".").pop().toLowerCase() : "";
        const rel = IMAGE_EXTS.has(ext) ? `figures/${f.name}` : f.name;
        const res = await api(
          "POST",
          `/api/projects/${encodeURIComponent(state.currentProject.id)}/upload-file`,
          { rel_path: rel, data_base64: dataUrl }
        );
        if (res.files) state.files = res.files;
        okCount++;
      } catch (err) {
        showToast(`导入 ${f.name} 失败：${err.message}`, 3600);
      }
    }
    renderFileList();
    if (okCount > 0) showToast(`✅ 已导入 ${okCount} 个文件到当前项目`, 2800);
  }

  function bindFileTreePro() {
    document.addEventListener("click", (e) => {
      if (!e.target.closest("#fileContextMenu")) closeFileContextMenu();
    });

    const menu = $("fileContextMenu");
    if (menu) {
      menu.querySelectorAll(".file-ctx-item").forEach((item) => {
        item.addEventListener("click", async () => {
          const act = item.dataset.act;
          const target = proState.ctxTargetPath;
          closeFileContextMenu();
          if (!state.currentProject || !target) return;

          if (act === "set-main") {
            const res = await api(
              "POST",
              `/api/projects/${encodeURIComponent(state.currentProject.id)}/set-main`,
              { main_file: target }
            );
            state.currentProject = res.project;
            renderFileList();
            showToast(`已将 ${target} 设为主编译文件（⌘B 将直接编译它）`, 3000);
          } else if (act === "preview-img") {
            openImagePreview(target);
          } else if (act === "insert-img") {
            insertImagePathSnippet(target);
          } else if (act === "rename") {
            const next = window.prompt("输入新的相对路径 / 文件名：", target);
            if (!next || next.trim() === target) return;
            try {
              const res = await api(
                "POST",
                `/api/projects/${encodeURIComponent(state.currentProject.id)}/file/rename`,
                { old_path: target, new_path: next.trim() }
              );
              state.files = res.files || [];
              if (res.project) state.currentProject = res.project;
              if (state.currentFile === target) {
                await loadFile(res.new_path);
              } else {
                renderFileList();
              }
              showToast(`已重命名为 ${res.new_path}`);
            } catch (err) {
              showToast(`重命名失败：${err.message}`, 3600);
            }
          } else if (act === "new-subfolder") {
            const base = target.includes("/") ? target.slice(0, target.lastIndexOf("/") + 1) : "";
            const folder = window.prompt("输入要创建的子文件夹路径（如 sections 或 figures/ablation）：", base + "sections");
            if (!folder || !folder.trim()) return;
            await api(
              "POST",
              `/api/projects/${encodeURIComponent(state.currentProject.id)}/mkdir`,
              { folder: folder.trim() }
            );
            showToast(`已创建目录 ${folder.trim()}`);
          } else if (act === "reveal") {
            await api(
              "POST",
              `/api/projects/${encodeURIComponent(state.currentProject.id)}/file/reveal`,
              { path: target }
            );
          } else if (act === "delete") {
            if (!window.confirm(`确定删除文件 ${target} 吗？此操作无法撤销。`)) return;
            try {
              const res = await api(
                "POST",
                `/api/projects/${encodeURIComponent(state.currentProject.id)}/file/delete`,
                { path: target }
              );
              state.files = res.files || [];
              renderFileList();
              if (state.currentFile === target) {
                const fallback = state.files.find((x) => x.editable);
                if (fallback) await loadFile(fallback.path);
              }
              showToast(`已删除 ${target}`);
            } catch (err) {
              showToast(`删除失败：${err.message}`, 3600);
            }
          }
        });
      });
    }

    if ($("btnNewFolder")) {
      $("btnNewFolder").addEventListener("click", async () => {
        if (!state.currentProject) return;
        const folder = window.prompt("新建子文件夹路径（如 sections、figures、appendix）：", "sections");
        if (!folder || !folder.trim()) return;
        try {
          await api(
            "POST",
            `/api/projects/${encodeURIComponent(state.currentProject.id)}/mkdir`,
            { folder: folder.trim() }
          );
          showToast(`已创建文件夹 ${folder.trim()}（新建文件时可填 ${folder.trim()}/part.tex）`, 3200);
        } catch (err) {
          showToast(`创建失败：${err.message}`, 3500);
        }
      });
    }

    if ($("btnUploadProjectFiles") && $("hiddenFileUploadInput")) {
      $("btnUploadProjectFiles").addEventListener("click", () => $("hiddenFileUploadInput").click());
      $("hiddenFileUploadInput").addEventListener("change", () => {
        const files = $("hiddenFileUploadInput").files;
        if (files && files.length) uploadMultipleProjectFiles(files);
        $("hiddenFileUploadInput").value = "";
      });
    }

    const fl = $("fileList");
    if (fl) {
      fl.addEventListener("dragover", (e) => {
        if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) {
          e.preventDefault();
          fl.classList.add("drag-over");
        }
      });
      fl.addEventListener("dragleave", () => fl.classList.remove("drag-over"));
      fl.addEventListener("drop", (e) => {
        e.preventDefault();
        fl.classList.remove("drag-over");
        if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
          uploadMultipleProjectFiles(e.dataTransfer.files);
        }
      });
    }

    // Image lightbox actions
    if ($("btnImgInsertFig")) {
      $("btnImgInsertFig").addEventListener("click", () => {
        const p = proState.previewImagePath;
        closeModal("modalImagePreview");
        if (p) insertImagePathSnippet(p);
      });
    }
    if ($("btnImgReveal")) {
      $("btnImgReveal").addEventListener("click", async () => {
        if (!state.currentProject || !proState.previewImagePath) return;
        await api(
          "POST",
          `/api/projects/${encodeURIComponent(state.currentProject.id)}/file/reveal`,
          { path: proState.previewImagePath }
        );
      });
    }
  }

  /* =========================================================================
   * 6. Visual History Diff & One-Click latexdiff Red-Del / Blue-Add PDF
   * ========================================================================= */
  async function openHistoryDiffModal() {
    if (!state.currentProject) return showToast("请先打开一个项目");
    if (state.dirty) await saveCurrentFile(true);
    openModal("modalHistoryDiff");
    $("diffViewerBody").innerHTML = `<div class="muted-hint">正在加载本地快照与 Git 历史记录…</div>`;

    try {
      const hist = await api("GET", `/api/projects/${encodeURIComponent(state.currentProject.id)}/history`);
      proState.historyData = hist;
      if ($("diffEngineHint")) {
        $("diffEngineHint").textContent = hist.has_latexdiff_cli
          ? "✅ 本机已安装 latexdiff CLI，将使用标准学术 latexdiff 生成红删蓝增对比 PDF。"
          : "提示：本机未装 latexdiff CLI，将自动启用内置纯 Python 学术 Diff 引擎生成红删蓝增对比 PDF。";
      }

      // Populate .tex files selector
      const texFiles = (state.files || []).filter((f) => f.path.endsWith(".tex")).map((f) => f.path);
      const targetFile = texFiles.includes(state.currentFile) ? state.currentFile : (state.currentProject.main_file || texFiles[0] || "main.tex");
      proState.diffTargetFile = targetFile;
      $("diffFileSelect").innerHTML = texFiles
        .map((p) => `<option value="${escapeHtml(p)}"${p === targetFile ? " selected" : ""}>${escapeHtml(p)}</option>`)
        .join("");

      // Populate baselines (snapshots + git commits)
      const opts = [];
      for (const s of hist.snapshots || []) {
        const dt = new Date((s.created_at || 0) * 1000).toLocaleString();
        opts.push({
          val: `snapshot::${s.id}`,
          label: `[本地快照] ${s.message} (${dt})`,
        });
      }
      for (const c of hist.commits || []) {
        const shortSha = c.short || c.hash || "";
        const refSha = c.sha || shortSha;
        const who = c.author ? `@${c.author} · ` : "";
        opts.push({
          val: `git::${refSha}`,
          label: `[Git ${shortSha}] ${who}${c.message} (${c.ago || c.relative || ""})`,
        });
      }

      if (opts.length === 0) {
        $("diffBaselineSelect").innerHTML = `<option value="">暂无历史版本（点右侧「+ 存当前快照」创建基准）</option>`;
        $("diffStatsBar").textContent = "当前项目尚无本地快照或 Git 提交历史。点击「+ 存当前快照」保存一个基准版本，修改论文后即可在此对比红绿差异或生成审稿对比 PDF。";
        $("diffViewerBody").innerHTML = `<div class="muted-hint">还没有可对比的历史版本。</div>`;
        return;
      }

      $("diffBaselineSelect").innerHTML = opts
        .map((o) => `<option value="${escapeHtml(o.val)}">${escapeHtml(o.label)}</option>`)
        .join("");
      await loadSelectedDiff();
    } catch (err) {
      $("diffViewerBody").innerHTML = `<div class="muted-hint">加载历史失败：${escapeHtml(err.message)}</div>`;
    }
  }

  function parseSelectedBaseline() {
    const val = ($("diffBaselineSelect") && $("diffBaselineSelect").value) || "";
    const idx = val.indexOf("::");
    if (idx < 0) return null;
    return { source_kind: val.slice(0, idx), ref_id: val.slice(idx + 2) };
  }

  async function loadSelectedDiff() {
    const base = parseSelectedBaseline();
    const relPath = ($("diffFileSelect") && $("diffFileSelect").value) || state.currentFile;
    proState.diffBaseline = base;
    proState.diffTargetFile = relPath;
    if (!base || !state.currentProject) return;

    $("diffViewerBody").innerHTML = `<div class="muted-hint">正在计算差异…</div>`;
    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/diff`, {
        source_kind: base.source_kind,
        ref_id: base.ref_id,
        file: relPath,
      });
      proState.lastDiffRes = res;
      $("diffStatsBar").innerHTML = `
        <span>对比文件：<code>${escapeHtml(relPath)}</code></span>
        <span class="badge badge-ok">+${res.added_lines || 0} 行新增</span>
        <span class="badge badge-err">-${res.removed_lines || 0} 行删除</span>
        <span class="badge badge-muted">${res.hunk_count || 0} 处修改块</span>
      `;
      const hunks = res.hunks || [];
      if (hunks.length === 0) {
        $("diffViewerBody").innerHTML = `<div class="muted-hint">✅ 当前文件与所选历史版本完全一致，无文字差异。</div>`;
        return;
      }

      $("diffViewerBody").innerHTML = hunks
        .map((h, idx) => {
          const rowsHtml = (h.rows || [])
            .map((r) => {
              const cls = r.kind === "eq" ? "ctx" : r.kind;
              const sign = r.kind === "del" ? "-" : r.kind === "add" ? "+" : " ";
              const ln = r.kind === "del" ? r.old_ln || "" : r.new_ln || "";
              return `<div class="diff-line ${escapeHtml(cls)}">
                <span class="diff-line-num">${ln}</span>
                <span class="diff-line-sign">${sign}</span>
                <span>${escapeHtml(r.text || "")}</span>
              </div>`;
            })
            .join("");
          return `<div class="diff-hunk">
            <div class="diff-hunk-head">
              <span>变更块 #${idx + 1} · 原文 L${h.change_old_start + 1}–${Math.max(h.change_old_start + 1, h.change_old_end)} → 现文 L${h.change_new_start + 1}–${Math.max(h.change_new_start + 1, h.change_new_end)}</span>
              <button type="button" class="btn btn-xs btn-subtle btn-revert-hunk" data-idx="${idx}">还原此段</button>
            </div>
            <div class="diff-code-table">${rowsHtml}</div>
          </div>`;
        })
        .join("");

      $("diffViewerBody").querySelectorAll(".btn-revert-hunk").forEach((btn) => {
        btn.addEventListener("click", () => revertDiffHunk(Number(btn.dataset.idx)));
      });
    } catch (err) {
      $("diffViewerBody").innerHTML = `<div class="muted-hint">对比失败：${escapeHtml(err.message)}</div>`;
    }
  }

  async function revertDiffHunk(hunkIdx) {
    const res = proState.lastDiffRes;
    if (!res || !res.hunks || !res.hunks[hunkIdx]) return;
    const h = res.hunks[hunkIdx];
    const relPath = proState.diffTargetFile;
    if (relPath !== state.currentFile) {
      if (state.dirty) await saveCurrentFile(true);
      await loadFile(relPath);
    }
    const ed = $("codeEditor");
    const lines = ed.value.split("\n");
    const oldLines = h.change_old_end > h.change_old_start ? String(h.old_chunk || "").split("\n") : [];
    lines.splice(h.change_new_start, h.change_new_end - h.change_new_start, ...oldLines);
    const updated = lines.join("\n");
    recordEditorHistory({ force: true, kind: "pre_revert_hunk" });
    ed.value = updated;
    state.dirty = true;
    $("saveStatus").textContent = "未保存";
    recordEditorHistory({ force: true, kind: "revert_hunk" });
    updateLineNumbers();
    await saveCurrentFile(true);
    showToast(`✅ 已还原变更块 #${hunkIdx + 1}（按 ⌘Z 可撤回）`, 2800);
    await loadSelectedDiff();
  }

  async function generateLatexdiffPdf() {
    const base = parseSelectedBaseline();
    if (!base || !state.currentProject) return showToast("请先选择一个历史基准版本");
    if (state.dirty) await saveCurrentFile(true);

    const btn = $("btnGenerateLatexdiffPdf");
    const origTxt = btn.textContent;
    btn.disabled = true;
    btn.textContent = "正在生成红删蓝增 PDF…";
    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/latexdiff-pdf`, {
        source_kind: base.source_kind,
        ref_id: base.ref_id,
        file: proState.diffTargetFile || state.currentProject.main_file,
      });
      const b = res.build;
      if (!b || !b.has_pdf) {
        showToast(`对比 PDF 编译未成功：${res.error || (b && b.error) || "请查看编译日志"}`, 4500);
        return;
      }
      state.activeDiffBuild = b;
      closeModal("modalHistoryDiff");
      const label = res.diff_engine === "latexdiff" ? "latexdiff CLI" : "内置学术 Diff";
      renderPdfPane(b, { isDiff: true, diffLabel: label, stamp: Date.now(), resetScroll: true });
      showToast(`✅ 已生成红删蓝增审稿对比 PDF（${label}），可直接点击右上角「导出对比 PDF」`, 4200);
    } catch (err) {
      showToast(`生成对比 PDF 失败：${err.message}`, 4200);
    } finally {
      btn.disabled = false;
      btn.textContent = origTxt;
    }
  }

  function bindHistoryDiffModal() {
    if ($("diffBaselineSelect")) $("diffBaselineSelect").addEventListener("change", loadSelectedDiff);
    if ($("diffFileSelect")) $("diffFileSelect").addEventListener("change", loadSelectedDiff);
    if ($("btnGenerateLatexdiffPdf")) $("btnGenerateLatexdiffPdf").addEventListener("click", generateLatexdiffPdf);
    if ($("btnDiffCreateSnap")) {
      $("btnDiffCreateSnap").addEventListener("click", async () => {
        if (!state.currentProject) return;
        await saveCurrentFile(true);
        const msg = window.prompt("快照备注（如：一审提交版）：", "审稿修改前快照");
        if (msg === null) return;
        await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/snapshots`, {
          message: msg.trim() || "手动快照",
        });
        await refreshSnapshots().catch(() => {});
        await openHistoryDiffModal();
        showToast("已保存快照并刷新对比列表");
      });
    }
  }

  /* =========================================================================
   * 7. Visual Academic Templates Gallery (11 Curated Templates)
   * ========================================================================= */
  function renderTemplateWireframeSvg(kind) {
    const stroke = "currentColor";
    if (kind === "two_col") {
      return `<svg viewBox="0 0 180 76" fill="none" stroke="${stroke}" opacity="0.55">
        <rect x="38" y="6" width="104" height="7" rx="2" fill="${stroke}" opacity="0.45" stroke="none"/>
        <rect x="58" y="16" width="64" height="3.5" rx="1.5" fill="${stroke}" opacity="0.25" stroke="none"/>
        <rect x="12" y="26" width="73" height="4" rx="1.5" fill="${stroke}" opacity="0.22" stroke="none"/>
        <rect x="12" y="33" width="73" height="4" rx="1.5" fill="${stroke}" opacity="0.18" stroke="none"/>
        <rect x="12" y="40" width="65" height="4" rx="1.5" fill="${stroke}" opacity="0.18" stroke="none"/>
        <rect x="12" y="50" width="73" height="18" rx="3" stroke-width="1.2" opacity="0.35"/>
        <rect x="95" y="26" width="73" height="4" rx="1.5" fill="${stroke}" opacity="0.22" stroke="none"/>
        <rect x="95" y="33" width="73" height="4" rx="1.5" fill="${stroke}" opacity="0.18" stroke="none"/>
        <rect x="95" y="43" width="73" height="12" rx="2.5" fill="#007aff" opacity="0.16" stroke="none"/>
        <rect x="95" y="59" width="60" height="4" rx="1.5" fill="${stroke}" opacity="0.18" stroke="none"/>
      </svg>`;
    }
    if (kind === "blank") {
      return `<svg viewBox="0 0 180 76" fill="none">
        <rect x="46" y="14" width="88" height="6" rx="2" fill="currentColor" opacity="0.32"/>
        <rect x="68" y="24" width="44" height="3.5" rx="1.5" fill="currentColor" opacity="0.18"/>
        <rect x="24" y="38" width="132" height="3.5" rx="1.5" fill="currentColor" opacity="0.12"/>
        <rect x="24" y="46" width="108" height="3.5" rx="1.5" fill="currentColor" opacity="0.10"/>
        <rect x="24" y="54" width="76" height="3.5" rx="1.5" fill="currentColor" opacity="0.08"/>
      </svg>`;
    }
    if (kind === "slides_modern") {
      return `<svg viewBox="0 0 180 76" fill="none">
        <rect x="10" y="6" width="160" height="14" rx="2.5" fill="#23373b" opacity="0.88"/>
        <rect x="18" y="11" width="68" height="4" rx="1.5" fill="#ffffff" opacity="0.85"/>
        <line x1="10" y1="21" x2="170" y2="21" stroke="#eb811b" stroke-width="2"/>
        <rect x="18" y="29" width="128" height="4" rx="1.5" fill="currentColor" opacity="0.24"/>
        <rect x="18" y="37" width="104" height="4" rx="1.5" fill="currentColor" opacity="0.18"/>
        <rect x="18" y="47" width="144" height="18" rx="3" fill="#eb811b" opacity="0.13"/>
        <rect x="26" y="53" width="96" height="4" rx="1.5" fill="currentColor" opacity="0.26"/>
      </svg>`;
    }
    if (kind === "slides_nav") {
      return `<svg viewBox="0 0 180 76" fill="none">
        <rect x="10" y="5" width="160" height="9" rx="2" fill="#1d3d78" opacity="0.82"/>
        <rect x="16" y="8" width="26" height="3" rx="1" fill="#ffffff" opacity="0.8"/>
        <rect x="48" y="8" width="26" height="3" rx="1" fill="#ffffff" opacity="0.45"/>
        <rect x="80" y="8" width="26" height="3" rx="1" fill="#ffffff" opacity="0.45"/>
        <rect x="10" y="14" width="160" height="10" fill="#2d5da8" opacity="0.24"/>
        <rect x="18" y="17.5" width="76" height="3.5" rx="1" fill="#1d3d78" opacity="0.7"/>
        <rect x="18" y="31" width="144" height="15" rx="3" fill="#007aff" opacity="0.12"/>
        <rect x="24" y="36" width="106" height="4" rx="1.5" fill="currentColor" opacity="0.28"/>
        <rect x="18" y="52" width="120" height="4" rx="1.5" fill="currentColor" opacity="0.18"/>
        <rect x="18" y="60" width="98" height="4" rx="1.5" fill="currentColor" opacity="0.16"/>
      </svg>`;
    }
    if (kind === "slides_crimson") {
      return `<svg viewBox="0 0 180 76" fill="none">
        <rect x="10" y="6" width="160" height="13" rx="2.5" fill="#8b1e24" opacity="0.14"/>
        <rect x="18" y="10.5" width="84" height="4.5" rx="1.5" fill="#8b1e24" opacity="0.78"/>
        <rect x="18" y="26" width="144" height="14" rx="3" fill="#8b1e24" opacity="0.10"/>
        <rect x="24" y="31" width="110" height="4" rx="1.5" fill="currentColor" opacity="0.26"/>
        <rect x="18" y="46" width="118" height="4" rx="1.5" fill="currentColor" opacity="0.18"/>
        <rect x="10" y="64" width="53" height="6" rx="1" fill="#8b1e24" opacity="0.72"/>
        <rect x="63" y="64" width="54" height="6" rx="1" fill="#8b1e24" opacity="0.35"/>
        <rect x="117" y="64" width="53" height="6" rx="1" fill="#8b1e24" opacity="0.18"/>
      </svg>`;
    }
    if (kind === "slides") {
      return `<svg viewBox="0 0 180 76" fill="none">
        <rect x="12" y="6" width="156" height="14" rx="3" fill="#007aff" opacity="0.24"/>
        <rect x="20" y="11" width="74" height="4.5" rx="1.5" fill="#007aff" opacity="0.6"/>
        <circle cx="24" cy="31" r="2.3" fill="currentColor" opacity="0.45"/>
        <rect x="32" y="29" width="110" height="4" rx="1.5" fill="currentColor" opacity="0.22"/>
        <circle cx="24" cy="43" r="2.3" fill="currentColor" opacity="0.45"/>
        <rect x="32" y="41" width="96" height="4" rx="1.5" fill="currentColor" opacity="0.20"/>
        <rect x="20" y="53" width="140" height="14" rx="3" fill="currentColor" opacity="0.09"/>
      </svg>`;
    }
    if (kind === "cv") {
      return `<svg viewBox="0 0 180 76" fill="none">
        <rect x="14" y="7" width="68" height="7" rx="2" fill="currentColor" opacity="0.48"/>
        <rect x="14" y="17" width="120" height="3.5" rx="1.5" fill="currentColor" opacity="0.20"/>
        <line x1="14" y1="26" x2="166" y2="26" stroke="#007aff" stroke-width="1.3" opacity="0.5"/>
        <rect x="14" y="31" width="46" height="4" rx="1.5" fill="#007aff" opacity="0.45"/>
        <rect x="14" y="38" width="146" height="3.5" rx="1.5" fill="currentColor" opacity="0.18"/>
        <rect x="14" y="44" width="130" height="3.5" rx="1.5" fill="currentColor" opacity="0.16"/>
        <rect x="14" y="54" width="52" height="4" rx="1.5" fill="#007aff" opacity="0.45"/>
        <rect x="14" y="61" width="138" height="3.5" rx="1.5" fill="currentColor" opacity="0.18"/>
      </svg>`;
    }
    if (kind === "rebuttal") {
      return `<svg viewBox="0 0 180 76" fill="none">
        <rect x="14" y="7" width="90" height="6" rx="2" fill="currentColor" opacity="0.42"/>
        <rect x="14" y="19" width="152" height="17" rx="4" fill="#ff9500" opacity="0.13"/>
        <rect x="20" y="24" width="110" height="3.5" rx="1.5" fill="currentColor" opacity="0.26"/>
        <rect x="20" y="30" width="88" height="3.5" rx="1.5" fill="currentColor" opacity="0.20"/>
        <rect x="14" y="42" width="152" height="24" rx="4" fill="#007aff" opacity="0.11"/>
        <rect x="20" y="48" width="130" height="3.5" rx="1.5" fill="#007aff" opacity="0.45"/>
        <rect x="20" y="55" width="118" height="3.5" rx="1.5" fill="currentColor" opacity="0.22"/>
      </svg>`;
    }
    if (kind === "zh_thesis") {
      return `<svg viewBox="0 0 180 76" fill="none">
        <rect x="50" y="8" width="80" height="6.5" rx="2" fill="currentColor" opacity="0.45"/>
        <rect x="64" y="18" width="52" height="3.5" rx="1.5" fill="#007aff" opacity="0.38"/>
        <rect x="22" y="29" width="136" height="4" rx="1.5" fill="currentColor" opacity="0.22"/>
        <rect x="22" y="36" width="136" height="4" rx="1.5" fill="currentColor" opacity="0.18"/>
        <rect x="22" y="43" width="110" height="4" rx="1.5" fill="currentColor" opacity="0.18"/>
        <rect x="22" y="53" width="136" height="14" rx="3" fill="currentColor" opacity="0.09"/>
      </svg>`;
    }
    // single_col default
    return `<svg viewBox="0 0 180 76" fill="none">
      <rect x="28" y="7" width="124" height="6.5" rx="2" fill="currentColor" opacity="0.45"/>
      <rect x="52" y="16" width="76" height="3.5" rx="1.5" fill="currentColor" opacity="0.22"/>
      <rect x="18" y="26" width="144" height="4" rx="1.5" fill="currentColor" opacity="0.22"/>
      <rect x="18" y="33" width="144" height="4" rx="1.5" fill="currentColor" opacity="0.18"/>
      <rect x="34" y="42" width="112" height="11" rx="2.5" fill="#007aff" opacity="0.15"/>
      <rect x="18" y="58" width="130" height="4" rx="1.5" fill="currentColor" opacity="0.18"/>
    </svg>`;
  }

  const OTHER_TPL_CATS = new Set(["空白模板", "学术简历", "审稿回复", "演示示例"]);

  function renderTemplatesGalleryGrid() {
    const grid = $("tplGalleryGrid");
    if (!grid) return;
    const all = state.templates || [];
    const cat = proState.tplCategory;
    let list = all;
    if (cat === "其他") {
      list = all.filter((t) => OTHER_TPL_CATS.has(t.category || ""));
    } else if (cat === "我的模板") {
      list = all.filter((t) => Boolean(t.is_custom) || t.category === "我的模板");
    } else if (cat !== "全部") {
      list = all.filter((t) => (t.category || "") === cat);
    }

    if (list.length === 0 && cat === "我的模板") {
      grid.innerHTML = `<div class="tpl-empty-custom">
        <div>还没有添加自定义模板。你可以导入期刊官网下载的 <code>.cls</code> 模板包、学校学位模板或自定义 Beamer 文件夹，以后随时一键复用。</div>
        <button type="button" id="btnEmptyImportCustomTpl" class="btn btn-tinted">+ 导入本地模板文件夹</button>
      </div>`;
      if ($("btnEmptyImportCustomTpl")) {
        $("btnEmptyImportCustomTpl").addEventListener("click", () => importCustomTemplateFromDisk());
      }
      if ($("tplSelectedSummary")) {
        $("tplSelectedSummary").textContent = "点击上方「+ 导入本地模板」可添加你自己的 LaTeX / Beamer 模板。";
      }
      return;
    }

    if (!list.some((t) => t.id === proState.selectedTplId) && list.length > 0) {
      proState.selectedTplId = list[0].id;
    }

    grid.innerHTML = list
      .map((t) => {
        const selected = t.id === proState.selectedTplId;
        const delBtn = t.is_custom
          ? `<button type="button" class="tpl-card-del" data-deltpl="${escapeHtml(t.id)}" title="删除此自定义模板" aria-label="删除模板">×</button>`
          : "";
        return `<div class="tpl-card ${selected ? "selected" : ""}" data-tplid="${escapeHtml(t.id)}">
          ${delBtn}
          <div class="tpl-preview-paper">${renderTemplateWireframeSvg(t.preview_kind || "single_col")}</div>
          <div class="tpl-card-head">
            <span class="tpl-card-title">${escapeHtml(t.name)}</span>
            <span class="badge badge-muted">${escapeHtml(t.badge || t.category || "模板")}</span>
          </div>
          <div class="tpl-card-desc">${escapeHtml(t.description || "")}</div>
        </div>`;
      })
      .join("");

    grid.querySelectorAll(".tpl-card").forEach((card) => {
      card.addEventListener("click", (e) => {
        if (e.target && e.target.closest(".tpl-card-del")) return;
        proState.selectedTplId = card.dataset.tplid;
        renderTemplatesGalleryGrid();
      });
    });

    grid.querySelectorAll(".tpl-card-del").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const tid = btn.dataset.deltpl;
        if (!tid || !window.confirm("确定从「我的模板」中删除此自定义模板吗？（不会影响已创建的论文项目）")) return;
        try {
          const res = await api("POST", `/api/templates/${encodeURIComponent(tid)}/delete`, {});
          state.templates = res.templates || state.templates.filter((x) => x.id !== tid);
          if (typeof App.populateTemplateDropdown === "function") App.populateTemplateDropdown();
          renderTemplatesGalleryGrid();
          showToast("已删除自定义模板");
        } catch (err) {
          showToast(`删除失败：${err.message}`, 3600);
        }
      });
    });

    const cur = all.find((t) => t.id === proState.selectedTplId);
    if ($("tplSelectedSummary") && cur) {
      $("tplSelectedSummary").textContent = `已选中：${cur.name}（${cur.badge || cur.category || "开箱即编译"}）`;
    }
  }

  async function importCustomTemplateFromDisk() {
    try {
      const res = await api("POST", "/api/templates/import-folder", {});
      if (res.cancelled) return;
      state.templates = res.templates || state.templates;
      if (typeof App.populateTemplateDropdown === "function") App.populateTemplateDropdown();
      proState.tplCategory = "我的模板";
      if (res.template && res.template.id) proState.selectedTplId = res.template.id;
      document.querySelectorAll("#tplCategoryTabs .seg-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.tplcat === "我的模板");
      });
      renderTemplatesGalleryGrid();
      showToast(`✅ 已添加自定义模板：${res.template ? res.template.name : ""}`, 3200);
    } catch (err) {
      showToast(`导入模板失败：${err.message}`, 4000);
    }
  }

  async function saveCurrentProjectAsTemplate() {
    if (!state.currentProject) return showToast("当前未打开项目");
    const defaultName = `${state.currentProject.name}（模板）`;
    const name = window.prompt("保存为自定义模板名称：", defaultName);
    if (!name || !name.trim()) return;
    if (state.dirty) await saveCurrentFile(true);
    try {
      const res = await api("POST", "/api/templates/save-project", {
        project_id: state.currentProject.id,
        name: name.trim(),
      });
      state.templates = res.templates || state.templates;
      if (typeof App.populateTemplateDropdown === "function") App.populateTemplateDropdown();
      proState.tplCategory = "我的模板";
      if (res.template && res.template.id) proState.selectedTplId = res.template.id;
      document.querySelectorAll("#tplCategoryTabs .seg-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.tplcat === "我的模板");
      });
      renderTemplatesGalleryGrid();
      showToast(`✅ 已保存到「我的模板」：${name.trim()}`, 3200);
    } catch (err) {
      showToast(`保存模板失败：${err.message}`, 4000);
    }
  }

  function openTemplatesGallery(initialCategory = "全部") {
    proState.tplCategory = initialCategory || "全部";
    document.querySelectorAll("#tplCategoryTabs .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tplcat === proState.tplCategory);
    });
    if ($("tplGalleryProjName")) $("tplGalleryProjName").value = "";
    const loggedIn = Boolean(state.github && state.github.logged_in);
    if ($("tplGallerySyncRow")) $("tplGallerySyncRow").classList.toggle("hidden", !loggedIn);
    if ($("btnSaveCurAsTpl")) $("btnSaveCurAsTpl").classList.toggle("hidden", !state.currentProject);
    renderTemplatesGalleryGrid();
    openModal("modalTemplatesGallery");
    setTimeout(() => {
      if ($("tplGalleryProjName")) $("tplGalleryProjName").focus();
    }, 50);
  }

  function bindTemplatesGalleryModal() {
    document.querySelectorAll("#tplCategoryTabs .seg-btn").forEach((b) => {
      b.addEventListener("click", () => {
        proState.tplCategory = b.dataset.tplcat;
        document.querySelectorAll("#tplCategoryTabs .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
        renderTemplatesGalleryGrid();
      });
    });

    if ($("btnImportCustomTpl")) {
      $("btnImportCustomTpl").addEventListener("click", () => importCustomTemplateFromDisk());
    }
    if ($("btnSaveCurAsTpl")) {
      $("btnSaveCurAsTpl").addEventListener("click", () => saveCurrentProjectAsTemplate());
    }

    if ($("btnConfirmTplGallery")) {
      $("btnConfirmTplGallery").addEventListener("click", async () => {
        const btn = $("btnConfirmTplGallery");
        const cur = (state.templates || []).find((t) => t.id === proState.selectedTplId);
        const name = ($("tplGalleryProjName").value || "").trim() || (cur ? cur.name : "新建论文项目");
        const loggedIn = Boolean(state.github && state.github.logged_in);
        const syncWs = loggedIn && $("chkTplGallerySyncWs") && $("chkTplGallerySyncWs").checked;

        btn.disabled = true;
        btn.textContent = syncWs ? "创建并同步中…" : "创建中…";
        try {
          const res = await api("POST", "/api/projects/create", {
            name,
            template_id: proState.selectedTplId,
            sync_to_workspace: syncWs,
          });
          closeModal("modalTemplatesGallery");
          await refreshProjects();
          if (loggedIn) await refreshGitHubRepos({ silent: true });
          await selectProject(res.project.id);
          showToast(res.workspace_note ? `✅ ${res.workspace_note}` : `已从模板创建：${res.project.name}`, 3600);
          await runCompile();
        } catch (err) {
          showToast(`创建失败：${err.message}`, 4000);
        } finally {
          btn.disabled = false;
          btn.textContent = "使用此模板创建项目";
        }
      });
    }
  }

  /* =========================================================================
   * 8. Pre-Submission Paper Health Check
   * ========================================================================= */
  async function openHealthCheckModal() {
    if (!state.currentProject) return showToast("请先打开一个项目");
    if (state.dirty) await saveCurrentFile(true);
    openModal("modalHealthCheck");
    $("hcSummaryCard").innerHTML = `<div class="muted-hint">正在全面扫描全项目引用、图表、残留标注、超宽排版与图片清晰度…</div>`;
    $("hcIssuesList").innerHTML = "";

    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/health-check`, {
        compile_log: state.lastCompileLog || "",
      });
      const score = Number(res.score ?? 100);
      const ringCls = score >= 85 ? "" : score >= 60 ? "warn" : "err";
      const s = res.counts || {};
      const catNames = {
        broken_ref: "断链引用",
        broken_cite: "缺失文献",
        unused_label: "未引图表",
        unused_bib: "未引文献",
        unused_figure: "冗余图片",
        draft: "草稿残留",
        low_res_image: "低清图片",
        overfull: "排版超宽",
      };
      const verdict =
        score >= 92
          ? "论文规范度极佳，已具备投稿条件！"
          : score >= 75
            ? "整体良好，建议修复下方提醒项后再打包投稿。"
            : "发现多项需重点处理的断链或残留问题，请逐项修复！";

      $("hcSummaryCard").innerHTML = `
        <div class="hc-score-box">
          <div class="hc-score-ring ${ringCls}">${score}</div>
          <div>
            <div style="font-weight:600;font-size:14px;">投稿健康评分：${score} / 100</div>
            <div class="muted-hint" style="padding:3px 0 0;">${escapeHtml(verdict)}</div>
          </div>
        </div>
        <div class="hc-stat-pills">
          <span class="badge badge-err">严重 ${s.errors || 0}</span>
          <span class="badge badge-warn">警告 ${s.warnings || 0}</span>
          <span class="badge badge-muted">建议 ${s.info || 0}</span>
        </div>
      `;

      const issues = res.issues || [];
      if (issues.length === 0) {
        $("hcIssuesList").innerHTML = `<div class="info-box" style="margin:0;">🎉 恭喜！未发现断掉的 \\ref / \\cite、未引用图表、残留 TODO、严重超宽或低分辨率图片，可以直接导出干净投稿包！</div>`;
        return;
      }

      $("hcIssuesList").innerHTML = issues
        .map(
          (it, idx) => `
          <div class="hc-issue-row ${escapeHtml(it.severity)}" data-idx="${idx}">
            <div style="flex:1;min-width:0;">
              <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                <span class="badge ${it.severity === "error" ? "badge-err" : it.severity === "warning" ? "badge-warn" : "badge-muted"}">${escapeHtml(catNames[it.category] || it.category || "提示")}</span>
                <strong style="font-size:12.5px;">${escapeHtml(it.title)}</strong>
                <span class="diag-meta">${escapeHtml(it.file)}${it.line ? ` : L${it.line}` : ""}</span>
              </div>
              <div class="diag-sug" style="margin-top:4px;">${escapeHtml(it.detail)}</div>
            </div>
            <span class="btn btn-xs btn-subtle">定位 →</span>
          </div>`
        )
        .join("");

      $("hcIssuesList").querySelectorAll(".hc-issue-row").forEach((row) => {
        row.addEventListener("click", async () => {
          const it = issues[Number(row.dataset.idx)];
          if (!it) return;
          closeModal("modalHealthCheck");
          const fileObj = (state.files || []).find((f) => f.path === it.file);
          if (fileObj && !fileObj.editable && IMAGE_EXTS.has((fileObj.ext || "").toLowerCase())) {
            openImagePreview(it.file);
            return;
          }
          if (it.file && it.file !== state.currentFile && fileObj && fileObj.editable) {
            if (state.dirty) await saveCurrentFile(true);
            await loadFile(it.file);
          }
          jumpToLine(it.line || 1, { flash: true });
        });
      });
    } catch (err) {
      $("hcSummaryCard").innerHTML = `<div class="muted-hint">体检失败：${escapeHtml(err.message)}</div>`;
    }
  }

  function bindHealthCheckModal() {
    if ($("btnRerunHealthCheck")) $("btnRerunHealthCheck").addEventListener("click", openHealthCheckModal);
    if ($("btnHealthToExportZip")) {
      $("btnHealthToExportZip").addEventListener("click", () => {
        closeModal("modalHealthCheck");
        if ($("btnExportZip")) $("btnExportZip").click();
      });
    }
  }

  /* =========================================================================
   * 9. Non-Intrusive Comments & Inline TODOs (#tab-comments)
   * ========================================================================= */
  async function refreshComments() {
    if (!state.currentProject) return;
    try {
      const data = await api("GET", `/api/projects/${encodeURIComponent(state.currentProject.id)}/comments`);
      proState.commentsData = data;
      renderCommentsPanel();
    } catch {}
  }

  function renderCommentsPanel() {
    const panel = $("tab-comments");
    const badge = $("cmtCountBadge");
    if (!panel) return;

    const comments = proState.commentsData.comments || [];
    const todos = proState.commentsData.inline_todos || [];
    const openCount = comments.filter((c) => !c.resolved).length + todos.length;
    if (badge) {
      badge.textContent = String(openCount);
      badge.className = `pill-count ${openCount > 0 ? "warn" : ""}`;
    }

    const { line } = getCursorLineCol();
    const quoteNote = proState.pendingCommentQuote
      ? `<div class="cmt-quote" style="margin-bottom:6px;">将附着在 ${escapeHtml(state.currentFile)} L${line}：“${escapeHtml(proState.pendingCommentQuote)}”</div>`
      : "";

    let html = `
      <div class="cmt-toolbar">
        <input id="cmtNewInput" type="text" placeholder="在当前行 (${escapeHtml(state.currentFile)} L${line}) 添加写作批注（如：这里补消融实验；绝不污染源码）…" />
        <button id="btnAddCommentNow" type="button" class="btn btn-xs btn-primary">添加批注</button>
      </div>
      ${quoteNote}
      <div class="cmt-list">
    `;

    if (comments.length === 0 && todos.length === 0) {
      html += `<div class="muted-hint">暂无批注或代码 TODO。选中段落点上方「批注」图标可记一条修改待办，导出投稿 .zip 时绝不会泄露。</div>`;
    } else {
      for (const c of comments) {
        const authorTag = c.author ? `@${c.author} · ` : "";
        html += `<div class="cmt-item ${c.resolved ? "resolved" : ""}">
          <input type="checkbox" class="cmt-chk" data-cid="${escapeHtml(c.id)}" ${c.resolved ? "checked" : ""} title="标记为已解决" />
          <div class="cmt-body cmt-jump" data-file="${escapeHtml(c.file_path)}" data-line="${c.line || 1}">
            <div>${escapeHtml(c.note || "")}</div>
            ${c.quote ? `<div class="cmt-quote">${escapeHtml(c.quote)}</div>` : ""}
            <div class="cmt-meta">${escapeHtml(authorTag)}批注 · ${escapeHtml(c.file_path)} L${c.line || 1}</div>
          </div>
          <button type="button" class="icon-btn icon-btn-xs cmt-del" data-cid="${escapeHtml(c.id)}" title="删除批注">
            <svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="m3 3 6 6M9 3 3 9"/></svg>
          </button>
        </div>`;
      }
      for (const td of todos) {
        html += `<div class="cmt-item">
          <span class="badge badge-warn">TODO</span>
          <div class="cmt-body cmt-jump" data-file="${escapeHtml(td.file_path)}" data-line="${td.line || 1}">
            <div>${escapeHtml(td.text || "")}</div>
            <div class="cmt-meta">行内标记 · ${escapeHtml(td.file_path)} L${td.line || 1}</div>
          </div>
        </div>`;
      }
    }
    html += `</div>`;
    panel.innerHTML = html;

    const submitComment = async () => {
      const inp = $("cmtNewInput");
      const content = (inp && inp.value || "").trim();
      if (!content || !state.currentProject) return;
      const pos = getCursorLineCol();
      await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/comments`, {
        file_path: state.currentFile,
        line: pos.line,
        quote: proState.pendingCommentQuote || "",
        note: content,
      });
      proState.pendingCommentQuote = "";
      await refreshComments();
      const isCollabRepo = Boolean(state.currentGitStatus && state.currentGitStatus.is_repo);
      showToast(
        isCollabRepo
          ? "已记录批注（存入 .hachimitex/comments.json 随协作同步，不写入 .tex）"
          : "已记录批注（独立保存在本机数据库，不会写入 .tex）"
      );
    };

    if ($("btnAddCommentNow")) $("btnAddCommentNow").addEventListener("click", submitComment);
    if ($("cmtNewInput")) {
      $("cmtNewInput").addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          submitComment();
        }
      });
    }

    panel.querySelectorAll(".cmt-chk").forEach((chk) => {
      chk.addEventListener("change", async () => {
        await api(
          "POST",
          `/api/projects/${encodeURIComponent(state.currentProject.id)}/comments/${encodeURIComponent(chk.dataset.cid)}/toggle`,
          { resolved: chk.checked }
        );
        await refreshComments();
      });
    });

    panel.querySelectorAll(".cmt-del").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(
          "POST",
          `/api/projects/${encodeURIComponent(state.currentProject.id)}/comments/${encodeURIComponent(btn.dataset.cid)}/delete`,
          {}
        );
        await refreshComments();
      });
    });

    panel.querySelectorAll(".cmt-jump").forEach((el) => {
      el.addEventListener("click", async () => {
        const f = el.dataset.file;
        const ln = Number(el.dataset.line || 1);
        if (f && f !== state.currentFile) {
          if (state.dirty) await saveCurrentFile(true);
          await loadFile(f);
        }
        jumpToLine(ln, { flash: true });
      });
    });
  }

  function openQuickAddComment() {
    const ed = $("codeEditor");
    if (ed && ed.selectionStart !== ed.selectionEnd) {
      proState.pendingCommentQuote = ed.value.slice(ed.selectionStart, ed.selectionEnd).replace(/\s+/g, " ").trim().slice(0, 120);
    } else {
      proState.pendingCommentQuote = "";
    }
    switchDrawerTab("comments");
    renderCommentsPanel();
    setTimeout(() => {
      if ($("cmtNewInput")) $("cmtNewInput").focus();
    }, 50);
  }

  /* =========================================================================
   * 10. Local Zotero 1-Click Sync (#bibTab-zotero)
   * ========================================================================= */
  async function detectAndLoadZotero(customPath = "", collectionId = null) {
    const statusEl = $("zoteroStatusBar");
    const sel = $("zoteroSourceSelect");
    const listEl = $("zoteroItemsList");
    if (!statusEl || !sel || !listEl) return;

    statusEl.textContent = "⏳ 正在检测本机 Zotero 数据库与 Better BibTeX 文件…";
    try {
      if (!customPath) {
        const det = await api("GET", "/api/zotero/detect");
        const sources = [];
        if (det.sqlite_path) {
          sources.push({ kind: "sqlite", label: "本机 Zotero 主库 (zotero.sqlite)", path: det.sqlite_path });
        }
        for (const bf of det.bib_files || []) {
          sources.push({ kind: "bib", label: `BibTeX 文件 · ${bf.name}`, path: bf.path });
        }
        proState.zoteroSources = sources;
        if (sources.length === 0) {
          sel.innerHTML = `<option value="">未自动检测到 Zotero，请在下方输入 .bib 或 zotero.sqlite 路径</option>`;
          statusEl.textContent = "未在默认路径（~/Zotero/zotero.sqlite）发现 Zotero 数据库。你可在上方输入 Better BibTeX 导出的 .bib 路径后点「读取」。";
          listEl.innerHTML = `<div class="muted-hint">提示：Zotero 中安装 Better BibTeX 后可开启自动导出 .bib，或直接定位你的 zotero.sqlite。</div>`;
          return;
        }
        sel.innerHTML = sources
          .map((s) => `<option value="${escapeHtml(s.path)}" data-kind="${escapeHtml(s.kind)}">${escapeHtml(s.label)}</option>`)
          .join("");
      }

      const targetPath = customPath || sel.value;
      const res = await api("POST", "/api/zotero/items", {
        path: targetPath,
        collection_id: collectionId,
      });
      proState.zoteroItems = res.entries || [];
      proState.zoteroCollections = res.collections || [];
      proState.zoteroLoaded = true;

      const colSel = $("zoteroCollectionSelect");
      if (colSel && collectionId === null) {
        colSel.innerHTML =
          `<option value="">全部分类 (${proState.zoteroItems.length})</option>` +
          proState.zoteroCollections
            .map((c) => `<option value="${escapeHtml(String(c.id))}">${escapeHtml(c.name)}</option>`)
            .join("");
      }
      statusEl.textContent = `✅ 已安全读取 ${proState.zoteroItems.length} 条 Zotero 文献（${res.source === "zotero_sqlite" ? "只读临时副本模式，不锁 Zotero" : "外部 BibTeX 文件"}）`;
      renderZoteroItemsList();
    } catch (err) {
      statusEl.textContent = `⚠️ 读取 Zotero 失败：${err.message}`;
      listEl.innerHTML = `<div class="muted-hint">请确认路径存在，或输入 Better BibTeX 导出的 .bib 路径。</div>`;
    }
  }

  function getFilteredZoteroItems() {
    const q = ($("zoteroFilterInput") ? $("zoteroFilterInput").value : "").trim().toLowerCase();
    return (proState.zoteroItems || []).filter((it) => {
      if (!q) return true;
      return `${it.key} ${it.title} ${it.authors} ${it.year} ${it.venue}`.toLowerCase().includes(q);
    });
  }

  function renderZoteroItemsList() {
    const listEl = $("zoteroItemsList");
    if (!listEl) return;
    const filtered = getFilteredZoteroItems();
    const existingKeys = new Set(((state.bibInfo && state.bibInfo.entries) || []).map((e) => e.key));

    if (filtered.length === 0) {
      listEl.innerHTML = `<div class="muted-hint">没有匹配的 Zotero 文献条目。</div>`;
      return;
    }

    listEl.innerHTML = filtered
      .slice(0, 150)
      .map((it, idx) => {
        const exists = existingKeys.has(it.key);
        return `<div class="bib-card">
          <div class="bib-card-head">
            <div class="bib-title">${escapeHtml(it.title || it.key)}</div>
            <span class="bib-key-tag">@${escapeHtml(it.key)}</span>
          </div>
          <div class="bib-authors">${escapeHtml(it.authors || "—")}</div>
          <div class="bib-actions">
            <div class="bib-meta-row">
              ${it.year ? `<span class="bib-pill">${escapeHtml(it.year)}</span>` : ""}
              ${it.venue ? `<span class="bib-pill venue">${escapeHtml(it.venue)}</span>` : ""}
              ${exists ? `<span class="bib-pill exists">✓ 已在项目 .bib</span>` : ""}
            </div>
            <button type="button" class="btn btn-xs btn-primary btn-zot-sync-one" data-idx="${idx}">同步并引用</button>
          </div>
        </div>`;
      })
      .join("");

    listEl.querySelectorAll(".btn-zot-sync-one").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const item = filtered[Number(btn.dataset.idx)];
        if (!item || !state.currentProject) return;
        await syncZoteroItems([item], { insertKey: item.key });
      });
    });
  }

  async function syncZoteroItems(entries, { insertKey = "" } = {}) {
    if (!state.currentProject || !entries || !entries.length) return;
    const bibFile = ($("bibTargetFile") && $("bibTargetFile").value) || "refs.bib";
    try {
      const res = await api("POST", `/api/projects/${encodeURIComponent(state.currentProject.id)}/zotero/sync`, {
        bib_file: bibFile,
        entries,
      });
      await refreshProjectBibInfo();
      if (state.currentFile === res.bib_file) {
        await loadFile(res.bib_file);
      }
      if (insertKey) {
        insertCiteAtCursor(insertKey);
        closeModal("modalBibSearch");
      } else {
        renderZoteroItemsList();
      }
      if (state.currentFile.endsWith(".tex")) await runAnalyze();
      showToast(`✅ ${res.message || `已同步 ${res.added} 篇文献至 ${res.bib_file}`}`, 3600);
    } catch (err) {
      showToast(`Zotero 同步失败：${err.message}`, 4000);
    }
  }

  function bindZoteroTab() {
    if ($("btnZoteroRefresh")) $("btnZoteroRefresh").addEventListener("click", () => detectAndLoadZotero());
    if ($("zoteroSourceSelect")) $("zoteroSourceSelect").addEventListener("change", () => detectAndLoadZotero($("zoteroSourceSelect").value));
    if ($("btnZoteroLoadCustom")) {
      $("btnZoteroLoadCustom").addEventListener("click", () => {
        const p = ($("zoteroCustomPath").value || "").trim();
        if (!p) return showToast("请先输入 .bib 或 zotero.sqlite 的完整路径");
        detectAndLoadZotero(p);
      });
    }
    if ($("zoteroFilterInput")) $("zoteroFilterInput").addEventListener("input", renderZoteroItemsList);
    if ($("zoteroCollectionSelect")) {
      $("zoteroCollectionSelect").addEventListener("change", () => {
        const cid = $("zoteroCollectionSelect").value;
        const curPath = ($("zoteroCustomPath") && $("zoteroCustomPath").value.trim()) || ($("zoteroSourceSelect") && $("zoteroSourceSelect").value) || "";
        if (curPath) detectAndLoadZotero(curPath, cid ? Number(cid) : null);
      });
    }
    if ($("btnZoteroSyncAll")) {
      $("btnZoteroSyncAll").addEventListener("click", async () => {
        const entries = getFilteredZoteroItems();
        if (!entries.length) return showToast("当前筛选列表没有可同步的 Zotero 文献");
        await syncZoteroItems(entries);
      });
    }
  }

  function onOpenZoteroTab() {
    if (!proState.zoteroLoaded) {
      detectAndLoadZotero();
    } else {
      renderZoteroItemsList();
    }
  }

  /* =========================================================================
   * Bootstrap & Public Hook Registration
   * ========================================================================= */
  bindFormatToolbar();
  bindVisionOcrModal();
  bindGlobalSearchModal();
  bindFileTreePro();
  bindHistoryDiffModal();
  bindTemplatesGalleryModal();
  bindHealthCheckModal();
  bindZoteroTab();

  // Hide math hover or paste choice on Escape
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closePasteChoicePopover();
      closeFileContextMenu();
      hideMathHoverPopover();
    }
  });

  window.HachimitexPro = {
    onCursorMoved,
    handleEditorPaste,
    openVisionOcrModal,
    openGlobalSearch,
    openFileContextMenu,
    openImagePreview,
    openHistoryDiffModal,
    openTemplatesGallery,
    openHealthCheckModal,
    refreshComments,
    onOpenZoteroTab,
    onProjectChanged: () => {
      hideMathHoverPopover();
      closePasteChoicePopover();
      refreshComments();
    },
  };
})();
