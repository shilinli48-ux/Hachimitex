/* Hachimitex v0.7.0 Academic Workbench Extensions:
 * 1. Cross-File Theorem Dependency Graph (Interactive Layered SVG DAG)
 * 2. Commutative Diagram (tikz-cd) Visual Grid Builder
 * 3. Math-Mode Fast Snippets Engine (Tab Expansion + Multi-Tabstop Jump)
 * 4. Beamer Single-Frame Fast Preview
 * 5. Lossless Academic Journal Template Re-Formatter (Diff Preview + Snapshot)
 * 6. Cross-Project & Cloud Workspace File Import (.bib Smart Merge / .sty / .tex / Figures)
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
    runCompile,
    jumpToLine,
    recordEditorHistory,
    updateLineNumbers,
    updateCursorPos,
    runAnalyze,
    scheduleAnalyze,
    expandFoldsInText,
    insertSnippetAtCursor,
    injectPackageIntoPreamble,
    saveAndApplyEditorPrefs,
    renderFileList,
    renderPdfPane,
    refreshProjectBibInfo,
    getCursorLineCol,
  } = App;

  /* =========================================================================
   * 1. Cross-File Theorem Dependency Graph (Layered SVG DAG)
   * ========================================================================= */
  const tgState = {
    data: null,
    filter: "all", // "all" | "orphan" | "cycle"
    selectedId: null,
  };

  async function loadTheoremGraph() {
    if (!state.currentProject) return;
    const wrap = $("thmGraphSvgWrap");
    if (wrap) wrap.innerHTML = `<div class="muted-hint" style="padding:18px;">正在扫描全项目定理、引理与证明引用关系…</div>`;
    if ($("thmGraphInspector")) $("thmGraphInspector").classList.add("hidden");
    try {
      const activeSrc =
        state.currentFile && state.currentFile.endsWith(".tex") && $("codeEditor")
          ? expandFoldsInText($("codeEditor").value)
          : null;
      const res = await api(
        "POST",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/theorem-graph`,
        { active_file: state.currentFile || "", active_source: activeSrc }
      );
      tgState.data = res;
      tgState.selectedId = null;
      renderTheoremGraph();
    } catch (err) {
      if (wrap) wrap.innerHTML = `<div class="muted-hint" style="padding:18px;">❌ 分析失败：${escapeHtml(err.message)}</div>`;
    }
  }

  function renderTheoremGraph() {
    const data = tgState.data;
    const wrap = $("thmGraphSvgWrap");
    const sumEl = $("thmGraphSummary");
    if (!wrap || !data) return;

    const c = data.counts || {};
    if (sumEl) {
      const cycTxt = c.cycles ? ` · ⚠️ ${c.cycles} 处循环依赖` : "";
      const orpTxt = c.orphans ? ` · 🟡 ${c.orphans} 个孤立引理` : "";
      sumEl.textContent = `共 ${c.nodes || 0} 个命题节点 · ${c.edges || 0} 条引用依赖${orpTxt}${cycTxt}`;
    }

    const allNodes = data.nodes || [];
    const allEdges = data.edges || [];
    if (allNodes.length === 0) {
      wrap.innerHTML = `<div class="muted-hint" style="padding:22px;">暂未在项目 <code>.tex</code> 文件中检测到 <code>theorem / lemma / proposition / definition</code> 环境。</div>`;
      return;
    }

    let nodes = allNodes;
    if (tgState.filter === "orphan") {
      nodes = allNodes.filter((n) => n.is_orphan);
    } else if (tgState.filter === "cycle") {
      nodes = allNodes.filter((n) => n.in_cycle);
    }
    if (nodes.length === 0) {
      const msg = tgState.filter === "orphan" ? "太棒了！全论文未发现未被引用的孤立引理。" : "未检测到循环依赖，证明逻辑为严格无环图（DAG）。";
      wrap.innerHTML = `<div class="info-box" style="margin:14px;">✅ ${msg}</div>`;
      if ($("thmGraphInspector")) $("thmGraphInspector").classList.add("hidden");
      return;
    }

    const nodeSet = new Set(nodes.map((n) => n.id));
    const edges = allEdges.filter((e) => nodeSet.has(e.from_id) && nodeSet.has(e.to_id));

    // Group by topological layer (left = foundational layer 0, right = derived theorems)
    const layersMap = new Map();
    for (const n of nodes) {
      const lv = Number(n.layer || 0);
      if (!layersMap.has(lv)) layersMap.set(lv, []);
      layersMap.get(lv).push(n);
    }
    const sortedLayers = Array.from(layersMap.keys()).sort((a, b) => a - b);

    const nodeW = 168;
    const nodeH = 54;
    const colGap = 68;
    const rowGap = 24;
    const padX = 28;
    const padY = 26;

    const maxRows = Math.max(1, ...sortedLayers.map((lv) => layersMap.get(lv).length));
    const svgW = Math.max(660, padX * 2 + sortedLayers.length * nodeW + Math.max(0, sortedLayers.length - 1) * colGap);
    const svgH = Math.max(300, padY * 2 + maxRows * nodeH + Math.max(0, maxRows - 1) * rowGap);

    const posById = new Map();
    sortedLayers.forEach((lv, colIdx) => {
      const colNodes = layersMap.get(lv);
      const colTotalH = colNodes.length * nodeH + Math.max(0, colNodes.length - 1) * rowGap;
      const startY = Math.max(padY, Math.round((svgH - colTotalH) / 2));
      const x = padX + colIdx * (nodeW + colGap);
      colNodes.forEach((n, rowIdx) => {
        posById.set(n.id, { x, y: startY + rowIdx * (nodeH + rowGap), node: n });
      });
    });

    // Build upstream/downstream closure for highlighting when a node is selected
    const relatedIds = new Set();
    const relatedEdges = new Set();
    if (tgState.selectedId && nodeSet.has(tgState.selectedId)) {
      relatedIds.add(tgState.selectedId);
      // Upstream prerequisites: follow from_id -> to_id
      const qUp = [tgState.selectedId];
      while (qUp.length) {
        const u = qUp.shift();
        for (const e of edges) {
          if (e.from_id === u) {
            relatedEdges.add(`${e.from_id}->${e.to_id}`);
            if (!relatedIds.has(e.to_id)) {
              relatedIds.add(e.to_id);
              qUp.push(e.to_id);
            }
          }
        }
      }
      // Downstream results using this node: follow to_id -> from_id
      const qDown = [tgState.selectedId];
      while (qDown.length) {
        const u = qDown.shift();
        for (const e of edges) {
          if (e.to_id === u) {
            relatedEdges.add(`${e.from_id}->${e.to_id}`);
            if (!relatedIds.has(e.from_id)) {
              relatedIds.add(e.from_id);
              qDown.push(e.from_id);
            }
          }
        }
      }
    }

    const colorForNode = (n) => {
      if (n.in_cycle) return { stroke: "#ef4444", badgeBg: "rgba(239,68,68,0.14)", badgeFg: "#dc2626", dash: "" };
      if (n.is_orphan) return { stroke: "#d97706", badgeBg: "rgba(217,119,6,0.14)", badgeFg: "#b45309", dash: "5 3" };
      if (n.is_main) return { stroke: "var(--primary)", badgeBg: "var(--accent-soft)", badgeFg: "var(--primary)", dash: "" };
      if (["lemma", "lem", "proposition", "prop", "claim"].includes(n.kind)) {
        return { stroke: "#0d9488", badgeBg: "rgba(13,148,136,0.14)", badgeFg: "#0f766e", dash: "" };
      }
      return { stroke: "#64748b", badgeBg: "rgba(100,116,139,0.14)", badgeFg: "#475569", dash: "" };
    };

    // Draw logical flow edges: prerequisite (to_id, left) -> dependent result (from_id, right)
    const edgesSvg = edges
      .map((e) => {
        const srcPos = posById.get(e.to_id);
        const dstPos = posById.get(e.from_id);
        if (!srcPos || !dstPos) return "";
        const isCyc = srcPos.node.in_cycle && dstPos.node.in_cycle;
        const edgeKey = `${e.from_id}->${e.to_id}`;
        const dimmed = relatedIds.size > 0 && !relatedEdges.has(edgeKey);

        let dPath = "";
        if (srcPos.x < dstPos.x) {
          const x1 = srcPos.x + nodeW;
          const y1 = srcPos.y + nodeH / 2;
          const x2 = dstPos.x;
          const y2 = dstPos.y + nodeH / 2;
          const cx = (x1 + x2) / 2;
          dPath = `M ${x1} ${y1} C ${cx} ${y1}, ${cx} ${y2}, ${x2} ${y2}`;
        } else if (srcPos.x === dstPos.x) {
          const x1 = srcPos.x + nodeW;
          const y1 = srcPos.y + nodeH / 2;
          const x2 = dstPos.x + nodeW;
          const y2 = dstPos.y + nodeH / 2;
          const bend = x1 + 36;
          dPath = `M ${x1} ${y1} C ${bend} ${y1}, ${bend} ${y2}, ${x2} ${y2}`;
        } else {
          // Back-edge (cycle)
          const x1 = srcPos.x + nodeW / 2;
          const y1 = srcPos.y;
          const x2 = dstPos.x + nodeW / 2;
          const y2 = dstPos.y;
          const topArc = Math.min(y1, y2) - 34;
          dPath = `M ${x1} ${y1} C ${x1} ${topArc}, ${x2} ${topArc}, ${x2} ${y2}`;
        }
        const stroke = isCyc ? "#ef4444" : e.via === "proof" ? "var(--primary)" : "#64748b";
        const marker = isCyc ? "url(#tgArrowRed)" : "url(#tgArrowBlue)";
        const sw = relatedEdges.has(edgeKey) ? 2.2 : 1.5;
        return `<path class="tg-edge${dimmed ? " dimmed" : ""}" d="${dPath}" fill="none" stroke="${stroke}" stroke-width="${sw}" stroke-dasharray="${e.via === "statement" ? "4 3" : ""}" marker-end="${marker}"></path>`;
      })
      .join("");

    const nodesSvg = nodes
      .map((n) => {
        const p = posById.get(n.id);
        if (!p) return "";
        const sty = colorForNode(n);
        const isSel = n.id === tgState.selectedId;
        const dimmed = relatedIds.size > 0 && !relatedIds.has(n.id);
        const titleTrim = (n.title || n.short_label || "").slice(0, 22);
        const subText = `${n.file}:L${n.line}${n.has_proof ? " · 有证" : ""}`;
        return `
        <g class="tg-node${dimmed ? " dimmed" : ""}" data-nid="${escapeHtml(n.id)}" transform="translate(${p.x},${p.y})">
          <rect x="0" y="0" width="${nodeW}" height="${nodeH}" rx="9" fill="var(--bg)" stroke="${sty.stroke}" stroke-width="${isSel ? 2.4 : 1.4}" stroke-dasharray="${sty.dash}"></rect>
          <rect x="8" y="8" width="40" height="16" rx="4" fill="${sty.badgeBg}"></rect>
          <text x="28" y="19.5" text-anchor="middle" font-size="10" font-weight="600" fill="${sty.badgeFg}">${escapeHtml((n.kind_zh || n.kind).slice(0, 4))}</text>
          ${n.is_orphan ? `<text x="${nodeW - 8}" y="19" text-anchor="end" font-size="9.5" font-weight="600" fill="#d97706">孤立</text>` : ""}
          ${n.in_cycle ? `<text x="${nodeW - 8}" y="19" text-anchor="end" font-size="9.5" font-weight="600" fill="#ef4444">环路</text>` : ""}
          <text x="8" y="36" font-size="11.5" font-weight="600" fill="var(--text)">${escapeHtml(titleTrim)}</text>
          <text x="8" y="48" font-size="10" fill="var(--text-muted)">${escapeHtml(subText.slice(0, 26))}</text>
        </g>`;
      })
      .join("");

    wrap.innerHTML = `
      <svg width="${svgW}" height="${svgH}" viewBox="0 0 ${svgW} ${svgH}" xmlns="http://www.w3.org/2000/svg">
        <defs>
          <marker id="tgArrowBlue" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="var(--primary)"></path>
          </marker>
          <marker id="tgArrowRed" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#ef4444"></path>
          </marker>
        </defs>
        ${edgesSvg}
        ${nodesSvg}
      </svg>`;

    const nodeById = new Map(allNodes.map((n) => [n.id, n]));
    wrap.querySelectorAll(".tg-node").forEach((el) => {
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const nid = el.dataset.nid;
        tgState.selectedId = tgState.selectedId === nid ? null : nid;
        renderTheoremGraph();
        renderTheoremInspector(tgState.selectedId ? nodeById.get(tgState.selectedId) : null);
      });
      el.addEventListener("dblclick", async (ev) => {
        ev.stopPropagation();
        const node = nodeById.get(el.dataset.nid);
        if (node) await jumpToTheoremNode(node);
      });
    });

    renderTheoremInspector(tgState.selectedId ? nodeById.get(tgState.selectedId) : null);
  }

  async function jumpToTheoremNode(node) {
    closeModal("modalMathTools");
    if (node.file && node.file !== state.currentFile) {
      if (state.dirty) await saveCurrentFile(true);
      await loadFile(node.file);
    }
    jumpToLine(node.line || 1, { flash: true });
  }

  function renderTheoremInspector(node) {
    const box = $("thmGraphInspector");
    if (!box) return;
    if (!node) {
      box.classList.add("hidden");
      return;
    }
    const tags = [];
    if (node.label) tags.push(`\\label{${node.label}}`);
    tags.push(`依赖 ${node.out_degree || 0} 项`);
    tags.push(`被引用 ${node.in_degree || 0} 次（全文 ${node.total_ref_count || 0} 次）`);
    if (node.is_orphan) tags.push("未引用孤立引理");
    if (node.in_cycle) tags.push("存在循环依赖");
    box.innerHTML = `
      <div style="flex:1;min-width:0;">
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <strong>${escapeHtml(node.title)}</strong>
          <span class="badge badge-muted">${escapeHtml(node.file)}:L${node.line}</span>
        </div>
        <div class="tg-inspector-meta">${escapeHtml(tags.join(" · "))}</div>
        ${node.preview ? `<div class="tg-inspector-preview">${escapeHtml(node.preview)}</div>` : ""}
      </div>
      <button type="button" id="btnThmInspectorJump" class="btn btn-xs btn-primary">跳转源码 →</button>`;
    box.classList.remove("hidden");
    if ($("btnThmInspectorJump")) {
      $("btnThmInspectorJump").addEventListener("click", () => jumpToTheoremNode(node));
    }
  }

  function bindTheoremGraphUI() {
    document.querySelectorAll("#thmGraphFilterGroup .seg-btn").forEach((b) => {
      b.addEventListener("click", () => {
        tgState.filter = b.dataset.tgfilter || "all";
        document.querySelectorAll("#thmGraphFilterGroup .seg-btn").forEach((x) => {
          x.classList.toggle("active", x.dataset.tgfilter === tgState.filter);
        });
        renderTheoremGraph();
      });
    });
    if ($("btnRefreshThmGraph")) $("btnRefreshThmGraph").addEventListener("click", loadTheoremGraph);
  }

  /* =========================================================================
   * 2. Commutative Diagram (tikz-cd) Visual Grid Builder
   * ========================================================================= */
  const cdState = {
    rows: 2,
    cols: 2,
    cells: [
      ["A", "B"],
      ["C", "D"],
    ],
    arrows: [
      { fromR: 0, fromC: 0, toR: 0, toC: 1, label: "f", style: "", swap: false },
      { fromR: 0, fromC: 0, toR: 1, toC: 0, label: "g", style: "", swap: true },
      { fromR: 0, fromC: 1, toR: 1, toC: 1, label: "h", style: "", swap: false },
      { fromR: 1, fromC: 0, toR: 1, toC: 1, label: "k", style: "dashed", swap: true },
    ],
    connectMode: false,
    connectSrc: null, // {r, c}
  };

  function resizeCdGrid(newR, newC) {
    const rN = Math.max(1, Math.min(5, Number(newR) || 2));
    const cN = Math.max(1, Math.min(5, Number(newC) || 2));
    const next = [];
    for (let r = 0; r < rN; r++) {
      const row = [];
      for (let c = 0; c < cN; c++) {
        row.push((cdState.cells[r] && cdState.cells[r][c]) || "");
      }
      next.push(row);
    }
    cdState.rows = rN;
    cdState.cols = cN;
    cdState.cells = next;
    cdState.arrows = cdState.arrows.filter(
      (a) => a.fromR < rN && a.toR < rN && a.fromC < cN && a.toC < cN
    );
    cdState.connectSrc = null;
    if ($("tikzcdRows")) $("tikzcdRows").value = String(rN);
    if ($("tikzcdCols")) $("tikzcdCols").value = String(cN);
    renderTikzcdBuilder();
  }

  function applyTikzcdPreset(name) {
    if (name === "square") {
      cdState.rows = 2;
      cdState.cols = 2;
      cdState.cells = [["A", "B"], ["C", "D"]];
      cdState.arrows = [
        { fromR: 0, fromC: 0, toR: 0, toC: 1, label: "f", style: "", swap: false },
        { fromR: 0, fromC: 0, toR: 1, toC: 0, label: "g", style: "", swap: true },
        { fromR: 0, fromC: 1, toR: 1, toC: 1, label: "h", style: "", swap: false },
        { fromR: 1, fromC: 0, toR: 1, toC: 1, label: "k", style: "", swap: true },
      ];
    } else if (name === "exact") {
      cdState.rows = 2;
      cdState.cols = 5;
      cdState.cells = [
        ["0", "A", "B", "C", "0"],
        ["", "", "", "", ""],
      ];
      cdState.arrows = [
        { fromR: 0, fromC: 0, toR: 0, toC: 1, label: "", style: "", swap: false },
        { fromR: 0, fromC: 1, toR: 0, toC: 2, label: "i", style: "hook", swap: false },
        { fromR: 0, fromC: 2, toR: 0, toC: 3, label: "p", style: "two heads", swap: false },
        { fromR: 0, fromC: 3, toR: 0, toC: 4, label: "", style: "", swap: false },
      ];
    } else if (name === "pullback") {
      cdState.rows = 3;
      cdState.cols = 3;
      cdState.cells = [
        ["T", "", ""],
        ["", "X \\times_Z Y", "Y"],
        ["", "X", "Z"],
      ];
      cdState.arrows = [
        { fromR: 0, fromC: 0, toR: 1, toC: 1, label: "\\exists!", style: "dashed", swap: false },
        { fromR: 0, fromC: 0, toR: 1, toC: 2, label: "q", style: "bend left=25", swap: false },
        { fromR: 0, fromC: 0, toR: 2, toC: 1, label: "p", style: "bend right=25", swap: true },
        { fromR: 1, fromC: 1, toR: 1, toC: 2, label: "\\pi_Y", style: "", swap: false },
        { fromR: 1, fromC: 1, toR: 2, toC: 1, label: "\\pi_X", style: "", swap: true },
        { fromR: 1, fromC: 2, toR: 2, toC: 2, label: "g", style: "", swap: false },
        { fromR: 2, fromC: 1, toR: 2, toC: 2, label: "f", style: "", swap: true },
      ];
    } else if (name === "triangle") {
      cdState.rows = 2;
      cdState.cols = 2;
      cdState.cells = [["X", "Y"], ["", "Z"]];
      cdState.arrows = [
        { fromR: 0, fromC: 0, toR: 0, toC: 1, label: "f", style: "", swap: false },
        { fromR: 0, fromC: 1, toR: 1, toC: 1, label: "g", style: "", swap: false },
        { fromR: 0, fromC: 0, toR: 1, toC: 1, label: "g \\circ f", style: "", swap: true },
      ];
    }
    cdState.connectSrc = null;
    if ($("tikzcdRows")) $("tikzcdRows").value = String(cdState.rows);
    if ($("tikzcdCols")) $("tikzcdCols").value = String(cdState.cols);
    renderTikzcdBuilder();
  }

  function arrowDirString(a) {
    const dr = a.toR - a.fromR;
    const dc = a.toC - a.fromC;
    let s = "";
    if (dr > 0) s += "d".repeat(dr);
    else if (dr < 0) s += "u".repeat(-dr);
    if (dc > 0) s += "r".repeat(dc);
    else if (dc < 0) s += "l".repeat(-dc);
    return s;
  }

  function generateTikzcdLatex() {
    // Trim trailing completely empty rows/cols if none have cells or arrows
    let maxR = 0;
    let maxC = 0;
    for (let r = 0; r < cdState.rows; r++) {
      for (let c = 0; c < cdState.cols; c++) {
        if ((cdState.cells[r][c] || "").trim()) {
          maxR = Math.max(maxR, r);
          maxC = Math.max(maxC, c);
        }
      }
    }
    for (const a of cdState.arrows) {
      maxR = Math.max(maxR, a.fromR, a.toR);
      maxC = Math.max(maxC, a.fromC, a.toC);
    }

    const rowLines = [];
    for (let r = 0; r <= maxR; r++) {
      const colStrs = [];
      for (let c = 0; c <= maxC; c++) {
        let cellTxt = (cdState.cells[r][c] || "").trim();
        const outArrows = cdState.arrows.filter((a) => a.fromR === r && a.fromC === c);
        const arrowCode = outArrows
          .map((a) => {
            const opts = [arrowDirString(a)];
            const lbl = (a.label || "").trim();
            if (lbl) {
              const safeLbl = lbl.replace(/"/g, "");
              opts.push(`"${safeLbl}"${a.swap ? "'" : ""}`);
            }
            if (a.style) opts.push(a.style);
            return `\\arrow[${opts.join(", ")}]`;
          })
          .join(" ");
        if (arrowCode) {
          cellTxt = cellTxt ? `${cellTxt} ${arrowCode}` : arrowCode;
        }
        colStrs.push(cellTxt);
      }
      rowLines.push("    " + colStrs.join(" & "));
    }
    return "\\[\n  \\begin{tikzcd}\n" + rowLines.join(" \\\\\n") + "\n  \\end{tikzcd}\n\\]\n";
  }

  function cellCoordLabel(r, c) {
    const val = (cdState.cells[r] && cdState.cells[r][c] || "").trim();
    return `(${r + 1},${c + 1})${val ? " " + val.slice(0, 12) : ""}`;
  }

  function drawTikzcdOverlay() {
    const stage = $("tikzcdGridStage");
    const svg = $("tikzcdSvgOverlay");
    if (!stage || !svg) return;
    const stRect = stage.getBoundingClientRect();
    if (!stRect.width || !stRect.height) return;

    svg.setAttribute("viewBox", `0 0 ${stRect.width} ${stRect.height}`);
    const cellRects = new Map();
    stage.querySelectorAll(".tikzcd-cell").forEach((el) => {
      const r = Number(el.dataset.r);
      const c = Number(el.dataset.c);
      const cr = el.getBoundingClientRect();
      cellRects.set(`${r},${c}`, {
        cx: cr.left - stRect.left + cr.width / 2,
        cy: cr.top - stRect.top + cr.height / 2,
        w: cr.width,
        h: cr.height,
      });
    });

    const parts = [
      `<defs>
        <marker id="cdHead" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="var(--primary)"></path>
        </marker>
      </defs>`,
    ];

    for (const a of cdState.arrows) {
      const p1 = cellRects.get(`${a.fromR},${a.fromC}`);
      const p2 = cellRects.get(`${a.toR},${a.toC}`);
      if (!p1 || !p2) continue;
      const dx = p2.cx - p1.cx;
      const dy = p2.cy - p1.cy;
      const dist = Math.hypot(dx, dy) || 1;
      const ux = dx / dist;
      const uy = dy / dist;
      const pad1 = Math.min(dist * 0.35, Math.abs(ux) * (p1.w / 2 + 5) + Math.abs(uy) * (p1.h / 2 + 5));
      const pad2 = Math.min(dist * 0.35, Math.abs(ux) * (p2.w / 2 + 7) + Math.abs(uy) * (p2.h / 2 + 7));
      const x1 = p1.cx + ux * pad1;
      const y1 = p1.cy + uy * pad1;
      const x2 = p2.cx - ux * pad2;
      const y2 = p2.cy - uy * pad2;

      const nx = -uy;
      const ny = ux;
      let bend = 0;
      if ((a.style || "").includes("bend left")) bend = -28;
      else if ((a.style || "").includes("bend right")) bend = 28;
      const mx = (x1 + x2) / 2 + nx * bend;
      const my = (y1 + y2) / 2 + ny * bend;

      const dash = (a.style || "").includes("dashed") ? "5 4" : "";
      const isEq = a.style === "equal";
      if (isEq) {
        parts.push(`<line x1="${x1 + nx * 2}" y1="${y1 + ny * 2}" x2="${x2 + nx * 2}" y2="${y2 + ny * 2}" stroke="var(--primary)" stroke-width="1.4"></line>`);
        parts.push(`<line x1="${x1 - nx * 2}" y1="${y1 - ny * 2}" x2="${x2 - nx * 2}" y2="${y2 - ny * 2}" stroke="var(--primary)" stroke-width="1.4"></line>`);
      } else {
        const d = bend ? `M ${x1} ${y1} Q ${mx} ${my} ${x2} ${y2}` : `M ${x1} ${y1} L ${x2} ${y2}`;
        parts.push(`<path d="${d}" fill="none" stroke="var(--primary)" stroke-width="1.6" stroke-dasharray="${dash}" marker-end="url(#cdHead)"></path>`);
      }
      if (a.label) {
        const side = a.swap ? 13 : -11;
        const lx = mx + nx * side;
        const ly = my + ny * side;
        parts.push(`<text x="${lx}" y="${ly}" text-anchor="middle" font-size="11" font-family="var(--font-mono)" fill="var(--text)">${escapeHtml(a.label)}</text>`);
      }
    }
    svg.innerHTML = parts.join("");
  }

  function renderTikzcdBuilder() {
    const grid = $("tikzcdGridCells");
    if (!grid) return;
    grid.style.gridTemplateColumns = `repeat(${cdState.cols}, minmax(0, 1fr))`;

    let html = "";
    for (let r = 0; r < cdState.rows; r++) {
      for (let c = 0; c < cdState.cols; c++) {
        const isSrc = cdState.connectSrc && cdState.connectSrc.r === r && cdState.connectSrc.c === c;
        html += `
        <div class="tikzcd-cell${isSrc ? " connect-src" : ""}" data-r="${r}" data-c="${c}">
          <span class="tikzcd-cell-coord">${r + 1},${c + 1}</span>
          <input type="text" class="tikzcd-cell-input" data-r="${r}" data-c="${c}" value="${escapeHtml(cdState.cells[r][c] || "")}" placeholder="节点" spellcheck="false" autocomplete="off" />
        </div>`;
      }
    }
    grid.innerHTML = html;

    grid.querySelectorAll(".tikzcd-cell-input").forEach((inp) => {
      inp.addEventListener("input", () => {
        const r = Number(inp.dataset.r);
        const c = Number(inp.dataset.c);
        cdState.cells[r][c] = inp.value;
        updateTikzcdOutputs();
      });
      inp.addEventListener("click", (e) => {
        if (!cdState.connectMode) return;
        e.preventDefault();
        const r = Number(inp.dataset.r);
        const c = Number(inp.dataset.c);
        if (!cdState.connectSrc) {
          cdState.connectSrc = { r, c };
          renderTikzcdBuilder();
          showToast(`已选起点 (${r + 1},${c + 1})，再点目标节点即可添加箭头`, 1800);
        } else if (cdState.connectSrc.r === r && cdState.connectSrc.c === c) {
          cdState.connectSrc = null;
          renderTikzcdBuilder();
        } else {
          cdState.arrows.push({
            fromR: cdState.connectSrc.r,
            fromC: cdState.connectSrc.c,
            toR: r,
            toC: c,
            label: ($("tikzcdArrowLabel") ? $("tikzcdArrowLabel").value : "").trim(),
            style: $("tikzcdArrowStyle") ? $("tikzcdArrowStyle").value : "",
            swap: Boolean($("tikzcdArrowSwap") && $("tikzcdArrowSwap").checked),
          });
          cdState.connectSrc = null;
          renderTikzcdBuilder();
        }
      });
    });

    // Populate From/To selects
    const opts = [];
    for (let r = 0; r < cdState.rows; r++) {
      for (let c = 0; c < cdState.cols; c++) {
        opts.push(`<option value="${r},${c}">${escapeHtml(cellCoordLabel(r, c))}</option>`);
      }
    }
    const prevFrom = $("tikzcdArrowFrom") ? $("tikzcdArrowFrom").value : "0,0";
    const prevTo = $("tikzcdArrowTo") ? $("tikzcdArrowTo").value : `0,${Math.min(1, cdState.cols - 1)}`;
    if ($("tikzcdArrowFrom")) {
      $("tikzcdArrowFrom").innerHTML = opts.join("");
      if (Array.from($("tikzcdArrowFrom").options).some((o) => o.value === prevFrom)) {
        $("tikzcdArrowFrom").value = prevFrom;
      }
    }
    if ($("tikzcdArrowTo")) {
      $("tikzcdArrowTo").innerHTML = opts.join("");
      if (Array.from($("tikzcdArrowTo").options).some((o) => o.value === prevTo)) {
        $("tikzcdArrowTo").value = prevTo;
      }
    }

    updateTikzcdOutputs();
  }

  function updateTikzcdOutputs() {
    const list = $("tikzcdArrowList");
    if (list) {
      if (cdState.arrows.length === 0) {
        list.innerHTML = `<div class="muted-hint" style="padding:6px;">暂无箭头，用下方栏或开启「点击连线」添加。</div>`;
      } else {
        list.innerHTML = cdState.arrows
          .map(
            (a, i) => `
            <div class="tikzcd-arrow-item">
              <span>(${a.fromR + 1},${a.fromC + 1}) → (${a.toR + 1},${a.toC + 1})${a.label ? ` [${escapeHtml(a.label)}]` : ""}${a.style ? ` · ${escapeHtml(a.style)}` : ""}</span>
              <button type="button" class="btn btn-xs btn-plain cd-del-arrow" data-idx="${i}">×</button>
            </div>`
          )
          .join("");
        list.querySelectorAll(".cd-del-arrow").forEach((b) => {
          b.addEventListener("click", () => {
            cdState.arrows.splice(Number(b.dataset.idx), 1);
            renderTikzcdBuilder();
          });
        });
      }
    }
    if ($("tikzcdCodePreview")) {
      $("tikzcdCodePreview").value = generateTikzcdLatex();
    }
    requestAnimationFrame(drawTikzcdOverlay);
  }

  function bindTikzcdUI() {
    if ($("tikzcdRows")) $("tikzcdRows").addEventListener("change", () => resizeCdGrid($("tikzcdRows").value, cdState.cols));
    if ($("tikzcdCols")) $("tikzcdCols").addEventListener("change", () => resizeCdGrid(cdState.rows, $("tikzcdCols").value));
    if ($("tikzcdPreset")) {
      $("tikzcdPreset").addEventListener("change", () => {
        if ($("tikzcdPreset").value) {
          applyTikzcdPreset($("tikzcdPreset").value);
          $("tikzcdPreset").value = "";
        }
      });
    }
    if ($("tikzcdConnectToggle")) {
      $("tikzcdConnectToggle").addEventListener("click", () => {
        cdState.connectMode = !cdState.connectMode;
        cdState.connectSrc = null;
        $("tikzcdConnectToggle").textContent = cdState.connectMode ? "点击连线：开" : "点击连线：关";
        $("tikzcdConnectToggle").className = `btn btn-xs ${cdState.connectMode ? "btn-primary" : "btn-tinted"}`;
        renderTikzcdBuilder();
      });
    }
    if ($("btnTikzcdReset")) {
      $("btnTikzcdReset").addEventListener("click", () => {
        cdState.cells = Array.from({ length: cdState.rows }, () => Array.from({ length: cdState.cols }, () => ""));
        cdState.arrows = [];
        cdState.connectSrc = null;
        renderTikzcdBuilder();
      });
    }
    if ($("btnTikzcdAddArrow")) {
      $("btnTikzcdAddArrow").addEventListener("click", () => {
        const [r1, c1] = ($("tikzcdArrowFrom").value || "0,0").split(",").map(Number);
        const [r2, c2] = ($("tikzcdArrowTo").value || "0,0").split(",").map(Number);
        if (r1 === r2 && c1 === c2) return showToast("起点与终点不能相同");
        cdState.arrows.push({
          fromR: r1,
          fromC: c1,
          toR: r2,
          toC: c2,
          label: ($("tikzcdArrowLabel") ? $("tikzcdArrowLabel").value : "").trim(),
          style: $("tikzcdArrowStyle") ? $("tikzcdArrowStyle").value : "",
          swap: Boolean($("tikzcdArrowSwap") && $("tikzcdArrowSwap").checked),
        });
        renderTikzcdBuilder();
      });
    }
    if ($("btnTikzcdCopy")) {
      $("btnTikzcdCopy").addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText($("tikzcdCodePreview").value);
          showToast("已复制 tikz-cd 代码");
        } catch {
          showToast("请手动全选复制");
        }
      });
    }
    if ($("btnTikzcdInsert")) {
      $("btnTikzcdInsert").addEventListener("click", async () => {
        const code = ($("tikzcdCodePreview") ? $("tikzcdCodePreview").value : "").trim();
        if (!code) return;
        closeModal("modalMathTools");
        insertSnippetAtCursor("\n" + code + "\n", "tikz-cd 交换图");
        if ($("chkTikzcdAutoPkg") && $("chkTikzcdAutoPkg").checked && state.currentFile.endsWith(".tex")) {
          if (typeof injectPackageIntoPreamble === "function") {
            const val = $("codeEditor") ? $("codeEditor").value : "";
            if (!/\\usepackage(?:\[[^\]]*\])?\{[^}]*tikz-cd[^}]*\}/.test(val)) {
              await injectPackageIntoPreamble("tikz-cd", "\\usepackage{tikz-cd}");
            }
          }
        }
      });
    }
  }

  /* =========================================================================
   * 3. Math-Mode Fast Snippets Engine (Tab Expansion + Multi-Tabstop)
   * ========================================================================= */
  const SNIPPETS_STORAGE_KEY = "hachimitex_math_snippets_v1";
  const DEFAULT_MATH_SNIPPETS = [
    { trigger: "//", body: "\\frac{$1}{$2}", desc: "分式" },
    { trigger: "bbR", body: "\\mathbb{R}", desc: "实数集 ℝ" },
    { trigger: "bbN", body: "\\mathbb{N}", desc: "自然数集 ℕ" },
    { trigger: "bbZ", body: "\\mathbb{Z}", desc: "整数集 ℤ" },
    { trigger: "bbC", body: "\\mathbb{C}", desc: "复数集 ℂ" },
    { trigger: "bbE", body: "\\mathbb{E}[$1]", desc: "数学期望 𝔼" },
    { trigger: "bbP", body: "\\mathbb{P}($1)", desc: "概率 ℙ" },
    { trigger: "cal", body: "\\mathcal{$1}", desc: "花体字母" },
    { trigger: "frak", body: "\\mathfrak{$1}", desc: "哥特体" },
    { trigger: "sum", body: "\\sum_{$1}^{$2}", desc: "求和 ∑" },
    { trigger: "prod", body: "\\prod_{$1}^{$2}", desc: "连乘 ∏" },
    { trigger: "int", body: "\\int_{$1}^{$2} $3 \\,\\mathrm{d}$4", desc: "定积分 ∫" },
    { trigger: "lim", body: "\\lim_{$1 \\to $2}", desc: "极限" },
    { trigger: "sup", body: "\\sup_{$1}", desc: "上确界" },
    { trigger: "inf", body: "\\inf_{$1}", desc: "下确界" },
    { trigger: "norm", body: "\\|$1\\|", desc: "范数 ‖·‖" },
    { trigger: "abs", body: "|$1|", desc: "绝对值" },
    { trigger: "ip", body: "\\langle $1, $2 \\rangle", desc: "内积 ⟨·,·⟩" },
    { trigger: "set", body: "\\{$1\\}", desc: "集合花括号" },
    { trigger: "seq", body: "\\{$1_n\\}_{n=1}^{\\infty}", desc: "无穷序列" },
    { trigger: "pdv", body: "\\frac{\\partial $1}{\\partial $2}", desc: "偏导数" },
    { trigger: "dv", body: "\\frac{\\mathrm{d}$1}{\\mathrm{d}$2}", desc: "全导数" },
    { trigger: "lrp", body: "\\left( $1 \\right)", desc: "自适应圆括号" },
    { trigger: "lrb", body: "\\left[ $1 \\right]", desc: "自适应方括号" },
    { trigger: "eps", body: "\\varepsilon", desc: "ε (varepsilon)" },
    { trigger: "to", body: "\\to", desc: "右箭头 →" },
  ];

  const MATH_ENV_SET = new Set([
    "equation", "equation*", "align", "align*", "gather", "gather*",
    "multline", "multline*", "flalign", "flalign*", "eqnarray", "eqnarray*",
    "math", "displaymath", "tikzcd",
  ]);

  const snipState = {
    snippets: [],
    activeStops: [], // remaining absolute character offsets for Tab jump
    lastValLen: 0,
  };

  function loadMathSnippets() {
    try {
      const raw = localStorage.getItem(SNIPPETS_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed) && parsed.length > 0) {
          snipState.snippets = parsed;
          return;
        }
      }
    } catch {}
    snipState.snippets = DEFAULT_MATH_SNIPPETS.map((x) => ({ ...x }));
  }

  function saveMathSnippets() {
    try {
      localStorage.setItem(SNIPPETS_STORAGE_KEY, JSON.stringify(snipState.snippets));
    } catch {}
  }

  function isCursorInMathMode(text, pos) {
    // Scan from beginning (or recent 24KB window aligned at newline for very large files)
    let start = 0;
    if (pos > 24000) {
      const nl = text.lastIndexOf("\n", pos - 24000);
      start = nl >= 0 ? nl + 1 : 0;
    }
    let inDollar = false;
    let inDblDollar = false;
    let inParen = false;
    let inBracket = false;
    let envDepth = 0;
    let i = start;

    while (i < pos) {
      const ch = text[i];
      if (ch === "%") {
        // Skip LaTeX comment to end of line
        const nl = text.indexOf("\n", i);
        if (nl === -1 || nl >= pos) return false;
        i = nl + 1;
        continue;
      }
      if (ch === "\\") {
        const nxt = text[i + 1] || "";
        if (nxt === "(") { inParen = true; i += 2; continue; }
        if (nxt === ")") { inParen = false; i += 2; continue; }
        if (nxt === "[") { inBracket = true; i += 2; continue; }
        if (nxt === "]") { inBracket = false; i += 2; continue; }
        if (text.startsWith("\\begin{", i)) {
          const close = text.indexOf("}", i + 7);
          if (close !== -1 && close < pos) {
            const ename = text.slice(i + 7, close).trim();
            if (MATH_ENV_SET.has(ename)) envDepth++;
            i = close + 1;
            continue;
          }
        }
        if (text.startsWith("\\end{", i)) {
          const close = text.indexOf("}", i + 5);
          if (close !== -1 && close < pos) {
            const ename = text.slice(i + 5, close).trim();
            if (MATH_ENV_SET.has(ename) && envDepth > 0) envDepth--;
            i = close + 1;
            continue;
          }
        }
        i += 2;
        continue;
      }
      if (ch === "$") {
        if (text[i + 1] === "$" && !inDollar) {
          inDblDollar = !inDblDollar;
          i += 2;
          continue;
        }
        if (!inDblDollar) {
          inDollar = !inDollar;
        }
        i += 1;
        continue;
      }
      i += 1;
    }
    return inDollar || inDblDollar || inParen || inBracket || envDepth > 0;
  }

  function tryHandleMathTab(editor) {
    if (!editor || !state.currentFile.endsWith(".tex")) return false;
    if (state.editorPrefs.mathSnippets === false) return false;
    if (editor.selectionStart !== editor.selectionEnd) return false;

    const pos = editor.selectionStart;
    const val = editor.value;

    // 1. If we have active tabstops from a recent snippet expansion, jump to the next stop!
    if (snipState.activeStops.length > 0) {
      const nextStop = snipState.activeStops.shift();
      if (typeof nextStop === "number" && nextStop >= 0 && nextStop <= val.length) {
        editor.setSelectionRange(nextStop, nextStop);
        updateCursorPos();
        return true;
      }
    }

    // 2. Only expand triggers when cursor is inside math mode
    if (!isCursorInMathMode(val, pos)) return false;

    const lineStart = val.lastIndexOf("\n", pos - 1) + 1;
    const before = val.slice(lineStart, pos);
    if (!before) return false;

    // Sort longest triggers first so `bbR` matches before `R`, etc.
    const sorted = [...snipState.snippets].sort((a, b) => (b.trigger || "").length - (a.trigger || "").length);
    for (const sn of sorted) {
      const trig = sn.trigger || "";
      if (!trig || !before.endsWith(trig)) continue;
      const prevIdx = before.length - trig.length - 1;
      const prevCh = prevIdx >= 0 ? before[prevIdx] : "";
      const isAlphaNum = /^[a-zA-Z0-9_]+$/.test(trig);
      if (isAlphaNum) {
        // Must not be part of a longer word or LaTeX command (e.g. \sum or assume)
        if (prevCh && /[a-zA-Z0-9_\\]/.test(prevCh)) continue;
      } else {
        if (prevCh === "\\" || prevCh === trig[0]) continue;
      }

      // Parse $1, $2, ... tabstops inside sn.body
      const body = String(sn.body || "");
      const stopMatches = [];
      let expanded = "";
      const re = /\$(\d)/g;
      let last = 0;
      let m;
      while ((m = re.exec(body)) !== null) {
        expanded += body.slice(last, m.index);
        stopMatches.push({ num: Number(m[1]), relOffset: expanded.length });
        last = m.index + m[0].length;
      }
      expanded += body.slice(last);

      const replStart = pos - trig.length;
      recordEditorHistory({ force: true, kind: "pre_math_snip" });
      editor.value = val.slice(0, replStart) + expanded + val.slice(pos);

      if (stopMatches.length > 0) {
        stopMatches.sort((a, b) => (a.num === 0 ? 99 : a.num) - (b.num === 0 ? 99 : b.num));
        const absStops = stopMatches.map((x) => replStart + x.relOffset);
        // Append exit stop at end of expanded snippet if not already at end
        const endPos = replStart + expanded.length;
        if (absStops[absStops.length - 1] !== endPos) absStops.push(endPos);
        const firstStop = absStops.shift();
        snipState.activeStops = absStops;
        snipState.lastValLen = editor.value.length;
        editor.setSelectionRange(firstStop, firstStop);
      } else {
        snipState.activeStops = [];
        const endPos = replStart + expanded.length;
        editor.setSelectionRange(endPos, endPos);
      }

      state.dirty = true;
      $("saveStatus").textContent = "未保存";
      recordEditorHistory({ force: true, kind: "math_snip" });
      updateLineNumbers();
      updateCursorPos();
      scheduleAnalyze();
      return true;
    }

    return false;
  }

  function renderMathSnippetsList() {
    const box = $("mathSnippetsList");
    if (!box) return;
    const q = ($("mathSnipSearch") ? $("mathSnipSearch").value : "").trim().toLowerCase();
    const list = snipState.snippets.filter(
      (s) => !q || `${s.trigger} ${s.body} ${s.desc || ""}`.toLowerCase().includes(q)
    );
    if (list.length === 0) {
      box.innerHTML = `<div class="muted-hint">没有匹配的极速短语。</div>`;
      return;
    }
    box.innerHTML = list
      .map(
        (s) => `
        <div class="math-snip-row">
          <div style="display:flex;align-items:center;gap:8px;min-width:0;flex:1;">
            <span class="math-snip-trigger">${escapeHtml(s.trigger)}</span>
            <div style="min-width:0;flex:1;">
              <div class="math-snip-body" title="${escapeHtml(s.body)}">${escapeHtml(s.body)}</div>
              ${s.desc ? `<div class="math-snip-desc">${escapeHtml(s.desc)}</div>` : ""}
            </div>
          </div>
          <button type="button" class="btn btn-xs btn-plain snip-del-btn" data-trig="${escapeHtml(s.trigger)}" title="删除">×</button>
        </div>`
      )
      .join("");
    box.querySelectorAll(".snip-del-btn").forEach((b) => {
      b.addEventListener("click", () => {
        const trig = b.dataset.trig;
        snipState.snippets = snipState.snippets.filter((x) => x.trigger !== trig);
        saveMathSnippets();
        renderMathSnippetsList();
      });
    });
  }

  function bindMathSnippetsUI() {
    loadMathSnippets();
    const ed = $("codeEditor");
    if (ed) {
      ed.addEventListener("input", () => {
        if (snipState.activeStops.length > 0) {
          const delta = ed.value.length - snipState.lastValLen;
          const caret = ed.selectionStart;
          snipState.activeStops = snipState.activeStops.map((st) => (st >= caret - Math.max(0, delta) ? Math.max(0, st + delta) : st));
          snipState.lastValLen = ed.value.length;
        }
      });
      ed.addEventListener("keydown", (e) => {
        if (e.key === "Escape") snipState.activeStops = [];
      });
    }
    if ($("chkMathSnippetsTab")) {
      $("chkMathSnippetsTab").checked = state.editorPrefs.mathSnippets !== false;
      $("chkMathSnippetsTab").addEventListener("change", () => {
        state.editorPrefs.mathSnippets = $("chkMathSnippetsTab").checked;
        if ($("prefMathSnippets")) $("prefMathSnippets").checked = state.editorPrefs.mathSnippets;
        saveAndApplyEditorPrefs();
      });
    }
    if ($("mathSnipSearch")) $("mathSnipSearch").addEventListener("input", renderMathSnippetsList);
    if ($("btnAddMathSnip")) {
      $("btnAddMathSnip").addEventListener("click", () => {
        const trigger = ($("mathSnipTrigger") ? $("mathSnipTrigger").value : "").trim();
        const body = ($("mathSnipBody") ? $("mathSnipBody").value : "").trim();
        const desc = ($("mathSnipDesc") ? $("mathSnipDesc").value : "").trim();
        if (!trigger || !body) return showToast("请输入触发词与展开模板");
        snipState.snippets = [
          { trigger, body, desc: desc || "自定义短语" },
          ...snipState.snippets.filter((x) => x.trigger !== trigger),
        ];
        saveMathSnippets();
        $("mathSnipTrigger").value = "";
        $("mathSnipBody").value = "";
        if ($("mathSnipDesc")) $("mathSnipDesc").value = "";
        renderMathSnippetsList();
        showToast(`✅ 已添加数学短语：${trigger} → Tab 展开`, 2200);
      });
    }
    if ($("btnResetMathSnips")) {
      $("btnResetMathSnips").addEventListener("click", () => {
        snipState.snippets = DEFAULT_MATH_SNIPPETS.map((x) => ({ ...x }));
        saveMathSnippets();
        renderMathSnippetsList();
        showToast("已恢复默认数学极速短语", 2000);
      });
    }
  }

  /* =========================================================================
   * 4. Beamer Single-Frame Fast Preview
   * ========================================================================= */
  function isActiveBufferBeamer() {
    if (!state.currentFile || !state.currentFile.endsWith(".tex") || !$("codeEditor")) return false;
    const head = $("codeEditor").value.split("\n").slice(0, 80);
    for (const raw of head) {
      const code = raw.replace(/(?<!\\)%.*$/, "");
      if (/\\documentclass(?:\[[^\]]*\])?\{beamer\}/.test(code)) return true;
    }
    return false;
  }

  function updateBeamerToolbar() {
    const btn = $("btnBeamerFramePreview");
    if (!btn) return;
    btn.classList.toggle("hidden", !isActiveBufferBeamer());
  }

  async function runBeamerFramePreview() {
    if (!state.currentProject) return showToast("请先打开一个项目");
    if (!isActiveBufferBeamer()) return showToast("当前文件不是 Beamer 演示文稿（未检测到 \\documentclass{beamer}）");
    const btn = $("btnBeamerFramePreview");
    if (btn) btn.disabled = true;
    showToast("正在单帧极速编译当前幻灯片…", 2000);
    try {
      const { line } = getCursorLineCol();
      const src = expandFoldsInText($("codeEditor").value);
      const res = await api(
        "POST",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/beamer/frame-preview`,
        { file: state.currentFile, source: src, cursor_line: line }
      );
      const b = res.build;
      if (!b || !b.has_pdf) {
        showToast(`单帧编译失败：${res.error || (b && b.error) || "请检查当前帧语法"}`, 4200);
        return;
      }
      state.activeDiffBuild = b;
      const label = `单帧预览 · 第 ${res.frame_index}/${res.total_frames} 帧 (${res.frame_title})`;
      renderPdfPane(b, { isDiff: true, diffLabel: label, stamp: Date.now(), resetScroll: true });
      showToast(`⚡ 已预览第 ${res.frame_index}/${res.total_frames} 帧「${res.frame_title}」（${b.elapsed_ms || 0}ms）`, 3200);
    } catch (err) {
      showToast(`单帧预览失败：${err.message}`, 4000);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  /* =========================================================================
   * 5. Lossless Academic Journal Template Re-Formatter
   * ========================================================================= */
  const jcState = {
    targets: [],
    selectedTarget: "amsart",
    lastPreview: null,
  };

  async function openJournalConvertModal() {
    if (!state.currentProject) return showToast("请先打开一个项目");
    if (!state.currentFile.endsWith(".tex")) return showToast("请先打开要改投的论文主 .tex 文件");
    openModal("modalJournalConvert");
    if (!jcState.targets.length) {
      try {
        const res = await api("GET", "/api/journal/targets");
        jcState.targets = res.targets || [];
      } catch (err) {
        showToast(`加载期刊模板列表失败：${err.message}`);
      }
    }
    const curTex = expandFoldsInText($("codeEditor").value);
    const mCls = curTex.match(/\\documentclass(?:\[[^\]]*\])?\{([^}]+)\}/);
    const curCls = mCls ? mCls[1].trim() : "article";
    if ($("jcCurrentFormat")) $("jcCurrentFormat").textContent = `当前：${curCls}`;
    if (curCls.toLowerCase().includes(jcState.selectedTarget.toLowerCase())) {
      jcState.selectedTarget = jcState.selectedTarget === "amsart" ? "elsarticle" : "amsart";
    }
    renderJournalTargets();
    await previewJournalConversion();
  }

  function renderJournalTargets() {
    const grid = $("jcTargetGrid");
    if (!grid) return;
    grid.innerHTML = jcState.targets
      .map(
        (t) => `
        <button type="button" class="jc-target-card${t.id === jcState.selectedTarget ? " active" : ""}" data-jcid="${escapeHtml(t.id)}">
          <div class="jc-card-head">
            <span>${escapeHtml(t.name)}</span>
            <span class="badge badge-muted">${escapeHtml(t.badge || "")}</span>
          </div>
          <div class="jc-card-desc">${escapeHtml(t.desc || "")}</div>
        </button>`
      )
      .join("");
    grid.querySelectorAll(".jc-target-card").forEach((btn) => {
      btn.addEventListener("click", () => {
        jcState.selectedTarget = btn.dataset.jcid;
        renderJournalTargets();
        previewJournalConversion();
      });
    });
  }

  async function previewJournalConversion() {
    if (!state.currentProject) return;
    const diffBox = $("jcDiffBox");
    const notesBox = $("jcNotesBox");
    const metaBar = $("jcMetaSummary");
    if (diffBox) diffBox.innerHTML = `<div class="muted-hint">正在生成无损改投 Diff 预览…</div>`;
    if ($("btnJcApply")) $("btnJcApply").disabled = true;
    if ($("btnJcApplyCompile")) $("btnJcApplyCompile").disabled = true;

    try {
      const src = expandFoldsInText($("codeEditor").value);
      const res = await api(
        "POST",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/journal/convert`,
        {
          file: state.currentFile,
          source: src,
          target_format: jcState.selectedTarget,
          prefer_compilable: Boolean($("chkJcPreferCompilable") && $("chkJcPreferCompilable").checked),
          apply: false,
        }
      );
      jcState.lastPreview = res;
      if ($("jcCurrentFormat")) $("jcCurrentFormat").textContent = `当前：${res.source_format} → ${res.target_format}`;

      if (metaBar && res.metadata) {
        const md = res.metadata;
        metaBar.innerHTML = `
          <span class="badge badge-ok">正文 100% 原样保留</span>
          <span class="badge badge-muted">作者 ${(md.authors || []).length} 位</span>
          <span class="badge badge-muted">自定义宏 ${md.preserved_macros || 0} 条</span>
          <span class="badge badge-muted">用户宏包 ${md.preserved_packages || 0} 个</span>
          ${md.has_abstract ? `<span class="badge badge-muted">含摘要</span>` : ""}
          ${md.msc ? `<span class="badge badge-muted">MSC ${escapeHtml(md.msc)}</span>` : ""}`;
      }
      if (notesBox) {
        const notes = res.notes || [];
        if (notes.length) {
          notesBox.textContent = notes.join(" ");
          notesBox.classList.remove("hidden");
        } else {
          notesBox.classList.add("hidden");
        }
      }

      const hunks = (res.diff && res.diff.hunks) || [];
      if (diffBox) {
        if (hunks.length === 0) {
          diffBox.innerHTML = `<div class="muted-hint">当前文件已符合目标格式，无须修改。</div>`;
        } else {
          diffBox.innerHTML = hunks
            .slice(0, 12)
            .map(
              (h) => `
              <div class="diff-hunk">
                <div class="diff-hunk-head"><span>变更块（行 ${h.old_start} → ${h.new_start}）</span></div>
                <div class="diff-hunk-lines">
                  ${(h.lines || [])
                    .map(
                      (ln) =>
                        `<div class="diff-line ${ln.type === "add" ? "add" : ln.type === "del" ? "del" : "ctx"}"><span class="diff-line-sign">${
                          ln.type === "add" ? "+" : ln.type === "del" ? "-" : " "
                        }</span><span>${escapeHtml(ln.text)}</span></div>`
                    )
                    .join("")}
                </div>
              </div>`
            )
            .join("");
        }
      }
      if ($("btnJcApply")) $("btnJcApply").disabled = false;
      if ($("btnJcApplyCompile")) $("btnJcApplyCompile").disabled = false;
    } catch (err) {
      if (diffBox) diffBox.innerHTML = `<div class="muted-hint">❌ ${escapeHtml(err.message)}</div>`;
    }
  }

  async function applyJournalConversion(recompile) {
    if (!state.currentProject) return;
    const btn1 = $("btnJcApply");
    const btn2 = $("btnJcApplyCompile");
    if (btn1) btn1.disabled = true;
    if (btn2) btn2.disabled = true;
    try {
      const src = expandFoldsInText($("codeEditor").value);
      const res = await api(
        "POST",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/journal/convert`,
        {
          file: state.currentFile,
          source: src,
          target_format: jcState.selectedTarget,
          prefer_compilable: Boolean($("chkJcPreferCompilable") && $("chkJcPreferCompilable").checked),
          apply: true,
        }
      );
      recordEditorHistory({ force: true, kind: "pre_journal_convert" });
      state.foldedProofs.clear();
      $("codeEditor").value = res.converted_tex;
      state.dirty = false;
      $("saveStatus").textContent = "已保存";
      recordEditorHistory({ force: true, kind: "journal_convert" });
      updateLineNumbers();
      updateCursorPos();
      closeModal("modalJournalConvert");
      await runAnalyze();
      showToast(`✅ 已无损改投为 ${jcState.selectedTarget}（已自动保存快照，支持 ⌘Z 撤回）`, 3600);
      if (recompile) await runCompile();
    } catch (err) {
      showToast(`应用改投失败：${err.message}`, 4000);
    } finally {
      if (btn1) btn1.disabled = false;
      if (btn2) btn2.disabled = false;
    }
  }

  function bindJournalConvertUI() {
    if ($("chkJcPreferCompilable")) $("chkJcPreferCompilable").addEventListener("change", previewJournalConversion);
    if ($("btnJcApply")) $("btnJcApply").addEventListener("click", () => applyJournalConversion(false));
    if ($("btnJcApplyCompile")) $("btnJcApplyCompile").addEventListener("click", () => applyJournalConversion(true));
  }

  /* =========================================================================
   * 6. Cross-Project & Cloud Workspace File Import (.bib / .sty / .tex / Figs)
   * ========================================================================= */
  const impState = {
    sources: [],
    selectedSource: null, // { source_kind, source_id, name }
    files: [],
    kindFilter: "all",
    checkedPaths: new Set(),
  };

  function formatSizeShort(bytes) {
    const n = Number(bytes || 0);
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
    return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  }

  async function openImportProjectFileModal() {
    if (!state.currentProject) return showToast("请先打开目标论文项目");
    impState.selectedSource = null;
    impState.files = [];
    impState.checkedPaths.clear();
    if ($("impResultBox")) $("impResultBox").classList.add("hidden");
    if ($("impBibModeRow")) $("impBibModeRow").classList.add("hidden");
    if ($("btnImpConfirm")) {
      $("btnImpConfirm").disabled = true;
      $("btnImpConfirm").textContent = "导入选中文件";
    }
    openModal("modalImportProjectFile");

    // Refresh target project's .bib list so user can pick merge target
    try {
      const binfo = await refreshProjectBibInfo();
      const sel = $("impTargetBibSelect");
      if (sel && binfo) {
        const list = (binfo.bib_files && binfo.bib_files.length) ? binfo.bib_files : ["refs.bib"];
        sel.innerHTML = list.map((f) => `<option value="${escapeHtml(f)}">${escapeHtml(f)}</option>`).join("");
        if (binfo.default_bib) sel.value = binfo.default_bib;
      }
    } catch {}

    await loadImportSources();
  }

  async function loadImportSources() {
    if (!state.currentProject) return;
    const listEl = $("impSourcesList");
    const hintEl = $("impCloudHint");
    if (listEl) listEl.innerHTML = `<div class="muted-hint">正在读取本地与专属云端空间论文…</div>`;
    try {
      const res = await api(
        "GET",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/import-sources?cloud=1`
      );
      impState.sources = res.sources || [];
      if (hintEl) {
        if (!res.cloud_logged_in) {
          hintEl.textContent = "提示：登录 GitHub 后还可直接浏览并导入云端空间（hachimitex-workspace）论文中的 .bib 与宏包。";
          hintEl.classList.remove("hidden");
        } else if (res.cloud_error) {
          hintEl.textContent = `云端空间暂不可用（${res.cloud_error}），已展示全部本地项目。`;
          hintEl.classList.remove("hidden");
        } else {
          hintEl.classList.add("hidden");
        }
      }
      renderImportSourcesList();
    } catch (err) {
      if (listEl) listEl.innerHTML = `<div class="muted-hint">❌ 加载失败：${escapeHtml(err.message)}</div>`;
    }
  }

  function renderImportSourcesList() {
    const listEl = $("impSourcesList");
    if (!listEl) return;
    const q = ($("impSourceSearch") ? $("impSourceSearch").value : "").trim().toLowerCase();
    const filtered = impState.sources.filter(
      (s) => !q || `${s.name} ${s.workspace_folder || ""} ${s.location_label || ""}`.toLowerCase().includes(q)
    );
    if (filtered.length === 0) {
      listEl.innerHTML = `<div class="muted-hint">暂无其他可导入的本地或云端论文项目。</div>`;
      return;
    }
    listEl.innerHTML = filtered
      .map((s, idx) => {
        const active =
          impState.selectedSource &&
          impState.selectedSource.source_kind === s.source_kind &&
          impState.selectedSource.source_id === s.source_id;
        const isCloud = s.source_kind === "workspace_cloud";
        return `
        <button type="button" class="imp-source-row${active ? " active" : ""}" data-sidx="${idx}">
          <div class="imp-source-name">${isCloud ? "☁ " : ""}${escapeHtml(s.name)}</div>
          <div class="imp-source-meta">
            <span class="badge ${isCloud ? "badge-ok" : "badge-muted"}">${isCloud ? "云端空间" : "本地"}</span>
            <span>${s.file_count || 0} 文件</span>
            ${s.bib_count ? `<span>· ${s.bib_count} .bib</span>` : ""}
          </div>
        </button>`;
      })
      .join("");
    listEl.querySelectorAll(".imp-source-row").forEach((btn) => {
      btn.addEventListener("click", () => {
        const src = filtered[Number(btn.dataset.sidx)];
        if (src) selectImportSource(src);
      });
    });
  }

  async function selectImportSource(src) {
    impState.selectedSource = src;
    impState.checkedPaths.clear();
    renderImportSourcesList();
    if ($("impSelectedSourceTitle")) {
      $("impSelectedSourceTitle").textContent = `${src.source_kind === "workspace_cloud" ? "☁ " : ""}${src.name}`;
    }
    const fEl = $("impFilesList");
    if (fEl) fEl.innerHTML = `<div class="muted-hint">正在列出文件…</div>`;
    updateImportConfirmBar();

    try {
      const res = await api(
        "POST",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/import-sources/files`,
        { source_kind: src.source_kind, source_id: src.source_id }
      );
      impState.files = res.files || [];
      renderImportFilesList();
    } catch (err) {
      if (fEl) fEl.innerHTML = `<div class="muted-hint">❌ 读取文件列表失败：${escapeHtml(err.message)}</div>`;
    }
  }

  function renderImportFilesList() {
    const fEl = $("impFilesList");
    if (!fEl) return;
    const kf = impState.kindFilter;
    const list = impState.files.filter((f) => kf === "all" || f.kind === kf);
    if (list.length === 0) {
      fEl.innerHTML = `<div class="muted-hint">该分类下暂无可导入文件。</div>`;
      return;
    }
    const kindLabels = { bib: "BIB", style: "样式", tex: "TEX", image: "图片", other: "文件" };
    fEl.innerHTML = list
      .map((f) => {
        const chk = impState.checkedPaths.has(f.path);
        return `
        <label class="imp-file-row${chk ? " checked" : ""}">
          <input type="checkbox" class="imp-file-chk" value="${escapeHtml(f.path)}" ${chk ? "checked" : ""} />
          <span class="badge ${f.kind === "bib" ? "badge-ok" : "badge-muted"}">${kindLabels[f.kind] || "FILE"}</span>
          <span class="imp-file-path" title="${escapeHtml(f.path)}">${escapeHtml(f.path)}</span>
          <span class="muted-hint" style="padding:0;font-size:11px;">${formatSizeShort(f.size)}</span>
        </label>`;
      })
      .join("");
    fEl.querySelectorAll(".imp-file-chk").forEach((inp) => {
      inp.addEventListener("change", () => {
        if (inp.checked) impState.checkedPaths.add(inp.value);
        else impState.checkedPaths.delete(inp.value);
        inp.closest(".imp-file-row")?.classList.toggle("checked", inp.checked);
        updateImportConfirmBar();
      });
    });
    updateImportConfirmBar();
  }

  function updateImportConfirmBar() {
    const count = impState.checkedPaths.size;
    const hasBib = Array.from(impState.checkedPaths).some((p) => p.toLowerCase().endsWith(".bib"));
    if ($("impBibModeRow")) $("impBibModeRow").classList.toggle("hidden", !hasBib);
    if ($("impTargetBibWrap") && $("impBibModeSelect")) {
      $("impTargetBibWrap").classList.toggle("hidden", $("impBibModeSelect").value !== "merge");
    }
    if ($("btnImpConfirm")) {
      $("btnImpConfirm").disabled = count === 0;
      $("btnImpConfirm").textContent = count > 0 ? `导入选中文件 (${count})` : "导入选中文件";
    }
  }

  async function runImportFromSource() {
    if (!state.currentProject || !impState.selectedSource || impState.checkedPaths.size === 0) return;
    const btn = $("btnImpConfirm");
    const box = $("impResultBox");
    btn.disabled = true;
    btn.textContent = "正在导入…";
    if (box) box.classList.add("hidden");

    try {
      const res = await api(
        "POST",
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/import-from-source`,
        {
          source_kind: impState.selectedSource.source_kind,
          source_id: impState.selectedSource.source_id,
          file_paths: Array.from(impState.checkedPaths),
          bib_mode: $("impBibModeSelect") ? $("impBibModeSelect").value : "merge",
          target_bib: $("impTargetBibSelect") ? $("impTargetBibSelect").value : "",
        }
      );
      if (res.files) {
        state.files = res.files;
        renderFileList();
      }
      if (res.bib_info) {
        state.bibInfo = res.bib_info;
        if ($("bibLibCount")) $("bibLibCount").textContent = String((res.bib_info.entries || []).length);
      }
      if (state.currentFile.endsWith(".bib") && res.merged_bibs && res.merged_bibs.length) {
        await loadFile(state.currentFile);
      }
      if (box) {
        box.className = "test-result ok";
        box.textContent = `✅ ${res.message || "导入完成"}`;
        box.classList.remove("hidden");
      }
      impState.checkedPaths.clear();
      renderImportFilesList();
      showToast(`✅ ${res.message || "已导入所选文件"}`, 3600);
    } catch (err) {
      if (box) {
        box.className = "test-result err";
        box.textContent = `❌ 导入失败：${err.message}`;
        box.classList.remove("hidden");
      }
      showToast(`导入失败：${err.message}`, 4000);
    } finally {
      updateImportConfirmBar();
    }
  }

  function bindImportProjectFileUI() {
    if ($("btnImportFromProject")) {
      $("btnImportFromProject").addEventListener("click", (e) => {
        e.stopPropagation();
        openImportProjectFileModal();
      });
    }
    if ($("btnImpRefreshSources")) $("btnImpRefreshSources").addEventListener("click", loadImportSources);
    if ($("impSourceSearch")) $("impSourceSearch").addEventListener("input", renderImportSourcesList);
    document.querySelectorAll("#impFileFilterGroup .seg-btn").forEach((b) => {
      b.addEventListener("click", () => {
        impState.kindFilter = b.dataset.impkind || "all";
        document.querySelectorAll("#impFileFilterGroup .seg-btn").forEach((x) => {
          x.classList.toggle("active", x.dataset.impkind === impState.kindFilter);
        });
        renderImportFilesList();
      });
    });
    if ($("impBibModeSelect")) $("impBibModeSelect").addEventListener("change", updateImportConfirmBar);
    if ($("btnImpConfirm")) $("btnImpConfirm").addEventListener("click", runImportFromSource);
  }

  /* =========================================================================
   * Tab Activation Hook & Init
   * ========================================================================= */
  function onMathToolsTabShown(tab) {
    if (tab === "thmgraph") loadTheoremGraph();
    else if (tab === "tikzcd") renderTikzcdBuilder();
    else if (tab === "snippets") renderMathSnippetsList();
  }

  bindTheoremGraphUI();
  bindTikzcdUI();
  bindMathSnippetsUI();
  bindJournalConvertUI();
  bindImportProjectFileUI();
  updateBeamerToolbar();

  window.addEventListener("resize", () => {
    if (!$("mathTab-tikzcd")?.classList.contains("hidden")) {
      requestAnimationFrame(drawTikzcdOverlay);
    }
  });

  window.HachimitexV07 = {
    onMathToolsTabShown,
    loadTheoremGraph,
    tryHandleMathTab,
    isCursorInMathMode,
    updateBeamerToolbar,
    runBeamerFramePreview,
    openJournalConvertModal,
    openImportProjectFileModal,
  };
})();
