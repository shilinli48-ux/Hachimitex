/* Hachimitex — Zero-Dependency Offline Academic LaTeX & MathML Renderer
 * Converts inline ($...$, \(...\)) and display ($$...$$, \[...\], equation/align)
 * LaTeX math into native W3C MathML (supported natively by macOS WKWebView & Windows WebView2)
 * and formats academic prose macros (\textbf, \emph, \cite, \ref, \eqref) safely.
 */

(function () {
  "use strict";

  function escHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // Greek & academic math symbols -> Unicode
  const SYMBOLS = {
    // Lowercase Greek
    alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ϵ", varepsilon: "ε",
    zeta: "ζ", eta: "η", theta: "θ", vartheta: "ϑ", iota: "ι", kappa: "κ",
    lambda: "λ", mu: "μ", nu: "ν", xi: "ξ", pi: "π", varpi: "ϖ",
    rho: "ρ", varrho: "ϱ", sigma: "σ", varsigma: "ς", tau: "τ", upsilon: "υ",
    phi: "ϕ", varphi: "φ", chi: "χ", psi: "ψ", omega: "ω",
    // Uppercase Greek
    Gamma: "Γ", Delta: "Δ", Theta: "Θ", Lambda: "Λ", Xi: "Ξ", Pi: "Π",
    Sigma: "Σ", Upsilon: "Υ", Phi: "Φ", Psi: "Ψ", Omega: "Ω",
    // Binary & arithmetic operators
    pm: "±", mp: "∓", times: "×", div: "÷", cdot: "·", ast: "∗", star: "⋆",
    circ: "∘", bullet: "•", oplus: "⊕", ominus: "⊖", otimes: "⊗", oslash: "⊘", odot: "⊙",
    dagger: "†", ddagger: "‡", amalg: "⨿", cap: "∩", cup: "∪", uplus: "⊎",
    sqcap: "⊓", sqcup: "⊔", vee: "∨", lor: "∨", wedge: "∧", land: "∧",
    setminus: "∖", smallsetminus: "∖", wr: "≀", diamond: "⋄", triangleleft: "◁", triangleright: "▷",
    // Relations
    leq: "≤", le: "≤", geq: "≥", ge: "≥", neq: "≠", ne: "≠", equiv: "≡",
    approx: "≈", cong: "≅", sim: "∼", simeq: "≃", asymp: "≍", doteq: "≐",
    propto: "∝", ll: "≪", gg: "≫", prec: "≺", succ: "≻", preceq: "⪯", succeq: "⪰",
    in: "∈", notin: "∉", ni: "∋", subset: "⊂", supset: "⊃", subseteq: "⊆", supseteq: "⊇",
    nsubseteq: "⊈", nsupseteq: "⊉", sqsubset: "⊏", sqsupset: "⊐", sqsubseteq: "⊑", sqsupseteq: "⊒",
    mid: "∣", nmid: "∤", parallel: "∥", perp: "⊥", bot: "⊥", top: "⊤",
    vdash: "⊢", dashv: "⊣", models: "⊨", bowtie: "⋈", smile: "⌣", frown: "⌢",
    coloneqq: "≔", eqqcolon: "≕",
    // Arrows
    to: "→", rightarrow: "→", gets: "←", leftarrow: "←", leftrightarrow: "↔",
    Rightarrow: "⇒", Leftarrow: "⇐", Leftrightarrow: "⇔", implies: "⇒", iff: "⇔",
    mapsto: "↦", longmapsto: "⟼", longrightarrow: "⟶", longleftarrow: "⟵",
    longleftrightarrow: "⟷", Longrightarrow: "⟹", Longleftarrow: "⟸", Longleftrightarrow: "⟺",
    uparrow: "↑", downarrow: "↓", updownarrow: "↕", Uparrow: "⇑", Downarrow: "⇓",
    nearrow: "↗", searrow: "↘", swarrow: "↙", nwarrow: "↖", hookrightarrow: "↪", hookleftarrow: "↩",
    rightleftharpoons: "⇌", leadsto: "⇝",
    // Logic & sets & misc
    forall: "∀", exists: "∃", nexists: "∄", neg: "¬", lnot: "¬",
    emptyset: "∅", varnothing: "∅", infty: "∞", partial: "∂", nabla: "∇",
    ell: "ℓ", hbar: "ℏ", Re: "ℜ", Im: "ℑ", wp: "℘", aleph: "ℵ",
    angle: "∠", measuredangle: "∡", triangle: "△", square: "□", blacksquare: "■",
    lozenge: "◊", prime: "′", backprime: "‵", degree: "°", surd: "√",
    therefore: "∴", because: "∵", checkmark: "✓",
    // Dots
    dots: "…", ldots: "…", cdots: "⋯", vdots: "⋮", ddots: "⋱",
    // Delimiters as symbols
    langle: "⟨", rangle: "⟩", lfloor: "⌊", rfloor: "⌋", lceil: "⌈", rceil: "⌉",
    vert: "|", Vert: "‖", lvert: "|", rvert: "|", lVert: "‖", rVert: "‖",
    backslash: "\\", "{": "{", "}": "}", "|": "‖", "%": "%", "$": "$", "&": "&", "#": "#", "_": "_",
  };

  const BIG_OPS = {
    sum: "∑", prod: "∏", coprod: "∐",
    int: "∫", iint: "∬", iiint: "∭", oint: "∮",
    bigcup: "⋃", bigcap: "⋂", bigoplus: "⨁", bigotimes: "⨂",
    bigvee: "⋁", bigwedge: "⋀", bigsqcup: "⨆", bigodot: "⨀", biguplus: "⨄",
  };

  const LIMIT_FUNCS = new Set(["lim", "limsup", "liminf", "sup", "inf", "max", "min", "argmin", "argmax", "Pr", "det", "gcd"]);
  const NAMED_FUNCS = new Set([
    "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan",
    "sinh", "cosh", "tanh", "coth", "log", "ln", "lg", "exp", "arg", "deg",
    "dim", "hom", "ker", "mod", "bmod", "pmod", "tr", "rank", "diag", "span",
    "sgn", "sign", "var", "Var", "Cov", "softmax", "relu", "ReLU",
    ...LIMIT_FUNCS,
  ]);

  const ACCENTS = {
    hat: "^", widehat: "^", tilde: "~", widetilde: "~", bar: "¯", overline: "¯",
    vec: "→", dot: "˙", ddot: "¨", check: "ˇ", breve: "˘", acute: "´", grave: "`",
    overbrace: "⏞", overrightarrow: "→", overleftarrow: "←",
  };

  const UNDER_ACCENTS = {
    underline: "_", underbrace: "⏟",
  };

  const SPACES = {
    ",": "0.17em", ":": "0.22em", ";": "0.28em", "!": "-0.12em",
    " ": "0.25em", enspace: "0.5em", quad: "1em", qquad: "2em", thinspace: "0.17em",
  };

  const BLACKBOARD = {
    A: "𝔸", B: "𝔹", C: "ℂ", D: "𝔻", E: "𝔼", F: "𝔽", G: "𝔾", H: "ℍ", I: "𝕀",
    J: "𝕁", K: "𝕂", L: "𝕃", M: "𝕄", N: "ℕ", O: "𝕆", P: "ℙ", Q: "ℚ", R: "ℝ",
    S: "𝕊", T: "𝕋", U: "𝕌", V: "𝕍", W: "𝕎", X: "𝕏", Y: "𝕐", Z: "ℤ",
    "0": "𝟘", "1": "𝟙", "2": "𝟚",
  };

  const CALLIGRAPHIC = {
    A: "𝒜", B: "ℬ", C: "𝒞", D: "𝒟", E: "ℰ", F: "ℱ", G: "𝒢", H: "ℋ", I: "ℐ",
    J: "𝒥", K: "𝒦", L: "ℒ", M: "ℳ", N: "𝒩", O: "𝒪", P: "𝒫", Q: "𝒬", R: "ℛ",
    S: "𝒮", T: "𝒯", U: "𝒰", V: "𝒱", W: "𝒲", X: "𝒳", Y: "𝒴", Z: "𝒵",
  };

  const FRAKTUR = {
    A: "𝔄", B: "𝔅", C: "ℭ", D: "𝔇", E: "𝔈", F: "𝔉", G: "𝔊", H: "ℌ", I: "ℑ",
    J: "𝔍", K: "𝔎", L: "𝔏", M: "𝔐", N: "𝔑", O: "𝔒", P: "𝔓", Q: "𝔔", R: "ℜ",
    S: "𝔖", T: "𝔗", U: "𝔘", V: "𝔙", W: "𝔚", X: "𝔛", Y: "𝔜", Z: "ℨ",
  };

  const MATRIX_DELIMS = {
    matrix: ["", ""],
    smallmatrix: ["", ""],
    pmatrix: ["(", ")"],
    bmatrix: ["[", "]"],
    Bmatrix: ["{", "}"],
    vmatrix: ["|", "|"],
    Vmatrix: ["‖", "‖"],
    cases: ["{", ""],
    dcases: ["{", ""],
    rcases: ["", "}"],
    aligned: ["", ""],
    align: ["", ""],
    "align*": ["", ""],
    gathered: ["", ""],
    gather: ["", ""],
    "gather*": ["", ""],
    split: ["", ""],
    array: ["", ""],
    subarray: ["", ""],
  };

  const IGNORE_CMDS = new Set([
    "displaystyle", "textstyle", "scriptstyle", "scriptscriptstyle",
    "limits", "nolimits", "nonumber", "notag", "allowbreak", "mathstrut",
    "protect", "relax", "hfill", "centering", "noindent", "strut",
  ]);

  const SIZE_PREFIX_CMDS = new Set([
    "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr",
    "biggl", "biggr", "Biggl", "Biggr", "bigm", "Bigm", "biggm", "Biggm",
  ]);

  function mapStyledChars(text, mapTable) {
    return Array.from(text).map((ch) => mapTable[ch] || ch).join("");
  }

  function tokenizeMath(tex) {
    const tokens = [];
    let i = 0;
    const n = tex.length;
    while (i < n) {
      const ch = tex[i];
      if (ch === "%") {
        // Strip LaTeX comments inside display math
        while (i < n && tex[i] !== "\n") i++;
        continue;
      }
      if (/\s/.test(ch)) {
        i++;
        continue;
      }
      if (ch === "\\") {
        if (i + 1 < n) {
          const nxt = tex[i + 1];
          if (/[A-Za-z@]/.test(nxt)) {
            let j = i + 1;
            while (j < n && /[A-Za-z@*]/.test(tex[j])) j++;
            tokens.push({ type: "cmd", val: tex.slice(i + 1, j) });
            i = j;
            continue;
          }
          // Two-char control symbol like \\, \{, \}, \|, \,, \;, \ 
          tokens.push({ type: "cmd", val: nxt });
          i += 2;
          continue;
        }
        i++;
        continue;
      }
      if (ch === "{" || ch === "}" || ch === "^" || ch === "_" || ch === "&" || ch === "~") {
        tokens.push({ type: ch, val: ch });
        i++;
        continue;
      }
      if (/[0-9]/.test(ch)) {
        let j = i;
        while (j < n && /[0-9.]/.test(tex[j])) {
          if (tex[j] === "." && (j + 1 >= n || !/[0-9]/.test(tex[j + 1]))) break;
          j++;
        }
        tokens.push({ type: "num", val: tex.slice(i, j) });
        i = j;
        continue;
      }
      if (/[A-Za-z]/.test(ch)) {
        tokens.push({ type: "id", val: ch });
        i++;
        continue;
      }
      tokens.push({ type: "op", val: ch });
      i++;
    }
    return tokens;
  }

  function extractRawBraceText(tokens, posRef) {
    if (posRef.i >= tokens.length) return "";
    const tok = tokens[posRef.i];
    if (tok.type === "{") {
      posRef.i++;
      let depth = 1;
      const parts = [];
      while (posRef.i < tokens.length && depth > 0) {
        const t = tokens[posRef.i++];
        if (t.type === "{") {
          depth++;
          parts.push("{");
        } else if (t.type === "}") {
          depth--;
          if (depth > 0) parts.push("}");
        } else if (t.type === "cmd") {
          if (SYMBOLS[t.val]) parts.push(SYMBOLS[t.val]);
          else if (t.val === " ") parts.push(" ");
          else parts.push(t.val);
        } else {
          parts.push(t.val);
        }
      }
      return parts.join("");
    }
    posRef.i++;
    return tok.val;
  }

  function extractRawOptBracket(tokens, posRef) {
    if (posRef.i >= tokens.length) return null;
    if (tokens[posRef.i].type !== "op" || tokens[posRef.i].val !== "[") return null;
    posRef.i++;
    const sub = [];
    let depth = 0;
    while (posRef.i < tokens.length) {
      const t = tokens[posRef.i++];
      if (t.type === "{") depth++;
      else if (t.type === "}") depth = Math.max(0, depth - 1);
      else if (t.type === "op" && t.val === "]" && depth === 0) break;
      sub.push(t);
    }
    return sub;
  }

  function renderDelimiterChar(tok) {
    if (!tok) return "";
    if (tok.type === "op" && tok.val === ".") return "";
    if (tok.type === "cmd") {
      if (SYMBOLS[tok.val]) return SYMBOLS[tok.val];
      return tok.val;
    }
    return tok.val;
  }

  function parseMathTokens(tokens, posRef, stopOn, displayMode) {
    const items = [];
    while (posRef.i < tokens.length) {
      const tok = tokens[posRef.i];
      if (stopOn && stopOn(tok, tokens, posRef.i)) break;
      const node = parseScriptedAtom(tokens, posRef, displayMode);
      if (node !== null) items.push(node);
    }
    if (items.length === 0) return "<mrow></mrow>";
    if (items.length === 1) return items[0];
    return `<mrow>${items.join("")}</mrow>`;
  }

  function parseGroupOrAtom(tokens, posRef, displayMode) {
    if (posRef.i >= tokens.length) return "<mrow></mrow>";
    const tok = tokens[posRef.i];
    if (tok.type === "{") {
      posRef.i++;
      const inner = parseMathTokens(tokens, posRef, (t) => t.type === "}", displayMode);
      if (posRef.i < tokens.length && tokens[posRef.i].type === "}") posRef.i++;
      return inner;
    }
    return parseBaseAtom(tokens, posRef, displayMode) || "<mrow></mrow>";
  }

  function parseScriptedAtom(tokens, posRef, displayMode) {
    const startIdx = posRef.i;
    const tok = tokens[posRef.i];
    const isBigOp = tok.type === "cmd" && (Boolean(BIG_OPS[tok.val]) || LIMIT_FUNCS.has(tok.val));
    const base = parseBaseAtom(tokens, posRef, displayMode);
    if (base === null) return null;

    let sub = null;
    let sup = null;
    let forceLimits = false;
    let forceNoLimits = false;

    while (posRef.i < tokens.length) {
      const nxt = tokens[posRef.i];
      if (nxt.type === "cmd" && nxt.val === "limits") {
        forceLimits = true;
        posRef.i++;
      } else if (nxt.type === "cmd" && nxt.val === "nolimits") {
        forceNoLimits = true;
        posRef.i++;
      } else if (nxt.type === "_" && sub === null) {
        posRef.i++;
        sub = parseGroupOrAtom(tokens, posRef, false);
      } else if (nxt.type === "^" && sup === null) {
        posRef.i++;
        sup = parseGroupOrAtom(tokens, posRef, false);
      } else if (nxt.type === "op" && nxt.val === "'") {
        let primes = "";
        while (posRef.i < tokens.length && tokens[posRef.i].type === "op" && tokens[posRef.i].val === "'") {
          primes += "′";
          posRef.i++;
        }
        const primeEl = `<mo>${primes}</mo>`;
        sup = sup ? `<mrow>${sup}${primeEl}</mrow>` : primeEl;
      } else {
        break;
      }
    }

    if (sub === null && sup === null) return base;
    // Use under/over limits for display big operators or \limits
    const useUnderOver = (isBigOp && displayMode && !forceNoLimits) || forceLimits;
    if (sub !== null && sup !== null) {
      return useUnderOver
        ? `<munderover>${base}${sub}${sup}</munderover>`
        : `<msubsup>${base}${sub}${sup}</msubsup>`;
    }
    if (sub !== null) {
      return useUnderOver ? `<munder>${base}${sub}</munder>` : `<msub>${base}${sub}</msub>`;
    }
    return useUnderOver ? `<mover>${base}${sup}</mover>` : `<msup>${base}${sup}</msup>`;
  }

  function parseEnvironment(envName, tokens, posRef, displayMode) {
    // Skip optional alignment spec like {cc} or [t] for array/aligned
    if (envName === "array" || envName === "subarray") {
      extractRawOptBracket(tokens, posRef);
      if (posRef.i < tokens.length && tokens[posRef.i].type === "{") {
        extractRawBraceText(tokens, posRef);
      }
    }
    const rows = [];
    let currentRow = [];
    while (posRef.i < tokens.length) {
      const tok = tokens[posRef.i];
      if (tok.type === "cmd" && tok.val === "end") {
        posRef.i++;
        extractRawBraceText(tokens, posRef);
        break;
      }
      const cell = parseMathTokens(
        tokens,
        posRef,
        (t) => t.type === "&" || (t.type === "cmd" && (t.val === "\\" || t.val === "end")),
        displayMode
      );
      currentRow.push(`<mtd>${cell}</mtd>`);
      if (posRef.i < tokens.length) {
        const sep = tokens[posRef.i];
        if (sep.type === "&") {
          posRef.i++;
        } else if (sep.type === "cmd" && sep.val === "\\") {
          posRef.i++;
          // Optional spacing argument \\[4pt]
          extractRawOptBracket(tokens, posRef);
          rows.push(`<mtr>${currentRow.join("")}</mtr>`);
          currentRow = [];
        }
      }
    }
    if (currentRow.length > 0) {
      rows.push(`<mtr>${currentRow.join("")}</mtr>`);
    }
    const table = `<mtable>${rows.join("")}</mtable>`;
    const delims = MATRIX_DELIMS[envName] || ["", ""];
    if (delims[0] || delims[1]) {
      const l = delims[0] ? `<mo stretchy="true" fence="true">${escHtml(delims[0])}</mo>` : "";
      const r = delims[1] ? `<mo stretchy="true" fence="true">${escHtml(delims[1])}</mo>` : "";
      return `<mrow>${l}${table}${r}</mrow>`;
    }
    return table;
  }

  function parseBaseAtom(tokens, posRef, displayMode) {
    if (posRef.i >= tokens.length) return null;
    const tok = tokens[posRef.i++];

    if (tok.type === "{") {
      const inner = parseMathTokens(tokens, posRef, (t) => t.type === "}", displayMode);
      if (posRef.i < tokens.length && tokens[posRef.i].type === "}") posRef.i++;
      return inner;
    }
    if (tok.type === "}") return null;
    if (tok.type === "~") return `<mspace width="0.28em"/>`;
    if (tok.type === "&") return `<mspace width="0.6em"/>`;
    if (tok.type === "num") return `<mn>${escHtml(tok.val)}</mn>`;
    if (tok.type === "id") return `<mi>${escHtml(tok.val)}</mi>`;
    if (tok.type === "op") {
      const ch = tok.val === "-" ? "−" : tok.val;
      return `<mo>${escHtml(ch)}</mo>`;
    }
    if (tok.type === "^" || tok.type === "_") {
      // Stray script without base: attach to empty <mrow/>
      const arg = parseGroupOrAtom(tokens, posRef, false);
      return tok.type === "_" ? `<msub><mrow></mrow>${arg}</msub>` : `<msup><mrow></mrow>${arg}</msup>`;
    }

    // Command token
    const cmd = tok.val;

    if (IGNORE_CMDS.has(cmd)) return "";
    if (cmd === "label" || cmd === "tag" || cmd === "tag*" || cmd === "hspace" || cmd === "vspace" || cmd === "phantom" || cmd === "hphantom") {
      extractRawBraceText(tokens, posRef);
      return "";
    }
    if (SIZE_PREFIX_CMDS.has(cmd)) {
      if (posRef.i < tokens.length) {
        const d = renderDelimiterChar(tokens[posRef.i++]);
        return d ? `<mo stretchy="true">${escHtml(d)}</mo>` : "";
      }
      return "";
    }
    if (cmd === "left") {
      const openTok = posRef.i < tokens.length ? tokens[posRef.i++] : null;
      const openCh = renderDelimiterChar(openTok);
      const inner = parseMathTokens(tokens, posRef, (t) => t.type === "cmd" && t.val === "right", displayMode);
      let closeCh = "";
      if (posRef.i < tokens.length && tokens[posRef.i].type === "cmd" && tokens[posRef.i].val === "right") {
        posRef.i++;
        const closeTok = posRef.i < tokens.length ? tokens[posRef.i++] : null;
        closeCh = renderDelimiterChar(closeTok);
      }
      const l = openCh ? `<mo stretchy="true" fence="true">${escHtml(openCh)}</mo>` : "";
      const r = closeCh ? `<mo stretchy="true" fence="true">${escHtml(closeCh)}</mo>` : "";
      return `<mrow>${l}${inner}${r}</mrow>`;
    }
    if (cmd === "right") {
      if (posRef.i < tokens.length) posRef.i++;
      return "";
    }
    if (cmd === "begin") {
      const envName = extractRawBraceText(tokens, posRef).trim();
      return parseEnvironment(envName, tokens, posRef, displayMode);
    }
    if (cmd === "end") {
      extractRawBraceText(tokens, posRef);
      return "";
    }
    if (cmd === "\\") {
      extractRawOptBracket(tokens, posRef);
      return `<mspace linebreak="newline"/>`;
    }
    if (SPACES[cmd]) return `<mspace width="${SPACES[cmd]}"/>`;

    // Fractions & binomials
    if (cmd === "frac" || cmd === "dfrac" || cmd === "tfrac" || cmd === "cfrac") {
      const num = parseGroupOrAtom(tokens, posRef, cmd === "dfrac" || cmd === "cfrac");
      const den = parseGroupOrAtom(tokens, posRef, cmd === "dfrac" || cmd === "cfrac");
      return `<mfrac>${num}${den}</mfrac>`;
    }
    if (cmd === "binom" || cmd === "dbinom" || cmd === "tbinom") {
      const nArg = parseGroupOrAtom(tokens, posRef, false);
      const kArg = parseGroupOrAtom(tokens, posRef, false);
      return `<mrow><mo stretchy="true">(</mo><mfrac linethickness="0">${nArg}${kArg}</mfrac><mo stretchy="true">)</mo></mrow>`;
    }
    if (cmd === "overset" || cmd === "stackrel") {
      const top = parseGroupOrAtom(tokens, posRef, false);
      const base = parseGroupOrAtom(tokens, posRef, false);
      return `<mover>${base}${top}</mover>`;
    }
    if (cmd === "underset") {
      const bot = parseGroupOrAtom(tokens, posRef, false);
      const base = parseGroupOrAtom(tokens, posRef, false);
      return `<munder>${base}${bot}</munder>`;
    }
    if (cmd === "sqrt") {
      const opt = extractRawOptBracket(tokens, posRef);
      const body = parseGroupOrAtom(tokens, posRef, false);
      if (opt && opt.length > 0) {
        const idxRef = { i: 0 };
        const idxMml = parseMathTokens(opt, idxRef, null, false);
        return `<mroot>${body}${idxMml}</mroot>`;
      }
      return `<msqrt>${body}</msqrt>`;
    }

    // Accents
    if (ACCENTS[cmd]) {
      const body = parseGroupOrAtom(tokens, posRef, false);
      const stretch = cmd.startsWith("wide") || cmd === "overline" || cmd === "overbrace" || cmd.startsWith("over");
      return `<mover accent="true">${body}<mo${stretch ? ' stretchy="true"' : ""}>${escHtml(ACCENTS[cmd])}</mo></mover>`;
    }
    if (UNDER_ACCENTS[cmd]) {
      const body = parseGroupOrAtom(tokens, posRef, false);
      return `<munder>${body}<mo stretchy="true">${escHtml(UNDER_ACCENTS[cmd])}</mo></munder>`;
    }

    // Text & font styles
    if (cmd === "text" || cmd === "textrm" || cmd === "textup" || cmd === "mbox" || cmd === "hbox") {
      const txt = extractRawBraceText(tokens, posRef);
      return `<mtext>${escHtml(txt)}</mtext>`;
    }
    if (cmd === "textbf") {
      const txt = extractRawBraceText(tokens, posRef);
      return `<mtext mathvariant="bold">${escHtml(txt)}</mtext>`;
    }
    if (cmd === "textit" || cmd === "emph") {
      const txt = extractRawBraceText(tokens, posRef);
      return `<mtext mathvariant="italic">${escHtml(txt)}</mtext>`;
    }
    if (cmd === "texttt" || cmd === "mathtt") {
      const txt = extractRawBraceText(tokens, posRef);
      return `<mtext mathvariant="monospace">${escHtml(txt)}</mtext>`;
    }
    if (cmd === "operatorname" || cmd === "operatorname*") {
      const txt = extractRawBraceText(tokens, posRef);
      return `<mi mathvariant="normal">${escHtml(txt)}</mi>`;
    }
    if (cmd === "mathbb" || cmd === "Bbb") {
      const txt = extractRawBraceText(tokens, posRef);
      return `<mi mathvariant="normal">${escHtml(mapStyledChars(txt, BLACKBOARD))}</mi>`;
    }
    if (cmd === "mathcal" || cmd === "mathscr") {
      const txt = extractRawBraceText(tokens, posRef);
      return `<mi mathvariant="normal">${escHtml(mapStyledChars(txt, CALLIGRAPHIC))}</mi>`;
    }
    if (cmd === "mathfrak") {
      const txt = extractRawBraceText(tokens, posRef);
      return `<mi mathvariant="normal">${escHtml(mapStyledChars(txt, FRAKTUR))}</mi>`;
    }
    if (cmd === "mathbf" || cmd === "boldsymbol" || cmd === "bm" || cmd === "bf") {
      const inner = parseGroupOrAtom(tokens, posRef, false);
      return `<mstyle mathvariant="bold">${inner}</mstyle>`;
    }
    if (cmd === "mathrm" || cmd === "rm") {
      const inner = parseGroupOrAtom(tokens, posRef, false);
      return `<mstyle mathvariant="normal">${inner}</mstyle>`;
    }
    if (cmd === "mathsf" || cmd === "sf") {
      const inner = parseGroupOrAtom(tokens, posRef, false);
      return `<mstyle mathvariant="sans-serif">${inner}</mstyle>`;
    }
    if (cmd === "mathit") {
      const inner = parseGroupOrAtom(tokens, posRef, false);
      return `<mstyle mathvariant="italic">${inner}</mstyle>`;
    }
    if (cmd === "color" || cmd === "textcolor") {
      const colorName = extractRawBraceText(tokens, posRef);
      if (cmd === "textcolor") {
        const inner = parseGroupOrAtom(tokens, posRef, displayMode);
        return `<mstyle mathcolor="${escHtml(colorName)}">${inner}</mstyle>`;
      }
      return "";
    }
    if (cmd === "not") {
      if (posRef.i < tokens.length) {
        const nxt = tokens[posRef.i];
        if (nxt.type === "cmd" && nxt.val === "in") { posRef.i++; return "<mo>∉</mo>"; }
        if (nxt.type === "op" && nxt.val === "=") { posRef.i++; return "<mo>≠</mo>"; }
        if (nxt.type === "cmd" && nxt.val === "equiv") { posRef.i++; return "<mo>≢</mo>"; }
        if (nxt.type === "cmd" && nxt.val === "subset") { posRef.i++; return "<mo>⊄</mo>"; }
      }
      return "<mo>¬</mo>";
    }

    // Big operators
    if (BIG_OPS[cmd]) {
      return `<mo largeop="true" movablelimits="true">${BIG_OPS[cmd]}</mo>`;
    }
    // Named functions (lim, argmin, sin, log...)
    if (NAMED_FUNCS.has(cmd)) {
      const label = cmd === "argmin" ? "arg min" : cmd === "argmax" ? "arg max" : cmd === "limsup" ? "lim sup" : cmd === "liminf" ? "lim inf" : cmd;
      return `<mo form="prefix" movablelimits="true">${escHtml(label)}</mo>`;
    }
    // Symbols
    if (SYMBOLS[cmd]) {
      const sym = SYMBOLS[cmd];
      const isGreek = /^[α-ωϵεϑϖϱςϕΓ-Ωℓℏℜℑ℘ℵ]$/.test(sym);
      return isGreek ? `<mi>${escHtml(sym)}</mi>` : `<mo>${escHtml(sym)}</mo>`;
    }

    // Fallback: display unknown command cleanly as upright identifier
    return `<mi mathvariant="normal">${escHtml(cmd)}</mi>`;
  }

  function texMathToMathML(rawMath, displayMode) {
    let cleaned = String(rawMath || "").trim();
    // Strip outer equation/align environment if present
    const envMatch = cleaned.match(/^\\begin\{(equation\*?|align\*?|gather\*?|multline\*?)\}([\s\S]*?)\\end\{\1\}$/);
    let innerEnv = null;
    if (envMatch) {
      innerEnv = envMatch[1];
      cleaned = envMatch[2].trim();
    }
    const tokens = tokenizeMath(cleaned);
    const posRef = { i: 0 };
    let bodyMml;
    if (innerEnv && (innerEnv.startsWith("align") || innerEnv.startsWith("gather") || innerEnv.startsWith("multline"))) {
      bodyMml = parseEnvironment(innerEnv, tokens, posRef, true);
    } else {
      bodyMml = parseMathTokens(tokens, posRef, null, Boolean(displayMode));
    }
    const disp = displayMode ? "block" : "inline";
    return `<math xmlns="http://www.w3.org/1998/Math/MathML" display="${disp}">${bodyMml}</math>`;
  }

  // Format non-math academic prose (citations, refs, bold/italic, escaped chars) safely
  function renderPlainProse(text) {
    let out = "";
    let i = 0;
    const n = text.length;

    function readBalancedArg(startIdx) {
      if (startIdx >= n || text[startIdx] !== "{") return null;
      let depth = 0;
      let j = startIdx;
      while (j < n) {
        if (text[j] === "\\" && j + 1 < n) {
          j += 2;
          continue;
        }
        if (text[j] === "{") depth++;
        else if (text[j] === "}") {
          depth--;
          if (depth === 0) return { content: text.slice(startIdx + 1, j), nextIdx: j + 1 };
        }
        j++;
      }
      return null;
    }

    function skipOptArgs(startIdx) {
      let j = startIdx;
      while (j < n && text[j] === "[") {
        let end = text.indexOf("]", j + 1);
        if (end === -1) break;
        j = end + 1;
      }
      return j;
    }

    while (i < n) {
      const ch = text[i];
      if (ch === "~") {
        out += "&nbsp;";
        i++;
        continue;
      }
      if (ch === "\\" && i + 1 < n) {
        const nxt = text[i + 1];
        // Escaped single symbols
        if ("$%&_#{}".includes(nxt)) {
          out += escHtml(nxt);
          i += 2;
          continue;
        }
        if (nxt === "\\") {
          out += "<br/>";
          i += 2;
          if (i < n && text[i] === "[") {
            const eb = text.indexOf("]", i + 1);
            if (eb !== -1) i = eb + 1;
          }
          continue;
        }
        if (/[A-Za-z]/.test(nxt)) {
          let j = i + 1;
          while (j < n && /[A-Za-z*]/.test(text[j])) j++;
          const cmd = text.slice(i + 1, j);

          if (cmd === "LaTeX" || cmd === "TeX" || cmd === "BibTeX") {
            out += cmd;
            i = j;
            continue;
          }
          if (cmd === "par" || cmd === "newline" || cmd === "linebreak") {
            out += "<br/>";
            i = j;
            continue;
          }
          if (cmd === "noindent" || cmd === "centering") {
            i = j;
            continue;
          }
          if (cmd === "textbf" || cmd === "textit" || cmd === "emph" || cmd === "texttt" || cmd === "underline" || cmd === "textsc" || cmd === "textrm") {
            const arg = readBalancedArg(j);
            if (arg) {
              const inner = renderLatexProse(arg.content);
              if (cmd === "textbf") out += `<strong>${inner}</strong>`;
              else if (cmd === "textit" || cmd === "emph") out += `<em>${inner}</em>`;
              else if (cmd === "texttt") out += `<code class="tex-inline-code">${escHtml(arg.content)}</code>`;
              else if (cmd === "underline") out += `<u>${inner}</u>`;
              else if (cmd === "textsc") out += `<span class="tex-sc">${inner}</span>`;
              else out += inner;
              i = arg.nextIdx;
              continue;
            }
          }
          if (cmd === "IEEEPARstart") {
            const a1 = readBalancedArg(j);
            if (a1) {
              const a2 = readBalancedArg(a1.nextIdx);
              if (a2) {
                out += `<strong>${escHtml(a1.content)}</strong>${escHtml(a2.content)}`;
                i = a2.nextIdx;
                continue;
              }
            }
          }
          if (cmd === "href") {
            const a1 = readBalancedArg(j);
            if (a1) {
              const a2 = readBalancedArg(a1.nextIdx);
              if (a2) {
                out += `<span class="tex-link-text">${renderLatexProse(a2.content)}</span>`;
                i = a2.nextIdx;
                continue;
              }
            }
          }
          if (/^cite[a-zA-Z]*$/.test(cmd)) {
            const afterOpt = skipOptArgs(j);
            const arg = readBalancedArg(afterOpt);
            if (arg) {
              out += `<span class="tex-chip tex-chip-cite">[${escHtml(arg.content.trim())}]</span>`;
              i = arg.nextIdx;
              continue;
            }
          }
          if (cmd === "eqref" || cmd === "ref" || cmd === "cref" || cmd === "Cref" || cmd === "autoref" || cmd === "pageref") {
            const arg = readBalancedArg(j);
            if (arg) {
              const txt = cmd === "eqref" ? `(${arg.content.trim()})` : arg.content.trim();
              out += `<span class="tex-chip tex-chip-ref">${escHtml(txt)}</span>`;
              i = arg.nextIdx;
              continue;
            }
          }
          if (cmd === "label") {
            const arg = readBalancedArg(j);
            if (arg) {
              i = arg.nextIdx;
              continue;
            }
          }
          if (cmd === "url") {
            const arg = readBalancedArg(j);
            if (arg) {
              out += `<code class="tex-inline-code">${escHtml(arg.content)}</code>`;
              i = arg.nextIdx;
              continue;
            }
          }
          if (cmd === "footnote") {
            const arg = readBalancedArg(j);
            if (arg) {
              out += `<span class="tex-footnote">（注：${renderLatexProse(arg.content)}）</span>`;
              i = arg.nextIdx;
              continue;
            }
          }
        }
      }
      if (text.startsWith("---", i)) { out += "—"; i += 3; continue; }
      if (text.startsWith("--", i)) { out += "–"; i += 2; continue; }
      if (text.startsWith("``", i)) { out += "“"; i += 2; continue; }
      if (text.startsWith("''", i)) { out += "”"; i += 2; continue; }

      out += escHtml(ch);
      i++;
    }
    return out;
  }

  // Master regex matching display & inline LaTeX math segments
  const MATH_SEGMENT_RE =
    /(\\begin\{(?:equation\*?|align\*?|gather\*?|multline\*?)\}[\s\S]*?\\end\{(?:equation\*?|align\*?|gather\*?|multline\*?)\}|\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|(?<!\\)\$(?!\$)(?:\\.|[^$\\\n])+?(?<!\\)\$)/g;

  function renderLatexProse(text) {
    const src = String(text || "");
    if (!src) return "";
    let out = "";
    let lastIdx = 0;
    MATH_SEGMENT_RE.lastIndex = 0;
    let m;
    while ((m = MATH_SEGMENT_RE.exec(src)) !== null) {
      if (m.index > lastIdx) {
        out += renderPlainProse(src.slice(lastIdx, m.index));
      }
      const seg = m[0];
      let isDisplay = false;
      let inner = seg;
      if (seg.startsWith("$$") && seg.endsWith("$$")) {
        isDisplay = true;
        inner = seg.slice(2, -2);
      } else if (seg.startsWith("\\[") && seg.endsWith("\\]")) {
        isDisplay = true;
        inner = seg.slice(2, -2);
      } else if (seg.startsWith("\\begin{")) {
        isDisplay = true;
        inner = seg;
      } else if (seg.startsWith("\\(") && seg.endsWith("\\)")) {
        isDisplay = false;
        inner = seg.slice(2, -2);
      } else if (seg.startsWith("$") && seg.endsWith("$")) {
        isDisplay = false;
        inner = seg.slice(1, -1);
      }
      try {
        const mml = texMathToMathML(inner, isDisplay);
        if (isDisplay) {
          out += `<div class="tex-math-display">${mml}</div>`;
        } else {
          out += `<span class="tex-math-inline">${mml}</span>`;
        }
      } catch (_) {
        out += `<code class="tex-inline-code">${escHtml(seg)}</code>`;
      }
      lastIdx = m.index + seg.length;
    }
    if (lastIdx < src.length) {
      out += renderPlainProse(src.slice(lastIdx));
    }
    return out;
  }

  window.HachimitexMath = {
    texMathToMathML,
    renderLatexProse,
  };
})();
