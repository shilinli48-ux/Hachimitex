"""Error-tolerant LaTeX Lexer and AST Parser.

Designed specifically for IDE diagnostics, auto-package resolution, and
AST-protected bilingual translation without choking on incomplete documents.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

VERBATIM_ENVS: Set[str] = {
    "verbatim",
    "verbatim*",
    "Verbatim",
    "lstlisting",
    "minted",
    "comment",
    "filecontents",
    "filecontents*",
}

MATH_ENVS: Set[str] = {
    "equation",
    "equation*",
    "align",
    "align*",
    "gather",
    "gather*",
    "multline",
    "multline*",
    "flalign",
    "flalign*",
    "alignat",
    "alignat*",
    "eqnarray",
    "eqnarray*",
    "IEEEeqnarray",
    "IEEEeqnarray*",
    "math",
    "displaymath",
}


class LineIndex:
    """Fast O(log N) offset -> (1-based line, 1-based col) lookup."""

    def __init__(self, text: str) -> None:
        self.line_starts: List[int] = [0]
        for idx, ch in enumerate(text):
            if ch == "\n":
                self.line_starts.append(idx + 1)
        self.length = len(text)

    def offset_to_line_col(self, offset: int) -> Tuple[int, int]:
        clamped = max(0, min(offset, self.length))
        line_idx = bisect.bisect_right(self.line_starts, clamped) - 1
        col = clamped - self.line_starts[line_idx] + 1
        return line_idx + 1, col


@dataclass
class Token:
    kind: str  # COMMAND, LBRACE, RBRACE, LBRACKET, RBRACKET, COMMENT, MATH, TEXT, NEWLINE, VERBATIM
    value: str
    start: int
    end: int
    line: int
    col: int


@dataclass
class PackageUse:
    name: str
    options: str
    start: int
    end: int
    line: int
    col: int


@dataclass
class CommandNode:
    name: str  # without leading backslash, e.g. 'section', 'toprule'
    opt_args: List[str]
    args: List[str]
    arg_spans: List[Tuple[int, int]]  # inner content spans for each {...}
    start: int
    end: int
    line: int
    col: int


@dataclass
class EnvNode:
    name: str
    opt_arg: str
    arg: str
    begin_start: int
    begin_end: int
    end_start: int
    end_end: int
    line: int
    col: int
    end_line: int
    closed: bool = True


@dataclass
class MathNode:
    kind: str  # 'inline_dollar', 'display_dollar', 'inline_paren', 'display_bracket', 'env'
    content: str
    start: int
    end: int
    line: int
    col: int
    closed: bool = True


@dataclass
class StructuralError:
    code: str
    message: str
    start: int
    end: int
    line: int
    col: int
    extra: Dict[str, str] = field(default_factory=dict)


@dataclass
class DocumentAST:
    source: str
    line_index: LineIndex
    tokens: List[Token] = field(default_factory=list)
    documentclass: Optional[Dict[str, object]] = None
    packages: List[PackageUse] = field(default_factory=list)
    preamble_end: Optional[int] = None
    body_start: Optional[int] = None
    body_end: Optional[int] = None
    commands: List[CommandNode] = field(default_factory=list)
    environments: List[EnvNode] = field(default_factory=list)
    math_spans: List[MathNode] = field(default_factory=list)
    labels: Dict[str, Tuple[int, int]] = field(default_factory=dict)
    refs: List[Tuple[str, str, int, int, int, int]] = field(default_factory=list)
    cites: List[Tuple[str, List[str], int, int, int, int]] = field(default_factory=list)
    bib_files: List[str] = field(default_factory=list)
    has_cjk: bool = False
    structural_errors: List[StructuralError] = field(default_factory=list)

    @property
    def package_names(self) -> Set[str]:
        return {p.name for p in self.packages}

    @property
    def command_names(self) -> Set[str]:
        return {c.name for c in self.commands}

    @property
    def env_names(self) -> Set[str]:
        return {e.name for e in self.environments}


_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")
_CMD_CHARS_RE = re.compile(r"[A-Za-z@]+")


def _skip_ws_and_comments(text: str, pos: int) -> int:
    n = len(text)
    while pos < n:
        ch = text[pos]
        if ch in " \t\r\n":
            pos += 1
        elif ch == "%":
            nl = text.find("\n", pos)
            pos = n if nl == -1 else nl + 1
        else:
            break
    return pos


def _read_balanced(text: str, pos: int, open_ch: str, close_ch: str) -> Tuple[Optional[str], int, int, int]:
    """Read a balanced delimited group starting at pos.
    Returns (inner_content or None, inner_start, inner_end, next_pos).
    """
    n = len(text)
    if pos >= n or text[pos] != open_ch:
        return None, pos, pos, pos
    depth = 1
    i = pos + 1
    inner_start = i
    while i < n and depth > 0:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "%":
            nl = text.find("\n", i)
            i = n if nl == -1 else nl + 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[inner_start:i], inner_start, i, i + 1
        i += 1
    return None, inner_start, n, n


def strip_comments_preserving_offsets(text: str) -> str:
    """Replace comment text (after unescaped %) with spaces to keep offsets aligned."""
    out = list(text)
    n = len(text)
    i = 0
    while i < n:
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "%":
            while i < n and text[i] != "\n":
                out[i] = " "
                i += 1
            continue
        i += 1
    return "".join(out)


def parse_latex(source: str) -> DocumentAST:
    """Parse LaTeX source into an error-tolerant DocumentAST."""
    line_index = LineIndex(source)
    ast = DocumentAST(source=source, line_index=line_index)
    n = len(source)

    # Detect CJK outside comments
    non_comment = strip_comments_preserving_offsets(source)
    ast.has_cjk = bool(_CJK_RE.search(non_comment))

    # Track structural stacks during single-pass scan
    brace_stack: List[Tuple[int, int, int]] = []  # (offset, line, col)
    env_stack: List[Tuple[str, str, str, int, int, int, int]] = []
    # (name, opt_arg, arg, begin_start, begin_end, line, col)

    i = 0
    in_preamble = True

    while i < n:
        ch = source[i]

        # 1. Comment
        if ch == "%":
            start = i
            nl = source.find("\n", i)
            end = n if nl == -1 else nl
            ln, col = line_index.offset_to_line_col(start)
            ast.tokens.append(Token("COMMENT", source[start:end], start, end, ln, col))
            i = end
            continue

        # 2. Inline or display $ / $$ math
        if ch == "$":
            start = i
            ln, col = line_index.offset_to_line_col(start)
            if i + 1 < n and source[i + 1] == "$":
                # Display math $$ ... $$
                j = i + 2
                closed = False
                while j < n:
                    if source[j] == "\\":
                        j += 2
                        continue
                    if source[j] == "%":
                        nl = source.find("\n", j)
                        j = n if nl == -1 else nl + 1
                        continue
                    if source[j] == "$" and j + 1 < n and source[j + 1] == "$":
                        closed = True
                        end = j + 2
                        content = source[i + 2 : j]
                        ast.math_spans.append(
                            MathNode("display_dollar", content, start, end, ln, col, True)
                        )
                        ast.tokens.append(Token("MATH", source[start:end], start, end, ln, col))
                        # Still scan commands inside math for package detection
                        _scan_commands_in_slice(source, i + 2, j, line_index, ast)
                        i = end
                        break
                    j += 1
                if not closed:
                    ast.math_spans.append(
                        MathNode("display_dollar", source[i + 2 :], start, n, ln, col, False)
                    )
                    ast.structural_errors.append(
                        StructuralError(
                            code="SYN003",
                            message="未闭合的块级数学公式定界符 `$$`",
                            start=start,
                            end=min(start + 2, n),
                            line=ln,
                            col=col,
                            extra={"delimiter": "$$"},
                        )
                    )
                    break
                continue
            else:
                # Inline math $ ... $
                j = i + 1
                closed = False
                while j < n:
                    if source[j] == "\\":
                        j += 2
                        continue
                    if source[j] == "%":
                        nl = source.find("\n", j)
                        j = n if nl == -1 else nl + 1
                        continue
                    # Blank line inside $...$ almost always indicates unclosed $
                    if source[j] == "\n" and j + 1 < n and source[j + 1] == "\n":
                        break
                    if source[j] == "$":
                        closed = True
                        end = j + 1
                        content = source[i + 1 : j]
                        ast.math_spans.append(
                            MathNode("inline_dollar", content, start, end, ln, col, True)
                        )
                        ast.tokens.append(Token("MATH", source[start:end], start, end, ln, col))
                        _scan_commands_in_slice(source, i + 1, j, line_index, ast)
                        i = end
                        break
                    j += 1
                if not closed:
                    ast.math_spans.append(
                        MathNode("inline_dollar", source[i + 1 : j], start, j, ln, col, False)
                    )
                    ast.structural_errors.append(
                        StructuralError(
                            code="SYN003",
                            message="未闭合的行内数学公式定界符 `$`（通常会导致后续整段报错 Missing $ inserted）",
                            start=start,
                            end=min(start + 1, n),
                            line=ln,
                            col=col,
                            extra={"delimiter": "$"},
                        )
                    )
                    i = i + 1
                continue

        # 3. Backslash command
        if ch == "\\":
            start = i
            ln, col = line_index.offset_to_line_col(start)
            if i + 1 >= n:
                ast.tokens.append(Token("COMMAND", "\\", start, n, ln, col))
                i = n
                continue

            nxt = source[i + 1]
            # Handle \[ ... \] display math and \( ... \) inline math
            if nxt in ("[", "("):
                close_seq = "\\]" if nxt == "[" else "\\)"
                kind = "display_bracket" if nxt == "[" else "inline_paren"
                j = i + 2
                closed = False
                while j < n:
                    if source[j] == "%":
                        nl = source.find("\n", j)
                        j = n if nl == -1 else nl + 1
                        continue
                    if source[j : j + 2] == close_seq:
                        closed = True
                        end = j + 2
                        ast.math_spans.append(
                            MathNode(kind, source[i + 2 : j], start, end, ln, col, True)
                        )
                        ast.tokens.append(Token("MATH", source[start:end], start, end, ln, col))
                        _scan_commands_in_slice(source, i + 2, j, line_index, ast)
                        i = end
                        break
                    if source[j] == "\\":
                        j += 2
                        continue
                    j += 1
                if not closed:
                    ast.math_spans.append(
                        MathNode(kind, source[i + 2 :], start, n, ln, col, False)
                    )
                    ast.structural_errors.append(
                        StructuralError(
                            code="SYN003",
                            message=f"未闭合的数学公式定界符 `\\{nxt}`，缺少 `{close_seq}`",
                            start=start,
                            end=min(start + 2, n),
                            line=ln,
                            col=col,
                            extra={"delimiter": f"\\{nxt}", "close": close_seq},
                        )
                    )
                    i = i + 2
                continue

            m = _CMD_CHARS_RE.match(source, i + 1)
            if m:
                cmd_name = m.group(0)
                cmd_end = m.end()
                # Optional trailing star for starred commands like \section*
                if cmd_end < n and source[cmd_end] == "*":
                    cmd_name_full = cmd_name + "*"
                    cmd_end += 1
                else:
                    cmd_name_full = cmd_name
            else:
                cmd_name = nxt
                cmd_name_full = nxt
                cmd_end = i + 2

            ast.tokens.append(Token("COMMAND", source[start:cmd_end], start, cmd_end, ln, col))

            # Handle special structural commands
            if cmd_name == "begin":
                p = _skip_ws_and_comments(source, cmd_end)
                env_name, _, _, p_after = _read_balanced(source, p, "{", "}")
                if env_name is not None:
                    env_name = env_name.strip()
                    opt_arg = ""
                    req_arg = ""
                    p2 = _skip_ws_and_comments(source, p_after)
                    if p2 < n and source[p2] == "[":
                        oa, _, _, p2_next = _read_balanced(source, p2, "[", "]")
                        if oa is not None:
                            opt_arg = oa
                            p2 = _skip_ws_and_comments(source, p2_next)
                    # For tabular/minipage/etc., capture immediate mandatory arg if present
                    if env_name in {
                        "tabular", "tabular*", "tabularx", "longtable", "array",
                        "minipage", "thebibliography", "subfigure", "subtable",
                    } and p2 < n and source[p2] == "{":
                        ra, _, _, p2_next = _read_balanced(source, p2, "{", "}")
                        if ra is not None:
                            req_arg = ra
                            p2 = p2_next
                    else:
                        p2 = p_after

                    if env_name == "document":
                        ast.preamble_end = start
                        ast.body_start = p_after
                        in_preamble = False

                    # Verbatim environments: skip everything until \end{env_name}
                    if env_name in VERBATIM_ENVS:
                        end_pat = f"\\end{{{env_name}}}"
                        end_pos = source.find(end_pat, p_after)
                        if end_pos != -1:
                            end_end = end_pos + len(end_pat)
                            end_ln, _ = line_index.offset_to_line_col(end_pos)
                            ast.environments.append(
                                EnvNode(
                                    name=env_name,
                                    opt_arg=opt_arg,
                                    arg=req_arg,
                                    begin_start=start,
                                    begin_end=p2,
                                    end_start=end_pos,
                                    end_end=end_end,
                                    line=ln,
                                    col=col,
                                    end_line=end_ln,
                                    closed=True,
                                )
                            )
                            ast.tokens.append(
                                Token("VERBATIM", source[p_after:end_pos], p_after, end_pos, ln, col)
                            )
                            i = end_end
                            continue
                        else:
                            ast.environments.append(
                                EnvNode(
                                    name=env_name,
                                    opt_arg=opt_arg,
                                    arg=req_arg,
                                    begin_start=start,
                                    begin_end=p2,
                                    end_start=n,
                                    end_end=n,
                                    line=ln,
                                    col=col,
                                    end_line=line_index.offset_to_line_col(n)[0],
                                    closed=False,
                                )
                            )
                            ast.structural_errors.append(
                                StructuralError(
                                    code="SYN002",
                                    message=f"未闭合的环境 `\\begin{{{env_name}}}`",
                                    start=start,
                                    end=p_after,
                                    line=ln,
                                    col=col,
                                    extra={"env": env_name},
                                )
                            )
                            i = n
                            continue

                    env_stack.append((env_name, opt_arg, req_arg, start, p2, ln, col))
                    i = p_after
                    continue

            elif cmd_name == "end":
                p = _skip_ws_and_comments(source, cmd_end)
                env_name, _, _, p_after = _read_balanced(source, p, "{", "}")
                if env_name is not None:
                    env_name = env_name.strip()
                    if env_name == "document":
                        ast.body_end = start

                    if env_stack and env_stack[-1][0] == env_name:
                        b_name, b_opt, b_arg, b_start, b_end, b_ln, b_col = env_stack.pop()
                        env_node = EnvNode(
                            name=b_name,
                            opt_arg=b_opt,
                            arg=b_arg,
                            begin_start=b_start,
                            begin_end=b_end,
                            end_start=start,
                            end_end=p_after,
                            line=b_ln,
                            col=b_col,
                            end_line=ln,
                            closed=True,
                        )
                        ast.environments.append(env_node)
                        if b_name in MATH_ENVS:
                            ast.math_spans.append(
                                MathNode(
                                    kind="env",
                                    content=source[b_end:start],
                                    start=b_start,
                                    end=p_after,
                                    line=b_ln,
                                    col=b_col,
                                    closed=True,
                                )
                            )
                    else:
                        # Check if it matches an outer env on stack
                        matched_idx = None
                        for idx in range(len(env_stack) - 1, -1, -1):
                            if env_stack[idx][0] == env_name:
                                matched_idx = idx
                                break
                        if matched_idx is not None:
                            # Everything above matched_idx was never closed
                            while len(env_stack) - 1 > matched_idx:
                                u_name, u_opt, u_arg, u_bs, u_be, u_ln, u_col = env_stack.pop()
                                ast.environments.append(
                                    EnvNode(
                                        name=u_name,
                                        opt_arg=u_opt,
                                        arg=u_arg,
                                        begin_start=u_bs,
                                        begin_end=u_be,
                                        end_start=start,
                                        end_end=start,
                                        line=u_ln,
                                        col=u_col,
                                        end_line=ln,
                                        closed=False,
                                    )
                                )
                                ast.structural_errors.append(
                                    StructuralError(
                                        code="SYN002",
                                        message=f"环境 `\\begin{{{u_name}}}` 未闭合（在第 {ln} 行遇到 `\\end{{{env_name}}}`）",
                                        start=u_bs,
                                        end=u_be,
                                        line=u_ln,
                                        col=u_col,
                                        extra={"env": u_name, "insert_at": str(start)},
                                    )
                                )
                            b_name, b_opt, b_arg, b_start, b_end, b_ln, b_col = env_stack.pop()
                            ast.environments.append(
                                EnvNode(
                                    name=b_name,
                                    opt_arg=b_opt,
                                    arg=b_arg,
                                    begin_start=b_start,
                                    begin_end=b_end,
                                    end_start=start,
                                    end_end=p_after,
                                    line=b_ln,
                                    col=b_col,
                                    end_line=ln,
                                    closed=True,
                                )
                            )
                        else:
                            expected = env_stack[-1][0] if env_stack else ""
                            msg = (
                                f"环境不匹配：遇到 `\\end{{{env_name}}}`，但当前打开的环境是 `\\begin{{{expected}}}`"
                                if expected
                                else f"多余的 `\\end{{{env_name}}}`，找不到对应的 `\\begin{{{env_name}}}`"
                            )
                            ast.structural_errors.append(
                                StructuralError(
                                    code="SYN002",
                                    message=msg,
                                    start=start,
                                    end=p_after,
                                    line=ln,
                                    col=col,
                                    extra={"env": env_name, "expected": expected},
                                )
                            )
                    i = p_after
                    continue

            # Capture metadata commands (documentclass, usepackage, label, ref, cite, bibliography)
            opt_args: List[str] = []
            args: List[str] = []
            arg_spans: List[Tuple[int, int]] = []
            peek = _skip_ws_and_comments(source, cmd_end)

            # Peek optional [...] and mandatory {...} for known commands (without skipping inner scan!)
            if cmd_name in {
                "documentclass",
                "usepackage",
                "RequirePackage",
                "label",
                "ref",
                "eqref",
                "cref",
                "Cref",
                "autoref",
                "pageref",
                "cite",
                "citep",
                "citet",
                "autocite",
                "parencite",
                "textcite",
                "bibliography",
                "addbibresource",
                "includegraphics",
                "title",
                "part",
                "chapter",
                "section",
                "subsection",
                "subsubsection",
                "paragraph",
                "subparagraph",
                "caption",
                "input",
                "include",
            }:
                cur = peek
                while cur < n and source[cur] == "[":
                    oa, _, _, nxt_p = _read_balanced(source, cur, "[", "]")
                    if oa is None:
                        break
                    opt_args.append(oa)
                    cur = _skip_ws_and_comments(source, nxt_p)
                if cur < n and source[cur] == "{":
                    ra, a_start, a_end, nxt_p = _read_balanced(source, cur, "{", "}")
                    if ra is not None:
                        args.append(ra)
                        arg_spans.append((a_start, a_end))
                        cmd_full_end = nxt_p
                    else:
                        cmd_full_end = cmd_end
                else:
                    cmd_full_end = cmd_end

                if cmd_name == "documentclass" and args:
                    ast.documentclass = {
                        "name": args[0].strip(),
                        "options": opt_args[0] if opt_args else "",
                        "start": start,
                        "end": cmd_full_end,
                        "line": ln,
                    }
                elif cmd_name in {"usepackage", "RequirePackage"} and args:
                    opts = opt_args[0] if opt_args else ""
                    for raw_pkg in args[0].split(","):
                        pkg = raw_pkg.strip()
                        if pkg:
                            ast.packages.append(PackageUse(pkg, opts, start, cmd_full_end, ln, col))
                elif cmd_name == "label" and args:
                    ast.labels[args[0].strip()] = (ln, col)
                elif cmd_name in {"ref", "eqref", "cref", "Cref", "autoref", "pageref"} and args:
                    for key in args[0].split(","):
                        k = key.strip()
                        if k:
                            ast.refs.append((cmd_name, k, start, cmd_full_end, ln, col))
                elif cmd_name in {"cite", "citep", "citet", "autocite", "parencite", "textcite"} and args:
                    keys = [k.strip() for k in args[0].split(",") if k.strip()]
                    if keys:
                        ast.cites.append((cmd_name, keys, start, cmd_full_end, ln, col))
                elif cmd_name in {"bibliography", "addbibresource"} and args:
                    for bf in args[0].split(","):
                        bf = bf.strip()
                        if bf:
                            ast.bib_files.append(bf)
            else:
                cmd_full_end = cmd_end

            ast.commands.append(
                CommandNode(
                    name=cmd_name_full,
                    opt_args=opt_args,
                    args=args,
                    arg_spans=arg_spans,
                    start=start,
                    end=cmd_full_end,
                    line=ln,
                    col=col,
                )
            )
            i = cmd_end
            continue

        # 4. Braces
        if ch == "{":
            ln, col = line_index.offset_to_line_col(i)
            brace_stack.append((i, ln, col))
            ast.tokens.append(Token("LBRACE", "{", i, i + 1, ln, col))
            i += 1
            continue

        if ch == "}":
            ln, col = line_index.offset_to_line_col(i)
            if brace_stack:
                brace_stack.pop()
            else:
                ast.structural_errors.append(
                    StructuralError(
                        code="SYN001",
                        message="多余的右花括号 `}`（找不到对应的 `{`）",
                        start=i,
                        end=i + 1,
                        line=ln,
                        col=col,
                        extra={"kind": "extra_rbrace"},
                    )
                )
            ast.tokens.append(Token("RBRACE", "}", i, i + 1, ln, col))
            i += 1
            continue

        if ch == "\n":
            ln, col = line_index.offset_to_line_col(i)
            ast.tokens.append(Token("NEWLINE", "\n", i, i + 1, ln, col))
            i += 1
            continue

        # 5. Plain text run
        start = i
        ln, col = line_index.offset_to_line_col(start)
        i += 1
        while i < n and source[i] not in "%\\${}\n":
            i += 1
        ast.tokens.append(Token("TEXT", source[start:i], start, i, ln, col))

    # Report any unclosed braces
    for b_off, b_ln, b_col in brace_stack:
        ast.structural_errors.append(
            StructuralError(
                code="SYN001",
                message=f"未闭合的左花括号 `{{`（第 {b_ln} 行第 {b_col} 列）",
                start=b_off,
                end=min(b_off + 1, n),
                line=b_ln,
                col=b_col,
                extra={"kind": "unclosed_lbrace"},
            )
        )

    # Report any unclosed environments
    for u_name, u_opt, u_arg, u_bs, u_be, u_ln, u_col in env_stack:
        ast.environments.append(
            EnvNode(
                name=u_name,
                opt_arg=u_opt,
                arg=u_arg,
                begin_start=u_bs,
                begin_end=u_be,
                end_start=n,
                end_end=n,
                line=u_ln,
                col=u_col,
                end_line=line_index.offset_to_line_col(n)[0],
                closed=False,
            )
        )
        ast.structural_errors.append(
            StructuralError(
                code="SYN002",
                message=f"未闭合的环境 `\\begin{{{u_name}}}`，缺少 `\\end{{{u_name}}}`",
                start=u_bs,
                end=u_be,
                line=u_ln,
                col=u_col,
                extra={"env": u_name, "insert_at": str(n)},
            )
        )

    return ast


def _scan_commands_in_slice(
    source: str,
    start: int,
    end: int,
    line_index: LineIndex,
    ast: DocumentAST,
) -> None:
    """Scan commands inside math blocks so package resolver detects \\mathbb, \\bm, \\text, etc."""
    i = start
    while i < end:
        if source[i] == "%":
            nl = source.find("\n", i, end)
            i = end if nl == -1 else nl + 1
            continue
        if source[i] == "\\":
            if i + 1 < end:
                m = _CMD_CHARS_RE.match(source, i + 1, end)
                if m:
                    cmd = m.group(0)
                    c_end = m.end()
                    ln, col = line_index.offset_to_line_col(i)
                    ast.commands.append(
                        CommandNode(
                            name=cmd,
                            opt_args=[],
                            args=[],
                            arg_spans=[],
                            start=i,
                            end=c_end,
                            line=ln,
                            col=col,
                        )
                    )
                    i = c_end
                    continue
                i += 2
                continue
        i += 1
