"""Real-time LaTeX Syntax & Format Linter with One-Click Auto-Fixes."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Optional, Set

from .bilingual import extract_document_outline
from .packages import PackageAnalysis, analyze_packages, format_usepackage_line
from .parser import DocumentAST, MATH_ENVS, parse_latex


@dataclass
class QuickFix:
    title: str
    start: int
    end: int
    replacement: str


@dataclass
class Diagnostic:
    id: str
    severity: str  # 'error', 'warning', 'info'
    code: str
    message: str
    line: int
    col: int
    end_line: int
    end_col: int
    suggestion: str = ""
    fix: Optional[QuickFix] = None

    def to_dict(self) -> Dict[str, object]:
        d = asdict(self)
        return d


_FULLWIDTH_IN_MATH: Dict[str, str] = {
    "，": ",",
    "。": ".",
    "（": "(",
    "）": ")",
    "；": ";",
    "：": ":",
    "＝": "=",
    "＋": "+",
    "－": "-",
    "＜": "<",
    "＞": ">",
}
_FULLWIDTH_MATH_RE = re.compile("[" + "".join(re.escape(k) for k in _FULLWIDTH_IN_MATH) + "]")
_BIB_KEY_RE = re.compile(r"@\w+\s*\{\s*([^,\s]+)\s*,")
_STRAIGHT_QUOTE_RE = re.compile(r'(?<!\\)"([^"\n]{1,80})"')


def _extract_bib_keys(project_dir: Optional[Path], bib_files: List[str]) -> Set[str]:
    keys: Set[str] = set()
    if not project_dir or not project_dir.exists():
        return keys
    candidates: List[Path] = []
    for bf in bib_files:
        p = project_dir / (bf if bf.endswith(".bib") else f"{bf}.bib")
        if p.exists():
            candidates.append(p)
    if not candidates:
        candidates = list(project_dir.glob("*.bib"))
    for p in candidates:
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
            for m in _BIB_KEY_RE.finditer(text):
                keys.add(m.group(1).strip())
        except OSError:
            pass
    return keys


def _count_tabular_columns(col_spec: str) -> Optional[int]:
    """Estimate column count from LaTeX tabular column spec like 'l c c' or '|p{3cm}|r|l|'."""
    if not col_spec:
        return None
    # Strip @{...}, !{...}, >{...}, <{...}, *{N}{...}
    s = col_spec
    # Expand simple *{n}{spec}
    def _expand_star(m: re.Match) -> str:
        try:
            cnt = int(m.group(1))
            return m.group(2) * min(cnt, 30)
        except ValueError:
            return m.group(2)

    s = re.sub(r"\*\{(\d+)\}\{([^{}]*)\}", _expand_star, s)
    # Remove @{...}, >{...}, <{...}, !{...}
    s = re.sub(r"[@><!]\{[^{}]*\}", "", s)
    # Remove p{...}, m{...}, b{...} width arguments while keeping column letter
    s = re.sub(r"([pmb])\{[^{}]*\}", r"\1", s)
    cols = sum(1 for ch in s if ch in "lcrpmbXSY")
    return cols if cols > 0 else None


def lint_latex(
    source: str,
    ast: Optional[DocumentAST] = None,
    pkg_analysis: Optional[PackageAnalysis] = None,
    project_dir: Optional[Path] = None,
) -> Dict[str, object]:
    """Run all syntax, package, reference, and formatting diagnostics."""
    if ast is None:
        ast = parse_latex(source)
    if pkg_analysis is None:
        pkg_analysis = analyze_packages(ast)

    diags: List[Diagnostic] = []
    idx = 0

    def add(
        severity: str,
        code: str,
        message: str,
        line: int,
        col: int,
        end_line: Optional[int] = None,
        end_col: Optional[int] = None,
        suggestion: str = "",
        fix: Optional[QuickFix] = None,
    ) -> None:
        nonlocal idx
        idx += 1
        diags.append(
            Diagnostic(
                id=f"d{idx}",
                severity=severity,
                code=code,
                message=message,
                line=line,
                col=col,
                end_line=end_line or line,
                end_col=end_col or (col + 1),
                suggestion=suggestion,
                fix=fix,
            )
        )

    # 1. Structural errors from parser (braces, envs, unclosed math)
    for err in ast.structural_errors:
        fix = None
        suggestion = ""
        if err.code == "SYN001" and err.extra.get("kind") == "extra_rbrace":
            suggestion = "删除多余的 `}`，或检查前文是否遗漏 `{`"
            fix = QuickFix("删除多余的 `}`", err.start, err.end, "")
        elif err.code == "SYN002" and "insert_at" in err.extra and err.extra.get("env"):
            env_name = err.extra["env"]
            ins = int(err.extra["insert_at"])
            suggestion = f"补充缺失的 `\\end{{{env_name}}}`"
            fix = QuickFix(f"插入 \\end{{{env_name}}}", ins, ins, f"\n\\end{{{env_name}}}\n")
        elif err.code == "SYN002" and err.extra.get("expected"):
            expected = err.extra["expected"]
            suggestion = f"将 `\\end{{{err.extra.get('env')}}}` 修改为 `\\end{{{expected}}}`"
            fix = QuickFix(f"改为 \\end{{{expected}}}", err.start, err.end, f"\\end{{{expected}}}")
        elif err.code == "SYN003":
            suggestion = "在数学公式结束处补齐对应的定界符"
        add("error", err.code, err.message, err.line, err.col, suggestion=suggestion, fix=fix)

    # 2. Document skeleton check
    if ast.documentclass is None:
        add(
            "error",
            "FMT006",
            "缺少 `\\documentclass{...}` 声明，TeX 引擎无法编译",
            1,
            1,
            suggestion="在文件顶部添加文档类（如 \\documentclass{article} 或 \\documentclass[conference]{IEEEtran}）",
            fix=QuickFix("添加 \\documentclass{article}", 0, 0, "\\documentclass{article}\n"),
        )
    if ast.body_start is None:
        add(
            "error",
            "FMT006",
            "缺少 `\\begin{document}` 正文入口",
            1,
            1,
            suggestion="在导言区之后添加 \\begin{document} ... \\end{document}",
        )

    # 3. Missing packages (one-click injectable!)
    insert_pos = ast.preamble_end if ast.preamble_end is not None else (
        int(ast.documentclass["end"]) if ast.documentclass else 0
    )
    ins_line = ast.line_index.offset_to_line_col(insert_pos)[0]
    for mp in pkg_analysis.missing:
        stmt = format_usepackage_line(mp.package, mp.options)
        prefix = "" if (insert_pos == 0 or source[insert_pos - 1] == "\n") else "\n"
        add(
            "warning",
            "PKG001",
            f"缺少宏包 `{mp.package}`（{mp.description}）：{mp.reason}",
            ins_line,
            1,
            suggestion=f"点击一键添加 `{stmt}`，或开启编译时自动注入宏包",
            fix=QuickFix(f"添加 {stmt}", insert_pos, insert_pos, f"{prefix}{stmt}\n"),
        )

    # 4. Package order / duplicate conflicts
    for conflict in pkg_analysis.conflicts:
        add("warning", conflict.code, conflict.message, conflict.line, 1, suggestion=conflict.suggestion)

    # 5. Math-specific checks: fullwidth punctuation & blank lines in display math
    for m in ast.math_spans:
        if not m.closed:
            continue
        # 5a. Fullwidth Chinese punctuation inside math mode
        fw_matches = list(_FULLWIDTH_MATH_RE.finditer(m.content))
        if fw_matches:
            # Skip matches inside \text{...}
            content_offset = m.start + (2 if m.kind in {"display_dollar", "display_bracket", "inline_paren"} else 1)
            if m.kind == "env":
                # Find \begin{...} end
                b_end = source.find("}", m.start)
                content_offset = b_end + 1 if b_end != -1 else m.start
            for fm in fw_matches:
                # Ignore if inside \text{...} or \mbox{...}
                before = m.content[: fm.start()]
                if re.search(r"\\(?:text|mbox|textrm|textbf)\{[^{}]*$", before):
                    continue
                ch = fm.group(0)
                repl = _FULLWIDTH_IN_MATH[ch]
                abs_pos = content_offset + fm.start()
                ln, col = ast.line_index.offset_to_line_col(abs_pos)
                add(
                    "error",
                    "FMT001",
                    f"数学公式中误用了全角中文符号 `{ch}`（极易导致编译报错或排版错位）",
                    ln,
                    col,
                    suggestion=f"替换为半角数学符号 `{repl}`",
                    fix=QuickFix(f"替换为 `{repl}`", abs_pos, abs_pos + 1, repl),
                )

        # 5b. Blank lines inside math environments
        if m.kind == "env":
            blank_match = re.search(r"\n[ \t]*\n", m.content)
            if blank_match:
                abs_pos = source.find(m.content, m.start)
                if abs_pos != -1:
                    b_start = abs_pos + blank_match.start()
                    b_end = abs_pos + blank_match.end()
                    ln, col = ast.line_index.offset_to_line_col(b_start + 1)
                    add(
                        "error",
                        "SYN004",
                        "数学环境中不允许出现空行（会导致 TeX 报 `Missing $ inserted`）",
                        ln,
                        col,
                        suggestion="删除公式环境中的多余空行",
                        fix=QuickFix("删除公式内空行", b_start, b_end, "\n"),
                    )

    # 6. Tabular column count mismatch
    for env in ast.environments:
        if env.name in {"tabular", "tabularx", "array"} and env.closed and env.arg:
            expected_cols = _count_tabular_columns(env.arg)
            if expected_cols:
                body = source[env.begin_end : env.end_start]
                # Split rows on \\ (ignoring comments)
                offset_cursor = env.begin_end
                for row in re.split(r"\\\\(?:\[[^\]]*\])?", body):
                    clean_row = re.sub(r"(?<!\\)%[^\n]*", "", row)
                    # Ignore rows with \multicolumn or pure rules (\toprule, \hline)
                    if "\\multicolumn" in clean_row:
                        offset_cursor += len(row) + 2
                        continue
                    amps = len(re.findall(r"(?<!\\)&", clean_row))
                    if amps >= expected_cols:
                        ln, col = ast.line_index.offset_to_line_col(offset_cursor)
                        add(
                            "error",
                            "FMT002",
                            f"表格列数超限：定义了 {expected_cols} 列（`{{{env.arg}}}`），但该行出现了 {amps + 1} 列（{amps} 个 `&`）",
                            ln,
                            col,
                            suggestion="检查是否多写了 `&` 或漏写了行尾换行符 `\\\\`",
                        )
                        break
                    offset_cursor += len(row) + 2

    # 7. Undefined \ref / \eqref / \cref
    for cmd_name, target, start, end, ln, col in ast.refs:
        if target not in ast.labels:
            add(
                "warning",
                "FMT003",
                f"未找到交叉引用目标 `\\label{{{target}}}`（编译后将显示为 `??`）",
                ln,
                col,
                suggestion=f"检查 `{target}` 拼写是否正确，或在对应章节/公式/图表添加 \\label{{{target}}}",
            )

    # 8. Undefined \cite (only if .bib files exist in project or bibliography declared)
    if ast.cites and (ast.bib_files or (project_dir and list(project_dir.glob("*.bib")))):
        bib_keys = _extract_bib_keys(project_dir, ast.bib_files)
        if bib_keys:
            for cmd_name, keys, start, end, ln, col in ast.cites:
                for key in keys:
                    if key not in bib_keys:
                        add(
                            "warning",
                            "FMT004",
                            f"参考文献 `.bib` 中未找到引用条目 `{key}`",
                            ln,
                            col,
                            suggestion="检查 BibTeX key 拼写，或在 `.bib` 文件中补充该文献",
                        )

    # 9. Straight quotes "..." in prose (info-level style hint)
    body_start = ast.body_start or 0
    body_end = ast.body_end or len(source)
    for tok in ast.tokens:
        if tok.kind == "TEXT" and tok.start >= body_start and tok.end <= body_end:
            for qm in _STRAIGHT_QUOTE_RE.finditer(tok.value):
                abs_s = tok.start + qm.start()
                abs_e = tok.start + qm.end()
                ln, col = ast.line_index.offset_to_line_col(abs_s)
                inner = qm.group(1)
                add(
                    "info",
                    "FMT005",
                    f"LaTeX 正文中建议使用排版引号 `` ``{inner}'' `` 而非直引号 `\"{inner}\"`",
                    ln,
                    col,
                    suggestion="替换为规范的 LaTeX 引号",
                    fix=QuickFix("转换为规范 LaTeX 引号", abs_s, abs_e, f"``{inner}''"),
                )
                break  # limit noise per text chunk

    # Sort by severity then line
    sev_rank = {"error": 0, "warning": 1, "info": 2}
    diags.sort(key=lambda d: (sev_rank.get(d.severity, 9), d.line, d.col))

    return {
        "diagnostics": [d.to_dict() for d in diags],
        "summary": {
            "errors": sum(1 for d in diags if d.severity == "error"),
            "warnings": sum(1 for d in diags if d.severity == "warning"),
            "infos": sum(1 for d in diags if d.severity == "info"),
        },
        "packages": {
            "declared": pkg_analysis.declared,
            "missing": [asdict(m) for m in pkg_analysis.missing],
            "conflicts": [asdict(c) for c in pkg_analysis.conflicts],
            "recommended_engine": pkg_analysis.recommended_engine,
        },
        "stats": {
            "documentclass": ast.documentclass["name"] if ast.documentclass else None,
            "has_cjk": ast.has_cjk,
            "labels": sorted(ast.labels.keys()),
            "math_count": len(ast.math_spans),
            "env_count": len(ast.environments),
        },
        "outline": extract_document_outline(source, ast),
    }
