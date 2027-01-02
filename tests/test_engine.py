"""Comprehensive End-to-End Test Suite for Hachimitex."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.bibtex import (
    _parse_arxiv_atom,
    _parse_crossref_item,
    _parse_dblp_json,
    _parse_s2_item,
    add_bibtex_entry_to_project,
    detect_query_kind,
    format_bibtex,
    merge_and_rank_papers,
    parse_bib_entries,
    wire_bibliography_in_tex,
)
from engine.bilingual import (
    TranslationCache,
    extract_document_outline,
    translate_latex_document,
    translate_single_paragraph,
)
from engine.compiler import _build_pages_meta_from_pngs, _read_png_dimensions, compile_tex, detect_engines, render_pdf_pages
from engine.exporter import export_submission_zip, strip_latex_comments
from engine.github_sync import build_github_git_env, decode_oauth_state, sanitize_repo_name
from engine.linter import lint_latex
from engine.llm import LLMClient, LLMConfig
from engine.packages import analyze_packages, inject_missing_packages
from engine.parser import parse_latex
from engine.server import AppContext, make_handler
from engine.sync import WorkspaceStore
from engine.synctex import forward_sync, inverse_sync
from engine.templates import TEMPLATES
from http.server import ThreadingHTTPServer

PDFRENDER_BIN = ROOT / "desktop" / "bin" / "pdfrender"


class TestHachimitexEngine(unittest.TestCase):
    def test_01_parser_and_linter_diagnostics(self) -> None:
        broken = TEMPLATES["autofix_demo"]["files"]["main.tex"]
        res = lint_latex(broken)
        codes = {d["code"] for d in res["diagnostics"]}
        self.assertIn("FMT001", codes, "Should detect fullwidth Chinese comma inside math")
        self.assertIn("SYN004", codes, "Should detect blank line inside equation env")
        self.assertIn("FMT003", codes, "Should detect undefined \\ref{sec:not_exist}")
        self.assertIn("PKG001", codes, "Should detect missing packages")

        missing_pkgs = {m["package"] for m in res["packages"]["missing"]}
        for expected in ("ctex", "amsmath", "amssymb", "booktabs", "xcolor"):
            self.assertIn(expected, missing_pkgs)

    def test_02_package_conflict_and_table_overflow(self) -> None:
        tex = r"""\documentclass{article}
\usepackage{cleveref}
\usepackage{hyperref}
\begin{document}
\begin{tabular}{cc}
A & B & C \\
\end{tabular}
\begin{itemize}
\item unclosed
\end{document}
"""
        res = lint_latex(tex)
        codes = {d["code"] for d in res["diagnostics"]}
        self.assertIn("PKG002", codes, "Should warn cleveref before hyperref")
        self.assertIn("FMT002", codes, "Should detect 3 columns in 2-col tabular")
        self.assertIn("SYN002", codes, "Should detect unclosed itemize env")

    def test_03_auto_package_injection_and_compile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proj_dir = tmp_path / "proj"
            proj_dir.mkdir()
            build_dir = tmp_path / "build"

            # Start from autofix_demo, fix only the 2 intentional syntax errors, leave ALL packages missing!
            src = TEMPLATES["autofix_demo"]["files"]["main.tex"]
            src = src.replace("， y =", ", y =")
            src = src.replace("dt\n\n=", "dt\n=")

            ast = parse_latex(src)
            pkg_info = analyze_packages(ast)
            self.assertGreaterEqual(len(pkg_info.missing), 5)

            # Compile with auto_inject_packages=True (zero manual \usepackage!)
            res = compile_tex(
                src,
                proj_dir,
                build_dir,
                main_filename="main.tex",
                engine_pref="auto",
                auto_inject_packages=True,
                variant="autofix",
                pdfrender_bin=PDFRENDER_BIN if PDFRENDER_BIN.exists() else None,
            )
            self.assertTrue(res["has_pdf"], f"Expected PDF after auto-package injection, log: {res.get('raw_log')}")
            self.assertIn("booktabs", res["injected_packages"])
            self.assertIn("ctex", res["injected_packages"])
            self.assertEqual(res["engine"], "xelatex")
            if PDFRENDER_BIN.exists():
                self.assertEqual(res["pages"]["renderer"], "macos-pdfkit")
                self.assertGreaterEqual(res["pages"]["page_count"], 1)

    def test_04_ieee_bilingual_incremental_and_dual_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proj_dir = tmp_path / "ieee"
            proj_dir.mkdir()
            build_dir = tmp_path / "build"
            for fname, content in TEMPLATES["ieee_conference"]["files"].items():
                (proj_dir / fname).write_text(content, encoding="utf-8")

            src = TEMPLATES["ieee_conference"]["files"]["main.tex"]
            cache = TranslationCache(tmp_path / "cache.db")
            cfg = LLMConfig(provider="demo")

            # Pass 1: translate EN -> ZH
            tr1 = translate_latex_document(src, cfg, cache)
            self.assertEqual(tr1["src_lang"], "en")
            self.assertEqual(tr1["tgt_lang"], "zh")
            self.assertEqual(tr1["stats"]["cache_hits"], 0)
            self.assertGreater(tr1["stats"]["placeholders_protected"], 5)

            t_tex = tr1["translated_tex"]
            # Verify protected math, citations, and references survived intact!
            self.assertIn("$E = mc^2$", t_tex)
            self.assertIn(r"\cite{knuth1984texbook}", t_tex)
            self.assertIn(r"\ref{tab:comparison}", t_tex)
            self.assertIn(r"\eqref{eq:latency}", t_tex)
            self.assertNotIn("[[P0]]", t_tex)
            self.assertIn("ctex", t_tex)

            # Pass 2: identical source -> 100% cache hit!
            tr2 = translate_latex_document(src, cfg, cache)
            self.assertEqual(tr2["stats"]["api_translated"], 0)
            self.assertEqual(tr2["stats"]["cache_hits"], tr2["stats"]["total_segments"])

            # Pass 3: edit 1 heading -> ONLY 1 segment re-translated!
            edited = src.replace(r"\section{Conclusion}", r"\section{Final Conclusion}")
            tr3 = translate_latex_document(edited, cfg, cache)
            self.assertEqual(tr3["stats"]["api_translated"], 1)

            # Compile BOTH real IEEEtran English PDF and Chinese translated IEEEtran PDF!
            src_build = compile_tex(
                src, proj_dir, build_dir, "main.tex", "auto", True, "ieee_en",
                pdfrender_bin=PDFRENDER_BIN if PDFRENDER_BIN.exists() else None,
            )
            tgt_build = compile_tex(
                t_tex, proj_dir, build_dir, "main.tex", tr1["target_engine"], True, "ieee_zh",
                pdfrender_bin=PDFRENDER_BIN if PDFRENDER_BIN.exists() else None,
            )
            self.assertTrue(src_build["success"], f"IEEE EN failed: {src_build['diagnostics']}")
            self.assertTrue(src_build["bib_ran"], "BibTeX should have run automatically for refs.bib")
            self.assertTrue(tgt_build["success"], f"IEEE ZH failed: {tgt_build['diagnostics']}")
            self.assertTrue(tgt_build["bib_ran"])
            if PDFRENDER_BIN.exists():
                self.assertGreaterEqual(src_build["pages"]["page_count"], 1)
                self.assertGreaterEqual(tgt_build["pages"]["page_count"], 1)

    def test_05_zh_thesis_to_en_bilingual_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proj_dir = tmp_path / "thesis"
            proj_dir.mkdir()
            build_dir = tmp_path / "build"
            src = TEMPLATES["zh_thesis"]["files"]["main.tex"]
            (proj_dir / "main.tex").write_text(src, encoding="utf-8")

            cache = TranslationCache(tmp_path / "cache.db")
            tr = translate_latex_document(src, LLMConfig(provider="demo"), cache)
            self.assertEqual(tr["src_lang"], "zh")
            self.assertEqual(tr["tgt_lang"], "en")
            self.assertIn(r"\ctexset{", tr["translated_tex"])
            self.assertIn(r"\eqref{eq:cost}", tr["translated_tex"])

            src_build = compile_tex(src, proj_dir, build_dir, "main.tex", "auto", True, "zh_src", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            tgt_build = compile_tex(tr["translated_tex"], proj_dir, build_dir, "main.tex", tr["target_engine"], True, "zh_tgt", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            self.assertTrue(src_build["success"], f"ZH thesis failed: {src_build['diagnostics']}")
            self.assertTrue(tgt_build["success"], f"EN translated thesis failed: {tgt_build['diagnostics']}")

    def test_06_cloud_sync_and_snapshot_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            store = WorkspaceStore(tmp_path / "data")
            pdir = store.projects_dir / "p1"
            pdir.mkdir()
            (pdir / "main.tex").write_text("v1 content", encoding="utf-8")
            store.register_project("p1", "Test Paper", pdir)

            store.update_settings({"account": {"logged_in": True, "email": "alice@lab.edu", "sync_mode": "vault"}})
            push_res = store.sync_project("p1", "push")
            self.assertTrue(push_res["ok"])
            self.assertEqual(push_res["file_count"], 1)

            # Mutate local file, then pull back from vault!
            (pdir / "main.tex").write_text("v2 corrupted", encoding="utf-8")
            pull_res = store.sync_project("p1", "pull")
            self.assertTrue(pull_res["ok"])
            self.assertEqual((pdir / "main.tex").read_text(encoding="utf-8"), "v1 content")

            # Verify both push snapshot and pre-pull safety backup exist, and rollback works cleanly!
            snaps = store.list_snapshots("p1")
            self.assertGreaterEqual(len(snaps), 2)
            push_snap = next(s for s in snaps if "推送" in s["message"])
            (pdir / "main.tex").write_text("v3 edit", encoding="utf-8")
            store.restore_snapshot("p1", push_snap["id"])
            self.assertEqual((pdir / "main.tex").read_text(encoding="utf-8"), "v1 content")

    def test_07_http_api_smoke(self) -> None:
        import io

        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(ROOT, Path(tmp) / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None, seed_demos=True)
            handler_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                ).encode("utf-8")

                class _FakeSocket:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSocket(req_head + raw_body)
                handler_cls(sock, ("127.0.0.1", 0), None)
                raw_resp = sock._out.getvalue()
                head, _, payload = raw_resp.partition(b"\r\n\r\n")
                status_line = head.splitlines()[0].decode("utf-8")
                status_code = int(status_line.split()[1])
                return status_code, payload

            code, data = invoke("GET", "/")
            self.assertEqual(code, 200)
            self.assertIn(b"Hachimitex", data)

            code, data = invoke("GET", "/api/status")
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(data.decode())["ok"])

            code, data = invoke("GET", "/api/projects")
            self.assertEqual(code, 200)
            self.assertGreaterEqual(len(json.loads(data.decode())["projects"]), 3)

            ieee_src = TEMPLATES["ieee_conference"]["files"]["main.tex"]
            code, data = invoke(
                "POST",
                "/api/compile",
                {
                    "project_id": "ieee_conference",
                    "main_file": "main.tex",
                    "source": ieee_src,
                    "bilingual": True,
                    "auto_packages": True,
                },
            )
            self.assertEqual(code, 200)
            comp = json.loads(data.decode())
            self.assertTrue(comp["source_build"]["success"])
            self.assertTrue(comp["target_build"]["success"])
            src_bid = comp["source_build"]["build_id"]
            tgt_bid = comp["target_build"]["build_id"]

            code, pdf_bytes = invoke("GET", f"/api/build/{src_bid}/pdf")
            self.assertEqual(code, 200)
            self.assertTrue(pdf_bytes.startswith(b"%PDF-"))

            code, png_bytes = invoke("GET", f"/api/build/{tgt_bid}/page/1.png")
            self.assertEqual(code, 200)
            self.assertTrue(png_bytes.startswith(b"\x89PNG"))

    def test_08_non_utf8_tex_stdout_resilience(self) -> None:
        """Ensure Latin-1 bytes (e.g. 0xf6 'ö') in TeX stdout/logs never crash compilation."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proj_dir = tmp_path / "latin1_proj"
            proj_dir.mkdir()
            # Create a local .sty file containing raw Latin-1 0xf6 ('ö') in \PackageInfo
            (proj_dir / "latin1demo.sty").write_bytes(
                b"\\ProvidesPackage{latin1demo}[2026/01/01 Author Schr\xf6der]\n"
                b"\\typeout{Loaded package by Schr\xf6der (byte 0xf6)}\n"
            )
            src = (
                "\\documentclass{article}\n"
                "\\usepackage{latin1demo}\n"
                "\\begin{document}\nHello Latin-1 log test.\n\\end{document}\n"
            )
            res = compile_tex(
                src, proj_dir, tmp_path / "build", "main.tex", "pdflatex", False, "l1",
                pdfrender_bin=PDFRENDER_BIN if PDFRENDER_BIN.exists() else None,
            )
            self.assertTrue(res["success"], f"Should handle 0xf6 byte in stdout: {res}")

    def test_09_synctex_bidirectional_bilingual_and_multifile(self) -> None:
        """Verify TeX <-> PDF SyncTeX jumps across auto-injected packages, bilingual PDFs, and \\input subfiles."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proj_dir = tmp_path / "ieee_sync"
            proj_dir.mkdir()
            build_root = tmp_path / "builds"
            for fname, content in TEMPLATES["ieee_conference"]["files"].items():
                (proj_dir / fname).write_text(content, encoding="utf-8")

            src = TEMPLATES["ieee_conference"]["files"]["main.tex"]
            src_lines = src.splitlines()
            target_line = next(i for i, ln in enumerate(src_lines, 1) if "Writing papers in LaTeX" in ln)

            cache = TranslationCache(tmp_path / "cache.db")
            tr = translate_latex_document(src, LLMConfig(provider="demo"), cache)
            lmap = tr["line_map"]

            src_build = compile_tex(
                src, proj_dir, build_root, "main.tex", "auto", True, "src",
                pdfrender_bin=PDFRENDER_BIN if PDFRENDER_BIN.exists() else None,
            )
            tgt_build = compile_tex(
                tr["translated_tex"], proj_dir, build_root, "main.tex", tr["target_engine"], True, "tgt",
                pdfrender_bin=PDFRENDER_BIN if PDFRENDER_BIN.exists() else None,
                upstream_line_map=(lmap["orig_to_target"], lmap["target_to_orig"]),
            )
            self.assertTrue(src_build["has_synctex"])
            self.assertTrue(tgt_build["has_synctex"])

            # 1. Forward sync on BOTH original and translated PDFs
            src_bdir = build_root / src_build["build_id"]
            tgt_bdir = build_root / tgt_build["build_id"]
            fwd_src = forward_sync(src_bdir, "main.tex", target_line, 1)
            fwd_tgt = forward_sync(tgt_bdir, "main.tex", target_line, 1)
            self.assertTrue(fwd_src["ok"], f"Forward sync (src) failed: {fwd_src}")
            self.assertTrue(fwd_tgt["ok"], f"Forward sync (tgt) failed: {fwd_tgt}")
            self.assertGreater(len(fwd_src["boxes"]), 0)
            self.assertGreater(len(fwd_tgt["boxes"]), 0)

            # 2. Inverse sync from the forward-synced box center on ORIGINAL PDF -> back to target_line
            b0 = fwd_src["boxes"][0]
            inv_src = inverse_sync(src_bdir, fwd_src["page"], b0["h"] + b0["W"] * 0.25, b0["v"] - b0["H"] * 0.4)
            self.assertTrue(inv_src["ok"], f"Inverse sync (src) failed: {inv_src}")
            self.assertEqual(inv_src["file"], "main.tex")
            self.assertLessEqual(abs(inv_src["line"] - target_line), 2, f"Expected near line {target_line}, got {inv_src}")

            # 3. Inverse sync from TRANSLATED PDF -> maps back to original English source line!
            bt0 = fwd_tgt["boxes"][0]
            inv_tgt = inverse_sync(tgt_bdir, fwd_tgt["page"], bt0["h"] + bt0["W"] * 0.25, bt0["v"] - bt0["H"] * 0.4)
            self.assertTrue(inv_tgt["ok"], f"Inverse sync (tgt) failed: {inv_tgt}")
            self.assertEqual(inv_tgt["file"], "main.tex")
            self.assertLessEqual(abs(inv_tgt["line"] - target_line), 3, f"Expected near line {target_line}, got {inv_tgt}")

            # 4. Auto-injected package line offset compensation
            no_pkg_proj = tmp_path / "autopkg_sync"
            no_pkg_proj.mkdir()
            no_pkg_src = (
                "\\documentclass{article}\n"
                "\\begin{document}\n"
                "\\section{Demo}\n"
                "\\begin{tabular}{cc}\n"
                "\\toprule\n"
                "Alpha & Beta \\\\\n"
                "\\bottomrule\n"
                "\\end{tabular}\n"
                "\n"
                "Unique final line ten.\n"
                "\\end{document}\n"
            )
            (no_pkg_proj / "main.tex").write_text(no_pkg_src, encoding="utf-8")
            ap_build = compile_tex(
                no_pkg_src, no_pkg_proj, build_root, "main.tex", "auto", True, "ap",
                pdfrender_bin=PDFRENDER_BIN if PDFRENDER_BIN.exists() else None,
            )
            self.assertIn("booktabs", ap_build["injected_packages"])
            ap_dir = build_root / ap_build["build_id"]
            fwd_ap = forward_sync(ap_dir, "main.tex", 10, 1)
            self.assertTrue(fwd_ap["ok"], f"Forward sync with auto-pkg failed: {fwd_ap}")
            self.assertGreater(fwd_ap["mapped_line"], 10, "Compiled line should reflect injected preamble lines")
            bap = fwd_ap["boxes"][0]
            inv_ap = inverse_sync(ap_dir, fwd_ap["page"], bap["h"] + bap["W"] * 0.2, bap["v"] - bap["H"] * 0.4)
            self.assertTrue(inv_ap["ok"])
            self.assertEqual(inv_ap["line"], 10, f"Auto-pkg line offset should map back to exact line 10, got {inv_ap}")

            # 5. Multi-file project with symlinked \\input{sections/intro}
            mf_proj = tmp_path / "multifile_sync"
            (mf_proj / "sections").mkdir(parents=True)
            (mf_proj / "sections" / "intro.tex").write_text(
                "\\section{Subfile Section}\nSubfile body line two.\n", encoding="utf-8"
            )
            mf_main = "\\documentclass{article}\n\\begin{document}\n\\input{sections/intro}\n\\end{document}\n"
            (mf_proj / "main.tex").write_text(mf_main, encoding="utf-8")
            mf_build = compile_tex(
                mf_main, mf_proj, build_root, "main.tex", "pdflatex", False, "mf",
                pdfrender_bin=PDFRENDER_BIN if PDFRENDER_BIN.exists() else None,
            )
            mf_dir = build_root / mf_build["build_id"]
            fwd_mf = forward_sync(mf_dir, "sections/intro.tex", 2, 1)
            self.assertTrue(fwd_mf["ok"], f"Forward sync subfile failed: {fwd_mf}")
            bmf = fwd_mf["boxes"][0]
            inv_mf = inverse_sync(mf_dir, fwd_mf["page"], bmf["h"] + bmf["W"] * 0.2, bmf["v"] - bmf["H"] * 0.4)
            self.assertTrue(inv_mf["ok"], f"Inverse sync subfile failed: {inv_mf}")
            self.assertEqual(inv_mf["file"], "sections/intro.tex")
            self.assertEqual(inv_mf["line"], 2)

    def test_10_http_synctex_endpoints(self) -> None:
        """Smoke test /api/synctex/forward and /api/synctex/inverse HTTP endpoints."""
        import io

        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(ROOT, Path(tmp) / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None, seed_demos=True)
            handler_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                ).encode("utf-8")

                class _FakeSocket:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSocket(req_head + raw_body)
                handler_cls(sock, ("127.0.0.1", 0), None)
                raw_resp = sock._out.getvalue()
                head, _, payload = raw_resp.partition(b"\r\n\r\n")
                status_code = int(head.splitlines()[0].decode("utf-8").split()[1])
                return status_code, json.loads(payload.decode("utf-8"))

            ieee_src = TEMPLATES["ieee_conference"]["files"]["main.tex"]
            target_line = next(
                i for i, ln in enumerate(ieee_src.splitlines(), 1) if "Writing papers in LaTeX" in ln
            )
            code, comp = invoke(
                "POST",
                "/api/compile",
                {
                    "project_id": "ieee_conference",
                    "main_file": "main.tex",
                    "source": ieee_src,
                    "bilingual": True,
                    "auto_packages": True,
                },
            )
            self.assertEqual(code, 200)
            src_bid = comp["source_build"]["build_id"]
            tgt_bid = comp["target_build"]["build_id"]

            code, fwd = invoke(
                "POST",
                "/api/synctex/forward",
                {"src_build_id": src_bid, "tgt_build_id": tgt_bid, "file": "main.tex", "line": target_line, "col": 1},
            )
            self.assertEqual(code, 200)
            self.assertTrue(fwd["ok"])
            self.assertTrue(fwd["source"]["ok"])
            self.assertTrue(fwd["target"]["ok"])

            b0 = fwd["source"]["boxes"][0]
            code, inv = invoke(
                "POST",
                "/api/synctex/inverse",
                {"build_id": src_bid, "page": fwd["source"]["page"], "x": b0["h"] + 15.0, "y": b0["v"] - 3.0},
            )
            self.assertEqual(code, 200)
            self.assertTrue(inv["ok"])
            self.assertEqual(inv["file"], "main.tex")
            self.assertLessEqual(abs(inv["line"] - target_line), 2)

    def test_11_bibtex_parsing_merging_and_formatting(self) -> None:
        """Verify DOI/arXiv detection, 4-source parsing, deduplication merging, and LaTeX-safe BibTeX."""
        self.assertEqual(detect_query_kind("https://doi.org/10.1145/3292500.3330701"), ("doi", "10.1145/3292500.3330701"))
        self.assertEqual(detect_query_kind("10.1109/CVPR.2016.90"), ("doi", "10.1109/CVPR.2016.90"))
        self.assertEqual(detect_query_kind("https://arxiv.org/abs/1706.03762v7"), ("arxiv", "1706.03762"))
        self.assertEqual(detect_query_kind("arXiv:2303.08774"), ("arxiv", "2303.08774"))
        self.assertEqual(detect_query_kind("10.48550/arXiv.1706.03762"), ("arxiv", "1706.03762"))
        self.assertEqual(detect_query_kind("Attention Is All You Need"), ("text", "Attention Is All You Need"))

        # Parse arXiv Atom XML
        arxiv_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
          <entry>
            <id>http://arxiv.org/abs/1706.03762v7</id>
            <published>2017-06-12T17:57:34Z</published>
            <title>Attention Is All You Need</title>
            <summary>The dominant sequence transduction models...</summary>
            <author><name>Ashish Vaswani</name></author>
            <author><name>Noam Shazeer</name></author>
            <arxiv:primary_category term="cs.CL"/>
          </entry>
        </feed>"""
        ax_recs = _parse_arxiv_atom(arxiv_xml)
        self.assertEqual(len(ax_recs), 1)
        self.assertEqual(ax_recs[0].arxiv_id, "1706.03762")

        # Parse DBLP JSON (same paper published at NeurIPS!)
        dblp_json = {
            "result": {
                "hits": {
                    "hit": [
                        {
                            "info": {
                                "title": "Attention is All you Need.",
                                "authors": {"author": [{"text": "Ashish Vaswani"}, {"text": "Noam Shazeer"}]},
                                "venue": "NIPS",
                                "year": "2017",
                                "type": "Conference and Workshop Papers",
                                "pages": "5998-6008",
                            }
                        }
                    ]
                }
            }
        }
        dblp_recs = _parse_dblp_json(dblp_json)
        self.assertEqual(len(dblp_recs), 1)
        self.assertEqual(dblp_recs[0].entry_type, "inproceedings")

        # Parse Semantic Scholar JSON (same paper with citationCount & DOI)
        s2_rec = _parse_s2_item(
            {
                "title": "Attention Is All You Need",
                "authors": [{"name": "Ashish Vaswani"}, {"name": "Noam Shazeer"}],
                "year": 2017,
                "venue": "NeurIPS",
                "citationCount": 120000,
                "externalIds": {"ArXiv": "1706.03762", "DOI": "10.5555/3295222.3295349"},
            }
        )
        self.assertIsNotNone(s2_rec)

        # Parse Crossref item with special characters (&, %, acronym)
        cr_rec = _parse_crossref_item(
            {
                "title": ["Deep R&D for 100% LLM Accuracy with LaTeX"],
                "author": [{"family": "Müller", "given": "Hans"}],
                "published-print": {"date-parts": [[2025]]},
                "container-title": ["IEEE Transactions on AI & ML"],
                "type": "journal-article",
                "DOI": "10.1109/TAI.2025.0001",
                "page": "10-22",
            }
        )
        self.assertIsNotNone(cr_rec)
        key_cr, bib_cr = format_bibtex(cr_rec)
        self.assertEqual(key_cr, "muller2025deep")
        self.assertIn(r"R\&D", bib_cr)
        self.assertIn(r"100\%", bib_cr)
        self.assertIn("{LLM}", bib_cr)
        self.assertIn("{LaTeX}", bib_cr)
        self.assertIn(r"AI \& ML", bib_cr)

        # Merge across arXiv + DBLP + S2 -> single deduplicated record keeping best venue, arXiv, DOI, and citations!
        merged = merge_and_rank_papers(
            ax_recs + dblp_recs + [s2_rec],
            query="Attention Is All You Need",
            existing_keys={"vaswani2017attention"},
        )
        self.assertEqual(len(merged), 1)
        m0 = merged[0]
        self.assertEqual(m0.cite_key, "vaswani2017attention_b")
        self.assertEqual(m0.entry_type, "inproceedings")
        self.assertEqual(m0.venue, "NIPS")
        self.assertEqual(m0.arxiv_id, "1706.03762")
        self.assertEqual(m0.citation_count, 120000)
        self.assertIn("arXiv", m0.sources)
        self.assertIn("DBLP", m0.sources)
        self.assertIn("Semantic Scholar", m0.sources)
        self.assertIn("@inproceedings{vaswani2017attention_b,", m0.bibtex)

    def test_12_bibtex_project_add_dedup_wire_and_compile(self) -> None:
        """Verify adding BibTeX to project .bib, dedup, auto-wiring \\bibliography, HTTP API, and real BibTeX compile."""
        import io

        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(ROOT, Path(tmp) / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None, seed_demos=True)
            handler_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                ).encode("utf-8")

                class _FakeSocket:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSocket(req_head + raw_body)
                handler_cls(sock, ("127.0.0.1", 0), None)
                raw_resp = sock._out.getvalue()
                head, _, payload = raw_resp.partition(b"\r\n\r\n")
                status_code = int(head.splitlines()[0].decode("utf-8").split()[1])
                return status_code, json.loads(payload.decode("utf-8"))

            # 1. Inspect existing bib entries in ieee_conference
            code, bib_info = invoke("GET", "/api/projects/ieee_conference/bib")
            self.assertEqual(code, 200)
            self.assertIn("knuth1984texbook", bib_info["keys"])
            self.assertTrue(bib_info["has_bibliography_cmd"])

            # 2. Add a brand new entry via HTTP API
            sample_bib = (
                "@inproceedings{vaswani2017attention,\n"
                "  title     = {Attention Is All You Need},\n"
                "  author    = {Vaswani, Ashish and Shazeer, Noam},\n"
                "  booktitle = {NeurIPS},\n"
                "  year      = {2017},\n"
                "  doi       = {10.5555/3295222.3295349}\n"
                "}"
            )
            code, add_res = invoke(
                "POST",
                "/api/projects/ieee_conference/bib/add",
                {
                    "bibtex": sample_bib,
                    "bib_file": "refs.bib",
                    "title": "Attention Is All You Need",
                    "doi": "10.5555/3295222.3295349",
                    "wire_bibliography": True,
                },
            )
            self.assertEqual(code, 200)
            self.assertTrue(add_res["added"])
            self.assertFalse(add_res["already_exists"])
            self.assertEqual(add_res["cite_key"], "vaswani2017attention")
            self.assertIn("vaswani2017attention", add_res["bib_info"]["keys"])

            # 3. Adding same paper again (same DOI) should deduplicate cleanly!
            code, dup_res = invoke(
                "POST",
                "/api/projects/ieee_conference/bib/add",
                {
                    "bibtex": sample_bib,
                    "bib_file": "refs.bib",
                    "title": "Attention Is All You Need",
                    "doi": "10.5555/3295222.3295349",
                },
            )
            self.assertEqual(code, 200)
            self.assertFalse(dup_res["added"])
            self.assertTrue(dup_res["already_exists"])
            self.assertEqual(dup_res["cite_key"], "vaswani2017attention")

            # 4. Adding to zh_thesis (which has no \bibliography yet) should auto-wire refs.bib!
            zh_src = TEMPLATES["zh_thesis"]["files"]["main.tex"]
            code, wire_res = invoke(
                "POST",
                "/api/projects/zh_thesis/bib/add",
                {
                    "bibtex": sample_bib,
                    "title": "Attention Is All You Need",
                    "doi": "10.5555/3295222.3295349",
                    "wire_bibliography": True,
                    "main_source": zh_src,
                },
            )
            self.assertEqual(code, 200)
            self.assertTrue(wire_res["added"])
            self.assertTrue(wire_res["bibliography_wired"])
            self.assertIn(r"\bibliography{refs}", wire_res["updated_main_source"])

            # 5. Compile ieee_conference actually citing the newly added entry!
            ieee_proj = ctx.store.get_project("ieee_conference")
            ieee_src = (Path(ieee_proj["path"]) / "main.tex").read_text(encoding="utf-8")
            cited_src = ieee_src.replace(
                r"\cite{knuth1984texbook}",
                r"\cite{knuth1984texbook, vaswani2017attention}",
            )
            comp = compile_tex(
                cited_src,
                Path(ieee_proj["path"]),
                ctx.build_root,
                "main.tex",
                "auto",
                True,
                "bibtest",
                pdfrender_bin=PDFRENDER_BIN if PDFRENDER_BIN.exists() else None,
            )
            self.assertTrue(comp["success"], f"Compile with newly added BibTeX failed: {comp['diagnostics']}")
            self.assertTrue(comp["bib_ran"])
            # Ensure no undefined citation warning for vaswani2017attention
            for d in comp["diagnostics"]:
                self.assertNotIn("vaswani2017attention", d["raw_message"])

    def test_13_paragraph_translation_and_outline(self) -> None:
        """Verify heading-only hierarchical outline (section/subsection/paragraph cmd) and on-demand paragraph translation."""
        import io

        ieee_src = TEMPLATES["ieee_conference"]["files"]["main.tex"]
        outline = extract_document_outline(ieee_src)
        kinds = [it["kind"] for it in outline]
        self.assertIn("title", kinds)
        self.assertIn("abstract", kinds)
        self.assertIn("heading", kinds)
        self.assertNotIn("paragraph", kinds, "Plain body prose paragraphs should not clutter the sidebar outline")

        # Verify nested \subsection / \subsubsection / \paragraph{} hierarchy
        nested_tex = (
            "\\documentclass{article}\n\\begin{document}\n"
            "\\section{Method}\nBody prose that should stay hidden.\n"
            "\\subsection{Model Design}\nMore prose.\n"
            "\\subsubsection{Attention Layer}\n\\paragraph{Key Detail} Fine detail.\n"
            "\\end{document}\n"
        )
        nested_out = extract_document_outline(nested_tex)
        self.assertEqual([n["label"] for n in nested_out], ["Method", "Model Design", "Attention Layer", "Key Detail"])
        self.assertEqual(nested_out[1]["parent_id"], nested_out[0]["id"])
        self.assertEqual(nested_out[2]["parent_id"], nested_out[1]["id"])
        self.assertEqual(nested_out[3]["parent_id"], nested_out[2]["id"])

        intro_para_start = ieee_src.index("Writing papers in LaTeX")
        intro_para_line = ieee_src[:intro_para_start].count("\n") + 1

        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(ROOT, Path(tmp) / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None, seed_demos=True)
            handler_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                ).encode("utf-8")

                class _FakeSocket:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSocket(req_head + raw_body)
                handler_cls(sock, ("127.0.0.1", 0), None)
                raw_resp = sock._out.getvalue()
                head, _, payload = raw_resp.partition(b"\r\n\r\n")
                status_code = int(head.splitlines()[0].decode("utf-8").split()[1])
                return status_code, json.loads(payload.decode("utf-8"))

            # 1. /api/analyze returns the heading-only hierarchical outline
            code, analysis = invoke("POST", "/api/analyze", {"source": ieee_src, "project_id": "ieee_conference"})
            self.assertEqual(code, 200)
            self.assertGreaterEqual(len(analysis["outline"]), 4)
            self.assertTrue(all(it["kind"] != "paragraph" for it in analysis["outline"]))

            # 2. Click inside the middle of the Introduction paragraph (offset-based auto-select & translate!)
            mid_offset = intro_para_start + 40
            code, tr1 = invoke("POST", "/api/translate/paragraph", {"source": ieee_src, "offset": mid_offset})
            self.assertEqual(code, 200)
            self.assertTrue(tr1["ok"])
            self.assertEqual(tr1["start"], intro_para_start)
            self.assertEqual(tr1["src_lang"], "en")
            self.assertEqual(tr1["tgt_lang"], "zh")
            self.assertFalse(tr1["cached"])
            self.assertIn(r"\cite{knuth1984texbook}", tr1["translated"])
            self.assertIn(r"\ref{tab:comparison}", tr1["translated"])

            # 3. Same paragraph via line number (as from PDF Option+Click SyncTeX) -> instant SQLite cache hit!
            code, tr2 = invoke("POST", "/api/translate/paragraph", {"source": ieee_src, "line": intro_para_line})
            self.assertEqual(code, 200)
            self.assertTrue(tr2["ok"])
            self.assertTrue(tr2["cached"])
            self.assertEqual(tr2["translated"], tr1["translated"])

            # 4. Mixed-language draft: a Chinese paragraph inserted into an English paper auto-translates ZH -> EN!
            mixed = ieee_src.replace(
                r"\section{Conclusion}",
                "在科研论文撰写过程中，我们使用 Hachimitex 保护公式 $x^2$。\n\n\\section{Conclusion}",
            )
            zh_off = mixed.index("在科研论文撰写过程中") + 4
            code, tr_zh = invoke("POST", "/api/translate/paragraph", {"source": mixed, "offset": zh_off})
            self.assertEqual(code, 200)
            self.assertTrue(tr_zh["ok"])
            self.assertEqual(tr_zh["src_lang"], "zh")
            self.assertEqual(tr_zh["tgt_lang"], "en")
            self.assertIn("$x^2$", tr_zh["translated"])

    def test_14_byok_profiles_test_endpoint_and_git_sync(self) -> None:
        """Verify per-provider BYOK profiles, /api/llm/test, asset folder sync, and real Git push/pull."""
        import io
        import subprocess

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctx = AppContext(ROOT, tmp_path / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None, seed_demos=True)
            handler_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                ).encode("utf-8")

                class _FakeSocket:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSocket(req_head + raw_body)
                handler_cls(sock, ("127.0.0.1", 0), None)
                raw_resp = sock._out.getvalue()
                head, _, payload = raw_resp.partition(b"\r\n\r\n")
                status_code = int(head.splitlines()[0].decode("utf-8").split()[1])
                return status_code, json.loads(payload.decode("utf-8"))

            # 1. Per-provider BYOK profile isolation & key masking over HTTP GET
            code, s1 = invoke(
                "PUT",
                "/api/settings",
                {"llm": {"provider": "deepseek", "model": "deepseek-reasoner", "api_key": "sk-deepseek-secret-9999"}},
            )
            self.assertEqual(code, 200)
            self.assertEqual(s1["llm"]["api_key"], "", "Never leak plaintext API key over HTTP")
            self.assertTrue(s1["llm"]["has_key"])
            self.assertIn("9999", s1["llm"]["key_preview"])

            # Switch to Gemini and save a separate key -> DeepSeek profile must remain intact!
            code, s2 = invoke(
                "PUT",
                "/api/settings",
                {"llm": {"provider": "gemini", "model": "gemini-2.5-pro", "api_key": "AIza-gemini-secret-8888"}},
            )
            self.assertEqual(code, 200)
            self.assertTrue(s2["llm"]["profiles"]["deepseek"]["has_key"])
            self.assertEqual(s2["llm"]["profiles"]["deepseek"]["model"], "deepseek-reasoner")
            self.assertEqual(ctx.store.resolve_llm_secret("deepseek")["api_key"], "sk-deepseek-secret-9999")
            self.assertEqual(ctx.store.resolve_llm_secret("gemini")["api_key"], "AIza-gemini-secret-8888")

            # 2. /api/llm/test works for demo mode and catches missing keys cleanly
            code, t_demo = invoke("POST", "/api/llm/test", {"provider": "demo"})
            self.assertEqual(code, 200)
            self.assertTrue(t_demo["ok"])
            code, t_nokey = invoke("POST", "/api/llm/test", {"provider": "openai", "api_key": ""})
            self.assertEqual(code, 200)
            self.assertFalse(t_nokey["ok"])

            # 3. Zero-account folder sync including PNG figure asset + pre-pull safety backup
            proj = ctx.store.get_project("ieee_conference")
            proj_dir = Path(str(proj["path"]))
            (proj_dir / "fig1.png").write_bytes(b"\x89PNG\r\n\x1a\nFAKEFIGDATA")
            vault_dir = tmp_path / "my_icloud_vault"
            code, push_r = invoke(
                "POST",
                "/api/projects/ieee_conference/sync",
                {"direction": "push", "vault_path": str(vault_dir)},
            )
            self.assertEqual(code, 200)
            self.assertTrue(push_r["ok"])
            self.assertTrue((vault_dir / "ieee_conference" / "fig1.png").exists())

            (proj_dir / "fig1.png").unlink()
            code, pull_r = invoke(
                "POST",
                "/api/projects/ieee_conference/sync",
                {"direction": "pull", "vault_path": str(vault_dir)},
            )
            self.assertEqual(code, 200)
            self.assertTrue((proj_dir / "fig1.png").exists())

            # 4. Real native Git sync (init, bind bare remote, commit & push, remote edit, pull!)
            bare_remote = tmp_path / "remote_paper.git"
            subprocess.run(["git", "init", "--bare", "-b", "main", str(bare_remote)], check=True, capture_output=True)

            code, g_init = invoke(
                "POST",
                "/api/projects/ieee_conference/git/init",
                {"remote_url": str(bare_remote), "branch": "main"},
            )
            self.assertEqual(code, 200)
            self.assertTrue(g_init["status"]["is_repo"])
            self.assertTrue((proj_dir / ".gitignore").exists())

            code, g_push = invoke(
                "POST",
                "/api/projects/ieee_conference/git/push",
                {"message": "Initial paper commit"},
            )
            self.assertEqual(code, 200)
            self.assertTrue(g_push["committed"])
            self.assertTrue(g_push["pushed"])

            # Simulate collaborator / other Mac pushing a new commit to the bare remote
            other_mac = tmp_path / "other_mac"
            subprocess.run(["git", "clone", str(bare_remote), str(other_mac)], check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Other Mac"], cwd=str(other_mac), check=True)
            subprocess.run(["git", "config", "user.email", "other@example.com"], cwd=str(other_mac), check=True)
            (other_mac / "notes.txt").write_text("synced from other mac\n", encoding="utf-8")
            subprocess.run(["git", "add", "notes.txt"], cwd=str(other_mac), check=True)
            subprocess.run(["git", "commit", "-m", "Add notes from Mac 2"], cwd=str(other_mac), check=True, capture_output=True)
            subprocess.run(["git", "push", "origin", "main"], cwd=str(other_mac), check=True, capture_output=True)

            # Pull into Hachimitex project!
            code, g_pull = invoke("POST", "/api/projects/ieee_conference/git/pull", {})
            self.assertEqual(code, 200)
            self.assertTrue(g_pull["ok"])
            self.assertTrue((proj_dir / "notes.txt").exists())
            self.assertIn("synced from other mac", (proj_dir / "notes.txt").read_text(encoding="utf-8"))

    def test_15_cross_platform_pdf_raster_and_win_compat(self) -> None:
        """Verify Windows/cross-platform PNG IHDR point sizing, non-PDFKit rendering, and win_app syntax."""
        import struct

        # 1. Pure-stdlib PNG IHDR reader yields exact PDF Big Point dimensions at scale=2.0
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "page_1.png"
            # Minimal valid PNG header (8-byte sig + IHDR chunk length/type + 1224x1584 dims)
            p.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 1224, 1584))
            self.assertEqual(_read_png_dimensions(p), (1224, 1584))
            meta = _build_pages_meta_from_pngs([p], scale=2.0, renderer="ghostscript:mgs")
            self.assertEqual(meta["page_count"], 1)
            self.assertEqual(meta["pages"][0]["pt_width"], 612.0)
            self.assertEqual(meta["pages"][0]["pt_height"], 792.0)

        # 2. detect_engines includes git and synctex
        eng = detect_engines()
        self.assertIn("git", eng)
        self.assertIn("synctex", eng)
        self.assertIsNotNone(eng["git"])

        # 3. Verify Windows desktop shell compiles cleanly
        win_app_path = ROOT / "desktop" / "win_app.py"
        self.assertTrue(win_app_path.exists())
        compile(win_app_path.read_text(encoding="utf-8"), str(win_app_path), "exec")

    def test_16_paginated_preview_synctex_fallback_and_range_http(self) -> None:
        """Verify rotated-page PDFKit rendering, SyncTeX nearby-line fallback, default project order, and HTTP Range/no-store."""
        import io

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctx_blank = AppContext(ROOT, tmp_path / "appdata_blank", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            # Default fresh-install workspace starts completely blank (Overleaf-style)
            self.assertEqual(ctx_blank.store.list_projects(), [])
            ctx = AppContext(ROOT, tmp_path / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None, seed_demos=True)
            # When optional demos are seeded, ieee_conference comes first
            projects = ctx.store.list_projects()
            self.assertEqual(projects[0]["id"], "ieee_conference")

            # Compile a document containing comment/blank/label lines AND a 90-degree rotated landscape page
            pdir = tmp_path / "rot_proj"
            pdir.mkdir()
            src = (
                "\\documentclass{article}\n"
                "\\usepackage{pdflscape}\n"
                "% Comment in preamble\n"
                "\\begin{document}\n"
                "\\section{Portrait Section}\n"
                "\\label{sec:portrait}\n"
                "\n"
                "% Comment between paragraphs\n"
                "\n"
                "This is a portrait paragraph on page one.\n"
                "\\begin{landscape}\n"
                "\\section{Landscape Table}\n"
                "Rotated landscape content on page two.\n"
                "\\end{landscape}\n"
                "\\end{document}\n"
            )
            (pdir / "main.tex").write_text(src, encoding="utf-8")
            res = compile_tex(
                src,
                pdir,
                ctx.build_root,
                "main.tex",
                "pdflatex",
                False,
                "src",
                PDFRENDER_BIN if PDFRENDER_BIN.exists() else None,
            )
            self.assertTrue(res["success"])
            self.assertTrue(res["has_synctex"])
            pages = res["pages"]["pages"]
            self.assertEqual(len(pages), 2)
            # Page 1 is portrait (612x792), Page 2 is rotated 90 deg landscape (792x612)
            self.assertGreater(pages[0]["pt_height"], pages[0]["pt_width"])
            self.assertGreater(pages[1]["pt_width"], pages[1]["pt_height"])

            # Forward sync on preamble line 3, blank line 7, and comment line 8 should all resolve via nearby fallback!
            bdir = ctx.build_root / res["build_id"]
            for ln in (3, 6, 7, 8, 10, 13):
                fs = forward_sync(bdir, "main.tex", ln, 1)
                self.assertTrue(fs["ok"], f"Forward sync should succeed on line {ln}: {fs}")
                self.assertTrue(len(fs["boxes"]) >= 1)

            # Verify HTTP HEAD, Range (206), and Cache-Control: no-store on page PNG
            handler_cls = make_handler(ctx)

            def invoke_raw(method: str, path: str, extra_headers: str = ""):
                req = f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n{extra_headers}\r\n".encode("utf-8")

                class _FakeSocket:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSocket(req)
                handler_cls(sock, ("127.0.0.1", 0), None)
                head, _, body = sock._out.getvalue().partition(b"\r\n\r\n")
                head_text = head.decode("utf-8", errors="replace")
                status = int(head_text.splitlines()[0].split()[1])
                return status, head_text, body

            bid = res["build_id"]
            st_head, h_head, b_head = invoke_raw("HEAD", f"/api/build/{bid}/pdf")
            self.assertEqual(st_head, 200)
            self.assertEqual(b_head, b"")
            self.assertIn("Accept-Ranges: bytes", h_head)

            st_rng, h_rng, b_rng = invoke_raw("GET", f"/api/build/{bid}/pdf", "Range: bytes=0-7\r\n")
            self.assertEqual(st_rng, 206)
            self.assertEqual(len(b_rng), 8)
            self.assertTrue(b_rng.startswith(b"%PDF-"))
            self.assertIn("Content-Range: bytes 0-7/", h_rng)

            st_png, h_png, b_png = invoke_raw("GET", f"/api/build/{bid}/page/2.png?v=12345")
            self.assertEqual(st_png, 200)
            self.assertTrue(b_png.startswith(b"\x89PNG"))
            self.assertIn("Cache-Control: no-store", h_png)

    def test_17_github_oauth_auto_repo_and_cross_device_clone(self) -> None:
        """End-to-end verification of GitHub OAuth Device Flow, auto-create private repo + push, and second-machine clone."""
        import base64
        import io
        import subprocess
        from unittest import mock

        # 1. Pure helper tests: repo slug sanitization & secure GIT_CONFIG_COUNT header injection
        self.assertEqual(sanitize_repo_name("IEEE 顶会双栏论文 (IEEEtran)", "ieee_conference"), "hachimitex-ieee-ieeetran")
        self.assertEqual(sanitize_repo_name("我的博士论文", "local_a1b2c3"), "hachimitex-local_a1b2c3")
        env_gh = build_github_git_env({}, "gho_secret_token", "https://github.com/alice/hachimitex-paper.git")
        self.assertEqual(env_gh["GIT_CONFIG_COUNT"], "1")
        self.assertEqual(env_gh["GIT_CONFIG_KEY_0"], "http.https://github.com/.extraheader")
        expected_b64 = base64.b64encode(b"x-access-token:gho_secret_token").decode("ascii")
        self.assertEqual(env_gh["GIT_CONFIG_VALUE_0"], f"AUTHORIZATION: basic {expected_b64}")
        # Never send GitHub token to non-GitHub remotes (e.g. Gitee / Overleaf)
        env_other = build_github_git_env({}, "gho_secret_token", "https://gitee.com/alice/paper.git")
        self.assertNotIn("GIT_CONFIG_COUNT", env_other)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bare_dir = tmp_path / "mock_github_bare"
            bare_dir.mkdir()
            created_repos: dict = {}
            poll_calls = {"n": 0}

            def fake_http_json(url, method="GET", headers=None, json_body=None, form_body=None, timeout=18):
                # OAuth Device Flow start
                if url.endswith("/login/device/code") and method == "POST":
                    return 200, {
                        "device_code": "dev_code_xyz",
                        "user_code": "HACH-2027",
                        "verification_uri": "https://github.com/login/device",
                        "expires_in": 900,
                        "interval": 5,
                    }
                # OAuth Device Flow poll (1st call pending, 2nd call authorized)
                if url.endswith("/login/oauth/access_token") and method == "POST":
                    poll_calls["n"] += 1
                    if poll_calls["n"] == 1:
                        return 200, {"error": "authorization_pending"}
                    return 200, {"access_token": "gho_mock_valid_token_9999", "token_type": "bearer", "scope": "repo,read:user"}
                # Require valid Bearer token for API calls
                auth = (headers or {}).get("Authorization", "")
                if auth != "Bearer gho_mock_valid_token_9999":
                    return 401, {"message": "Bad credentials"}
                if url.endswith("/user") and method == "GET":
                    return 200, {
                        "id": 42,
                        "login": "alice-research",
                        "name": "Alice Zhang",
                        "email": "alice@lab.edu",
                        "avatar_url": "https://avatars.githubusercontent.com/u/42",
                        "html_url": "https://github.com/alice-research",
                    }
                if url.endswith("/user/repos") and method == "POST":
                    rname = str((json_body or {}).get("name") or "hachimitex-paper")
                    if rname in created_repos:
                        return 422, {"message": "Repository creation failed: name already exists"}
                    bare_path = bare_dir / f"{rname}.git"
                    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare_path)], check=True, capture_output=True)
                    repo_obj = {
                        "id": 100 + len(created_repos),
                        "name": rname,
                        "full_name": f"alice-research/{rname}",
                        "owner": {"login": "alice-research"},
                        "private": bool((json_body or {}).get("private", True)),
                        "description": str((json_body or {}).get("description") or ""),
                        "clone_url": str(bare_path),  # real local bare git repo for end-to-end push & clone!
                        "html_url": f"https://github.com/alice-research/{rname}",
                        "default_branch": "main",
                        "updated_at": "2027-01-01T17:30:00Z",
                        "size": 10,
                        "topics": [],
                    }
                    created_repos[rname] = repo_obj
                    return 201, repo_obj
                if "/topics" in url and method == "PUT":
                    for rname, robj in created_repos.items():
                        if f"/{rname}/topics" in url:
                            robj["topics"] = list((json_body or {}).get("names") or [])
                    return 200, {"names": (json_body or {}).get("names") or []}
                if "/user/repos?" in url and method == "GET":
                    return 200, {"items": list(created_repos.values())}
                return 404, {"message": f"Not mocked: {method} {url}"}

            # Machine 1 (e.g. Mac): OAuth Device Login -> Auto-Create Private Repo -> Initial Push
            ctx_mac = AppContext(ROOT, tmp_path / "mac_data", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None, seed_demos=True)
            handler_cls = make_handler(ctx_mac)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                ).encode("utf-8")

                class _FakeSocket:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSocket(req_head + raw_body)
                handler_cls(sock, ("127.0.0.1", 0), None)
                head, _, payload = sock._out.getvalue().partition(b"\r\n\r\n")
                status_code = int(head.splitlines()[0].decode().split()[1])
                return status_code, json.loads(payload.decode())

            with mock.patch("engine.github_sync._http_json", side_effect=fake_http_json):
                # Start OAuth Device Flow
                c, start_res = invoke("POST", "/api/github/oauth/start", {"client_id": "Ov23liTestClientId"})
                self.assertEqual(c, 200)
                self.assertEqual(start_res["user_code"], "HACH-2027")

                # First poll -> pending
                c, p1 = invoke("POST", "/api/github/oauth/poll", {"client_id": "Ov23liTestClientId", "device_code": "dev_code_xyz"})
                self.assertEqual(c, 200)
                self.assertEqual(p1["status"], "pending")

                # Second poll -> authorized + profile persisted (and raw token never leaked via GET /api/github/status!)
                c, p2 = invoke("POST", "/api/github/oauth/poll", {"client_id": "Ov23liTestClientId", "device_code": "dev_code_xyz"})
                self.assertEqual(c, 200)
                self.assertEqual(p2["status"], "authorized")
                self.assertEqual(p2["github"]["login"], "alice-research")

                c, st = invoke("GET", "/api/github/status")
                self.assertEqual(c, 200)
                self.assertTrue(st["logged_in"])
                self.assertNotIn("gho_mock_valid_token_9999", json.dumps(st))

                # Auto-create private sync repo for `ieee_conference` & perform initial push!
                c, cr = invoke(
                    "POST",
                    "/api/projects/ieee_conference/github/create-and-sync",
                    {"repo_name": "hachimitex-ieee-2027", "private": True},
                )
                self.assertEqual(c, 200)
                self.assertTrue(cr["ok"])
                self.assertTrue(cr["repo"]["private"])
                self.assertTrue(cr["repo"]["is_hachimitex"])
                self.assertTrue(cr["push_result"]["pushed"])
                self.assertEqual(cr["repo"]["full_name"], "alice-research/hachimitex-ieee-2027")

                # Verify .git/config does NOT contain the GitHub token in plaintext!
                ieee_dir = Path(str(ctx_mac.store.get_project("ieee_conference")["path"]))
                git_cfg = (ieee_dir / ".git" / "config").read_text(encoding="utf-8")
                self.assertNotIn("gho_mock_valid_token_9999", git_cfg)

                # List repos -> shows our new repo marked as already linked locally on Machine 1
                c, rlist = invoke("GET", "/api/github/repos")
                self.assertEqual(c, 200)
                self.assertEqual(len(rlist["repos"]), 1)
                self.assertEqual(rlist["repos"][0]["local_project_id"], "ieee_conference")

                # Machine 2 (e.g. fresh Windows PC): sign in with same GitHub account & clone from Cloud Library!
                ctx_win = AppContext(ROOT, tmp_path / "win_data", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
                ctx_win.store.save_github_session(
                    "gho_mock_valid_token_9999",
                    {"login": "alice-research", "name": "Alice Zhang", "email": "alice@lab.edu"},
                    auth_method="oauth_device",
                )
                win_repos = ctx_win.store.github_list_repos()["repos"]
                self.assertEqual(len(win_repos), 1)
                self.assertIsNone(win_repos[0]["local_project_id"])

                clone_res = ctx_win.store.github_clone_repo(
                    clone_url=win_repos[0]["clone_url"],
                    repo_name=win_repos[0]["name"],
                    display_name="IEEE 2027 Cloned",
                )
                self.assertTrue(clone_res["ok"])
                self.assertFalse(clone_res["already_exists"])
                cloned_proj = clone_res["project"]
                self.assertEqual(cloned_proj["main_file"], "main.tex")
                cloned_main = Path(str(cloned_proj["path"])) / "main.tex"
                self.assertTrue(cloned_main.exists())
                self.assertIn("IEEEtran", cloned_main.read_text(encoding="utf-8"))

                # Second clone call recognizes existing local project cleanly
                clone_again = ctx_win.store.github_clone_repo(
                    clone_url=win_repos[0]["clone_url"],
                    repo_name=win_repos[0]["name"],
                )
                self.assertTrue(clone_again["already_exists"])
                self.assertEqual(clone_again["project"]["id"], cloned_proj["id"])

                # Logout clears session cleanly while preserving client_id
                c, lo = invoke("POST", "/api/github/logout", {})
                self.assertEqual(c, 200)
                self.assertFalse(lo["github"]["logged_in"])
                self.assertEqual(lo["github"]["client_id"], "Ov23liTestClientId")

    def test_18_github_one_click_web_oauth_pkce_callback(self) -> None:
        """End-to-end verification of zero-device-code 1-click GitHub Web OAuth + PKCE S256 callback."""
        import base64
        import hashlib
        import io
        from unittest import mock
        from urllib.parse import parse_qs, urlparse

        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(ROOT, Path(tmp) / "web_oauth_data", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            ctx.server_port = 51923
            handler_cls = make_handler(ctx)

            def invoke_raw(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:51923\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                ).encode("utf-8")

                class _FakeSocket:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSocket(req_head + raw_body)
                handler_cls(sock, ("127.0.0.1", 0), None)
                head, _, payload = sock._out.getvalue().partition(b"\r\n\r\n")
                status_code = int(head.splitlines()[0].decode().split()[1])
                return status_code, payload

            captured_challenge = {"val": ""}

            def fake_http_json(url, method="GET", headers=None, json_body=None, form_body=None, timeout=18):
                if url == "https://hachimitex-oauth.example.workers.dev/exchange" and method == "POST":
                    verifier = str((json_body or {}).get("code_verifier") or "")
                    computed = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
                    self.assertEqual(computed, captured_challenge["val"], "PKCE S256 verifier must match challenge!")
                    self.assertEqual((json_body or {}).get("code"), "gh_temp_code_777")
                    return 200, {"access_token": "gho_web_pkce_token_888", "token_type": "bearer", "scope": "repo,read:user"}
                if url.endswith("/user") and method == "GET":
                    self.assertEqual((headers or {}).get("Authorization"), "Bearer gho_web_pkce_token_888")
                    return 200, {"id": 99, "login": "bob-latex", "name": "Bob Li", "email": "bob@uni.edu", "avatar_url": ""}
                return 404, {"message": f"Unexpected URL: {url}"}

            with mock.patch("engine.github_sync._http_json", side_effect=fake_http_json):
                # 1. Start 1-click Web OAuth -> builds GitHub authorize URL with PKCE S256 & encoded port
                code, raw = invoke_raw(
                    "POST",
                    "/api/github/oauth/web/start",
                    {
                        "client_id": "Ov23liWebApp01",
                        "oauth_proxy_url": "https://hachimitex-oauth.example.workers.dev",
                        "open_browser": False,
                    },
                )
                self.assertEqual(code, 200)
                start_res = json.loads(raw.decode())
                auth_parsed = urlparse(start_res["authorize_url"])
                auth_qs = parse_qs(auth_parsed.query)
                self.assertEqual(auth_qs["client_id"][0], "Ov23liWebApp01")
                self.assertEqual(auth_qs["redirect_uri"][0], "https://hachimitex-oauth.example.workers.dev/callback")
                self.assertEqual(auth_qs["code_challenge_method"][0], "S256")
                captured_challenge["val"] = auth_qs["code_challenge"][0]

                state_val = start_res["state"]
                decoded = decode_oauth_state(state_val)
                self.assertIsNotNone(decoded)
                self.assertEqual(decoded["port"], 51923)

                # 2. Before browser clicks Authorize -> status is pending
                code, raw = invoke_raw("GET", f"/api/github/oauth/web/status?state={state_val}")
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(raw.decode())["status"], "pending")

                # 3. Forged state (CSRF) rejected cleanly with 400
                code, _ = invoke_raw("GET", "/api/github/oauth/callback?code=evil&state=forged_state")
                self.assertEqual(code, 400)

                # 4. Real Worker -> localhost callback completes PKCE exchange & renders Apple success HTML page
                code, html_bytes = invoke_raw("GET", f"/api/github/oauth/callback?code=gh_temp_code_777&state={state_val}")
                self.assertEqual(code, 200)
                html_str = html_bytes.decode("utf-8")
                self.assertIn("@bob-latex", html_str)
                self.assertIn("/static/assets/icon.png", html_str)

                # 5. Desktop UI poll sees authorized immediately + preserves oauth_proxy_url across logout
                code, raw = invoke_raw("GET", f"/api/github/oauth/web/status?state={state_val}")
                self.assertEqual(code, 200)
                st_res = json.loads(raw.decode())
                self.assertEqual(st_res["status"], "authorized")
                self.assertEqual(st_res["github"]["login"], "bob-latex")
                self.assertEqual(st_res["github"]["oauth_proxy_url"], "https://hachimitex-oauth.example.workers.dev")

    def test_19_submission_zip_exporter_and_comment_stripping(self) -> None:
        """Verify safe LaTeX comment stripping (preserving \\% and verbatim) and clean arXiv .zip export with .bbl."""
        import zipfile

        sample = (
            "% Secret author todo note\n"
            "\\documentclass{article}\n"
            "\\begin{document}\n"
            "Accuracy reached 99.5\\% on test set. % private comment to strip\n"
            "\\begin{verbatim}\n"
            "keep % inside verbatim literally!\n"
            "\\end{verbatim}\n"
            "\\end{document}\n"
        )
        cleaned = strip_latex_comments(sample)
        self.assertNotIn("Secret author todo", cleaned)
        self.assertNotIn("private comment", cleaned)
        self.assertIn("99.5\\%", cleaned)
        self.assertIn("keep % inside verbatim literally!", cleaned)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pdir = tmp_path / "arxiv_proj"
            (pdir / "figures").mkdir(parents=True)
            (pdir / ".git").mkdir()
            (pdir / ".git" / "config").write_text("secret", encoding="utf-8")
            (pdir / "main.tex").write_text(sample, encoding="utf-8")
            (pdir / "main.aux").write_text("junk aux", encoding="utf-8")
            (pdir / "main.pdf").write_bytes(b"%PDF-output-skip")
            (pdir / "figures" / "arch.pdf").write_bytes(b"%PDF-figure-keep")
            (pdir / "refs.bib").write_text("@article{k, title={T}}\n", encoding="utf-8")

            bdir = tmp_path / "build"
            bdir.mkdir()
            (bdir / "main.bbl").write_text("\\begin{thebibliography}{1}\\end{thebibliography}\n", encoding="utf-8")

            res = export_submission_zip(
                project_dir=pdir,
                export_dir=tmp_path / "exports",
                project_name="ICML2027",
                main_file="main.tex",
                build_dir=bdir,
                strip_comments=True,
                include_bbl=True,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["included_bbl"])
            self.assertEqual(res["stripped_tex_count"], 1)

            with zipfile.ZipFile(res["zip_path"], "r") as zf:
                names = set(zf.namelist())
                self.assertIn("main.tex", names)
                self.assertIn("main.bbl", names)
                self.assertIn("refs.bib", names)
                self.assertIn("figures/arch.pdf", names)
                self.assertNotIn("main.aux", names)
                self.assertNotIn("main.pdf", names)
                self.assertNotIn(".git/config", names)
                zipped_tex = zf.read("main.tex").decode("utf-8")
                self.assertNotIn("Secret author todo", zipped_tex)
                self.assertIn("99.5\\%", zipped_tex)
            # Original disk file must remain untouched!
            self.assertIn("Secret author todo", (pdir / "main.tex").read_text(encoding="utf-8"))

    def test_20_image_upload_export_zip_http_and_auto_sync_prefs(self) -> None:
        """Verify clipboard image upload API, export-zip HTTP download, and auto-sync setting persistence."""
        import base64
        import io

        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(ROOT, Path(tmp) / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None, seed_demos=True)
            handler_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                ).encode("utf-8")

                class _FakeSocket:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSocket(req_head + raw_body)
                handler_cls(sock, ("127.0.0.1", 0), None)
                head, _, payload = sock._out.getvalue().partition(b"\r\n\r\n")
                status_code = int(head.splitlines()[0].decode().split()[1])
                return status_code, payload

            # 1. Auto-sync settings default to True and persist cleanly
            code, raw = invoke("GET", "/api/settings")
            self.assertEqual(code, 200)
            s0 = json.loads(raw.decode())
            self.assertTrue(s0["sync"]["auto_sync_on_compile"])
            self.assertTrue(s0["sync"]["auto_pull_on_open"])

            code, raw = invoke("PUT", "/api/settings", {"sync": {"auto_sync_on_compile": False}})
            self.assertEqual(code, 200)
            self.assertFalse(json.loads(raw.decode())["sync"]["auto_sync_on_compile"])

            # 2. Clipboard image upload into figures/ with deduplicated filename
            tiny_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
            b64_url = "data:image/png;base64," + base64.b64encode(tiny_png).decode("ascii")
            code, raw = invoke(
                "POST",
                "/api/projects/ieee_conference/upload-image",
                {"data_base64": b64_url, "ext": "png", "filename": "curve.png"},
            )
            self.assertEqual(code, 200)
            up = json.loads(raw.decode())
            self.assertEqual(up["rel_path"], "figures/curve.png")
            proj_dir = Path(str(ctx.store.get_project("ieee_conference")["path"]))
            self.assertEqual((proj_dir / "figures" / "curve.png").read_bytes(), tiny_png)

            # 3. Export clean .zip over HTTP and verify download endpoint returns valid PK zip
            code, raw = invoke(
                "POST",
                "/api/projects/ieee_conference/export-zip",
                {"strip_comments": True, "include_bbl": False, "reveal": False},
            )
            self.assertEqual(code, 200)
            exp = json.loads(raw.decode())
            self.assertTrue(exp["ok"])
            self.assertIn("figures/curve.png", exp["files"])

            code, zip_bytes = invoke("GET", exp["download_url"])
            self.assertEqual(code, 200)
            self.assertTrue(zip_bytes.startswith(b"PK"))

    def test_21_python_synctex_fallback_and_bundled_tectonic_discovery(self) -> None:
        """Pure-Python .synctex.gz parser works with zero synctex CLI, and bundled tectonic is auto-discovered."""
        import os
        import stat
        from unittest import mock
        from engine.synctex import forward_sync, inverse_sync

        # 1. Bundled tectonic discovery via HACHIMITEX_BUNDLED_BIN_DIR
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            fake_tec = bin_dir / ("tectonic.exe" if sys.platform == "win32" else "tectonic")
            fake_tec.write_text("#!/bin/sh\necho tectonic 0.17.0\n", encoding="utf-8")
            fake_tec.chmod(fake_tec.stat().st_mode | stat.S_IXUSR)
            with mock.patch.dict(os.environ, {"HACHIMITEX_BUNDLED_BIN_DIR": str(bin_dir)}):
                eng = detect_engines()
                self.assertEqual(eng.get("synctex_builtin"), "python")
                self.assertIsNotNone(eng.get("tectonic"))
                self.assertEqual(Path(str(eng.get("tectonic_bundled"))).resolve(), fake_tec.resolve())

        # 2. Pure-Python SyncTeX fallback (monkeypatch find_synctex_bin -> None)
        engines = detect_engines()
        if not (engines.get("xelatex") or engines.get("pdflatex")):
            self.skipTest("No TeX engine installed to generate .synctex.gz")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proj_dir = tmp_path / "proj"
            build_root = tmp_path / "builds"
            proj_dir.mkdir()
            src = (
                "\\documentclass{article}\n"
                "\\begin{document}\n"
                "First line of pure python synctex verification.\n\n"
                "Second paragraph on line five for inverse check.\n"
                "\\end{document}\n"
            )
            (proj_dir / "main.tex").write_text(src, encoding="utf-8")
            res = compile_tex(
                src,
                proj_dir,
                build_root,
                main_filename="main.tex",
                engine_pref="pdflatex" if engines.get("pdflatex") else "xelatex",
                auto_inject_packages=False,
                pdfrender_bin=PDFRENDER_BIN if PDFRENDER_BIN.exists() else None,
            )
            self.assertTrue(res["has_pdf"])
            self.assertTrue(res["has_synctex"])
            bdir = Path(str(res["pdf_path"])).parent

            with mock.patch("engine.synctex.find_synctex_bin", return_value=None):
                fwd = forward_sync(bdir, "main.tex", 3, 1)
                self.assertTrue(fwd["ok"], f"Python forward_sync failed: {fwd}")
                self.assertEqual(fwd["page"], 1)
                self.assertTrue(len(fwd["boxes"]) >= 1)
                b0 = fwd["boxes"][0]

                inv = inverse_sync(bdir, 1, float(b0["h"]) + 12.0, float(b0["v"]) - 2.0)
                self.assertTrue(inv["ok"], f"Python inverse_sync failed: {inv}")
                self.assertEqual(inv["file"], "main.tex")
                self.assertIn(int(inv["line"]), (3, 4))

    def test_22_hot_updater_and_override_finder(self) -> None:
        """Verify semantic versioning, atomic hot-update install/rollback, win_app override finder, and update HTTP APIs."""
        import importlib.util
        import io
        import time
        import zipfile
        from engine.version import APP_VERSION, is_newer_version, parse_version
        from engine.updater import apply_hot_update_bytes, get_override_dir, read_override_version

        # 1. Version parsing and comparison
        self.assertEqual(parse_version("v0.3.5"), (0, 3, 5))
        self.assertEqual(parse_version("1.2.10-beta"), (1, 2, 10))
        self.assertTrue(is_newer_version("0.3.6", "0.3.5"))
        self.assertFalse(is_newer_version("0.3.5", "0.3.5"))
        self.assertFalse(is_newer_version("0.3.4", "0.3.5"))

        def make_hot_zip(version: str, bad_syntax: bool = False, omit_ui: bool = False) -> bytes:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("VERSION", f"{version}\n")
                zf.writestr("engine/__init__.py", "")
                zf.writestr("engine/version.py", f'APP_VERSION = "{version}"\n')
                zf.writestr(
                    "engine/server.py",
                    "def broken(:\n" if bad_syntax else "SERVER_MARKER = True\n",
                )
                if not omit_ui:
                    zf.writestr("ui/index.html", "<!doctype html><title>Hachimitex</title>")
                    zf.writestr("ui/app.js", "console.log('ok');")
                    zf.writestr("ui/reference.js", "window.HACHIMITEX_REF = {};")
                    zf.writestr("ui/styles.css", "body{}")
            return buf.getvalue()

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "appdata"
            data_dir.mkdir(parents=True, exist_ok=True)

            # 2. Valid hot-update installs atomically into data_dir/app_override
            res_ok = apply_hot_update_bytes(make_hot_zip("9.9.1"), data_dir, expected_version="9.9.1")
            self.assertTrue(res_ok["ok"])
            self.assertEqual(res_ok["installed_version"], "9.9.1")
            self.assertEqual(read_override_version(data_dir), "9.9.1")
            self.assertTrue((get_override_dir(data_dir) / "engine" / "server.py").is_file())

            # 3. Broken Python syntax in a newer zip is rejected AND preserves previous v9.9.1 override!
            with self.assertRaises(SyntaxError):
                apply_hot_update_bytes(make_hot_zip("9.9.2", bad_syntax=True), data_dir, expected_version="9.9.2")
            self.assertEqual(read_override_version(data_dir), "9.9.1")

            # 4. Incomplete zip missing UI is rejected AND preserves previous v9.9.1 override!
            with self.assertRaises(ValueError):
                apply_hot_update_bytes(make_hot_zip("9.9.3", omit_ui=True), data_dir, expected_version="9.9.3")
            self.assertEqual(read_override_version(data_dir), "9.9.1")

            # 5. win_app._activate_hot_override_if_newer activates strictly newer override & ignores older ones
            spec = importlib.util.spec_from_file_location("_test_win_app", ROOT / "desktop" / "win_app.py")
            assert spec and spec.loader
            win_app = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(win_app)

            old_meta = list(sys.meta_path)
            old_path = list(sys.path)
            try:
                active_root, finder = win_app._activate_hot_override_if_newer(ROOT, data_dir)
                self.assertIsNotNone(finder)
                self.assertEqual(active_root.resolve(), get_override_dir(data_dir).resolve())
                # Finder intercepts engine.version from app_override and ignores non-engine modules
                ov_spec = finder.find_spec("engine.version")
                self.assertIsNotNone(ov_spec)
                self.assertEqual(Path(str(ov_spec.origin)).resolve(), (get_override_dir(data_dir) / "engine" / "version.py").resolve())
                self.assertIsNone(finder.find_spec("json"))
            finally:
                sys.meta_path[:] = old_meta
                sys.path[:] = old_path

            # Older override (0.1.0 <= current APP_VERSION) must be ignored
            older_data = Path(tmp) / "appdata_old"
            older_data.mkdir()
            apply_hot_update_bytes(make_hot_zip("0.1.0"), older_data)
            active_old, finder_old = win_app._activate_hot_override_if_newer(ROOT, older_data)
            self.assertIsNone(finder_old)
            self.assertEqual(active_old.resolve(), ROOT.resolve())

            # 6. HTTP /api/status returns version and /api/update/relaunch invokes callback cleanly
            ctx = AppContext(ROOT, Path(tmp) / "srv_data", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            relaunch_called = []
            ctx.relaunch_callback = lambda: relaunch_called.append(True)
            handler_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                ).encode("utf-8")

                class _FakeSocket:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSocket(req_head + raw_body)
                handler_cls(sock, ("127.0.0.1", 0), None)
                head, _, payload = sock._out.getvalue().partition(b"\r\n\r\n")
                return int(head.splitlines()[0].decode().split()[1]), json.loads(payload.decode())

            code, st = invoke("GET", "/api/status")
            self.assertEqual(code, 200)
            self.assertEqual(st.get("version"), APP_VERSION)

            code, rl = invoke("POST", "/api/update/relaunch", {})
            self.assertEqual(code, 200)
            self.assertTrue(rl.get("relaunching"))
            time.sleep(0.35)
            self.assertTrue(relaunch_called)

    def test_23_api_binding_edge_cases_and_sanitization(self) -> None:
        """Verify BYOK key sanitization, cross-provider isolation on clear, URL/model normalization, Gemini header auth & <think> handling."""
        import io
        from unittest import mock
        from engine.keychain import sanitize_secret
        from engine.llm import LLMClient, LLMConfig

        # 1. Secret sanitization (Bearer prefix, quotes, newlines, zero-width space)
        self.assertEqual(sanitize_secret('  "Bearer sk-abc123\u200b\n"  '), "sk-abc123")
        self.assertEqual(sanitize_secret("Bearer AIzaSyTestKey\r\n"), "AIzaSyTestKey")

        # 2. URL & model normalization
        cfg_oa = LLMConfig(provider="custom", base_url="https://relay.example.com/v1/chat/completions/", model="gpt-4o-mini", api_key="sk-x")
        self.assertEqual(cfg_oa.effective_base_url(), "https://relay.example.com/v1")

        cfg_gem = LLMConfig(provider="gemini", model="models/gemini-2.5-flash", api_key="AIzaTest")
        self.assertEqual(cfg_gem.effective_model(), "gemini-2.5-flash")

        # 3. Key-to-provider mismatch & custom missing URL hints
        r_mis1 = LLMClient(LLMConfig(provider="deepseek", api_key="AIzaWrongProvider")).test_connection()
        self.assertFalse(r_mis1["ok"])
        self.assertIn("Google Gemini", str(r_mis1["message"]))

        r_mis2 = LLMClient(LLMConfig(provider="gemini", api_key="sk-wrong-provider")).test_connection()
        self.assertFalse(r_mis2["ok"])
        self.assertIn("AIza", str(r_mis2["message"]))

        r_cust = LLMClient(LLMConfig(provider="custom", api_key="sk-custom-key", base_url="")).test_connection()
        self.assertFalse(r_cust["ok"])
        self.assertIn("Base URL", str(r_cust["message"]))

        # 4. Gemini uses x-goog-api-key header (no ?key= query leak) and skips thought parts
        captured = {}
        def fake_post(self_client, url, payload, headers):
            captured["url"] = url
            captured["headers"] = headers
            return {
                "candidates": [{
                    "content": {
                        "parts": [
                            {"text": "internal thinking...", "thought": True},
                            {"text": "<think>plan</think>\n[\"你好，[[P0]]。\"]"},
                        ]
                    }
                }]
            }

        with mock.patch.object(LLMClient, "_http_post_json", fake_post):
            client = LLMClient(LLMConfig(provider="gemini", model="models/gemini-2.5-flash", api_key="Bearer AIzaHeaderOnly"))
            out, mode = client.translate_batch(["Hello, [[P0]]."], "en", "zh")
            self.assertNotIn("?key=", captured["url"])
            self.assertTrue(captured["url"].endswith("/models/gemini-2.5-flash:generateContent"))
            self.assertEqual(captured["headers"].get("x-goog-api-key"), "AIzaHeaderOnly")
            self.assertEqual(out, ["你好，[[P0]]。"])
            self.assertEqual(mode, "gemini:gemini-2.5-flash")

        # 5. Cross-provider isolation: clearing Gemini key does NOT hijack active DeepSeek or leak DeepSeek model into Gemini!
        with tempfile.TemporaryDirectory() as tmp:
            ctx = AppContext(ROOT, Path(tmp) / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            ctx.store.update_settings({
                "llm": {"provider": "gemini", "api_key": "AIzaOldGeminiKey"}
            })
            ctx.store.update_settings({
                "llm": {"provider": "deepseek", "model": "deepseek-reasoner", "base_url": "https://api.deepseek.com/v1", "api_key": "Bearer sk-ds-live-9999"}
            })
            # Clear Gemini while DeepSeek is active
            s_after_clear = ctx.store.update_settings({
                "llm": {"provider": "gemini", "clear_api_key": True, "switch_active": False}
            })
            self.assertEqual(s_after_clear["llm"]["provider"], "deepseek")
            self.assertTrue(s_after_clear["llm"]["profiles"]["deepseek"]["has_key"])
            self.assertFalse(s_after_clear["llm"]["profiles"]["gemini"]["has_key"])
            self.assertEqual(ctx.store.resolve_llm_secret("deepseek")["api_key"], "sk-ds-live-9999")

            # Switch to Gemini without specifying model -> must NOT inherit deepseek-reasoner!
            s_gem = ctx.store.update_settings({"llm": {"provider": "gemini", "api_key": "AIzaNewGeminiKey"}})
            self.assertEqual(s_gem["llm"]["provider"], "gemini")
            self.assertEqual(s_gem["llm"]["model"], "")
            self.assertEqual(ctx.store.resolve_llm_secret("gemini")["model"], "")
            self.assertEqual(ctx.store.resolve_llm_secret("gemini")["base_url"], "")

            # 6. Curated per-provider models exposed in /api/settings + live model fetching (/api/llm/models)
            self.assertTrue(len(s_gem["llm"]["profiles"]["deepseek"]["models"]) >= 2)
            self.assertTrue(len(s_gem["llm"]["profiles"]["gemini"]["models"]) >= 3)
            self.assertTrue(len(s_gem["llm"]["profiles"]["openai"]["models"]) >= 4)

            def fake_get(self_client, url, headers, timeout=12):
                if "/api/tags" in url:
                    return {"models": [{"name": "qwen2.5:14b"}, {"name": "deepseek-r1:7b"}]}
                if "googleapis.com" in url:
                    return {
                        "models": [
                            {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
                            {"name": "models/gemini-2.5-pro", "supportedGenerationMethods": ["generateContent"]},
                            {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
                        ]
                    }
                return {"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}, {"id": "text-embedding-3-small"}]}

            with mock.patch.object(LLMClient, "_http_get_json", fake_get):
                ol_res = LLMClient(LLMConfig(provider="ollama")).list_available_models()
                self.assertTrue(ol_res["ok"])
                self.assertEqual(ol_res["models"][0]["id"], "qwen2.5:14b")

                gm_res = LLMClient(LLMConfig(provider="gemini", api_key="AIzaLiveList")).list_available_models()
                self.assertTrue(gm_res["ok"])
                gm_ids = [m["id"] for m in gm_res["models"]]
                self.assertIn("gemini-2.5-flash", gm_ids)
                self.assertNotIn("text-embedding-004", gm_ids)

                ds_res = LLMClient(LLMConfig(provider="deepseek", api_key="sk-live-list")).list_available_models()
                self.assertTrue(ds_res["ok"])
                ds_ids = [m["id"] for m in ds_res["models"]]
                self.assertIn("deepseek-chat", ds_ids)
                self.assertNotIn("text-embedding-3-small", ds_ids)

    def test_24_single_workspace_repo_and_pdf_viewer(self) -> None:
        """Verify single hachimitex-workspace private repo flow (zero /user/repos scan), cross-device open, and /pdf-viewer.html."""
        import io
        import subprocess
        from unittest import mock
        from engine.github_sync import GitHubClient, WORKSPACE_MANIFEST_FILE, WORKSPACE_REPO_NAME

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # 1. Create a real bare remote simulating <owner>/hachimitex-workspace.git with initial main commit
            bare_ws = tmp_path / "hachimitex-workspace.git"
            subprocess.run(["git", "init", "--bare", "-b", "main", str(bare_ws)], check=True, capture_output=True)
            seed_dir = tmp_path / "seed_ws"
            subprocess.run(["git", "clone", str(bare_ws), str(seed_dir)], check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(seed_dir), check=True)
            subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=str(seed_dir), check=True)
            (seed_dir / "README.md").write_text("# Hachimitex Workspace\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=str(seed_dir), check=True)
            subprocess.run(["git", "commit", "-m", "init workspace"], cwd=str(seed_dir), check=True, capture_output=True)
            subprocess.run(["git", "push", "-u", "origin", "main"], cwd=str(seed_dir), check=True, capture_output=True)

            fake_repo = {
                "id": 999,
                "name": WORKSPACE_REPO_NAME,
                "full_name": f"alice/{WORKSPACE_REPO_NAME}",
                "owner": "alice",
                "private": True,
                "description": "Synced by Hachimitex — Dedicated Cloud Paper Workspace",
                "clone_url": str(bare_ws),
                "html_url": f"https://github.com/alice/{WORKSPACE_REPO_NAME}",
                "default_branch": "main",
                "created": False,
            }

            # Device 1 (Mac): sign in, add ieee_conference into single hachimitex-workspace repo!
            ctx1 = AppContext(ROOT, tmp_path / "device1", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None, seed_demos=True)
            ctx1.store.save_github_session("gho_fake_token_1234", {"login": "alice", "name": "Alice"})

            with mock.patch.object(GitHubClient, "ensure_workspace_repo", return_value=fake_repo), \
                 mock.patch.object(GitHubClient, "list_repos", side_effect=AssertionError("Must NEVER scan /user/repos!")), \
                 mock.patch.object(GitHubClient, "list_workspace_papers", return_value=[]):
                add_res = ctx1.store.github_add_project_to_workspace("ieee_conference", folder_name="ieee-paper")
                self.assertTrue(add_res["ok"])
                self.assertEqual(add_res["folder"], "ieee-paper")
                st1 = ctx1.store.git_status("ieee_conference")
                self.assertTrue(st1["is_workspace"])
                self.assertEqual(st1["workspace_folder"], "ieee-paper")
                self.assertTrue((ctx1.store.workspace_repo_dir / WORKSPACE_MANIFEST_FILE).is_file())

            # Device 2 (Windows): fresh appdata opens `ieee-paper` directly from the same single workspace repo!
            ctx2 = AppContext(ROOT, tmp_path / "device2", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            ctx2.store.save_github_session("gho_fake_token_1234", {"login": "alice", "name": "Alice"})

            with mock.patch.object(GitHubClient, "ensure_workspace_repo", return_value=fake_repo), \
                 mock.patch.object(GitHubClient, "list_repos", side_effect=AssertionError("Must NEVER scan /user/repos!")), \
                 mock.patch.object(
                     GitHubClient,
                     "list_workspace_papers",
                     return_value=[{"folder": "ieee-paper", "name": "IEEE 会议论文", "main_file": "main.tex", "file_count": 2, "has_tex": True}],
                 ):
                ws_info = ctx2.store.github_get_workspace(sync_local=True)
                self.assertTrue(ws_info["ok"])
                self.assertEqual(len(ws_info["papers"]), 1)
                self.assertIsNone(ws_info["papers"][0]["local_project_id"])

                open_res = ctx2.store.github_open_workspace_paper("ieee-paper", display_name="IEEE 会议论文")
                self.assertTrue(open_res["ok"])
                p2 = open_res["project"]
                self.assertTrue((Path(str(p2["path"])) / str(p2["main_file"])).is_file())

            # 3. Verify HTTP GET /pdf-viewer.html serves the pop-out PDF viewer cleanly
            handler_cls = make_handler(ctx1)
            raw_req = b"GET /pdf-viewer.html HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"

            class _FakeSocket:
                def __init__(self, payload: bytes) -> None:
                    self._in = io.BytesIO(payload)
                    self._out = io.BytesIO()

                def makefile(self, mode: str, *args, **kwargs):
                    return self._in if "r" in mode else self._out

                def sendall(self, data: bytes) -> None:
                    self._out.write(data)

                def close(self) -> None:
                    pass

            sock = _FakeSocket(raw_req)
            handler_cls(sock, ("127.0.0.1", 0), None)
            head, _, payload = sock._out.getvalue().partition(b"\r\n\r\n")
            self.assertEqual(int(head.splitlines()[0].decode().split()[1]), 200)
            self.assertIn(b"hachimitex_pdf_sync", payload)

    def test_25_pro_features_suite(self) -> None:
        """Verify all v0.4.0 pro features: 11 templates, health check, visual diff + latexdiff, Zotero, Vision OCR, multi-file, global search/replace, and comments."""
        import base64
        import io
        import sqlite3
        import struct
        import zlib
        from unittest import mock
        from engine.diff_tools import compute_visual_diff, generate_latexdiff_tex
        from engine.health_check import run_paper_health_check
        from engine.llm import LLMClient, LLMConfig
        from engine.templates import TEMPLATES
        from engine.zotero import read_external_bib_file, read_zotero_sqlite

        def make_png(w: int, h: int) -> bytes:
            ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
            def chunk(ctype: bytes, data: bytes) -> bytes:
                return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)
            raw = b"\x00" + b"\x00" * (w * 3)
            return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw * h)) + chunk(b"IEND", b"")

        # 1. Templates gallery metadata (>= 11 templates including multi-file CVPR)
        self.assertGreaterEqual(len(TEMPLATES), 11)
        self.assertIn("cvpr_paper", TEMPLATES)
        self.assertIn("neurips_paper", TEMPLATES)
        self.assertIn("beamer_slides", TEMPLATES)
        self.assertIn("rebuttal_letter", TEMPLATES)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctx = AppContext(ROOT, tmp_path / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            handler_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Type: application/json\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"\r\n"
                ).encode("utf-8")

                class _FakeSock:
                    def __init__(self) -> None:
                        self._in = io.BytesIO(req_head + raw_body)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSock()
                handler_cls(sock, ("127.0.0.1", 0), None)
                head, _, payload = sock._out.getvalue().partition(b"\r\n\r\n")
                status_code = int(head.splitlines()[0].decode().split()[1])
                return status_code, payload

            # Create multi-file CVPR project over HTTP
            code, raw = invoke("POST", "/api/projects/create", {"name": "CVPR_Test", "template_id": "cvpr_paper"})
            self.assertEqual(code, 200)
            proj = json.loads(raw.decode())["project"]
            pid = proj["id"]
            pdir = Path(str(proj["path"]))
            self.assertTrue((pdir / "sec" / "intro.tex").is_file())
            self.assertTrue((pdir / "sec" / "experiments.tex").is_file())

            # 2. Multi-file ops: mkdir, upload-file (low-res PNG), raw GET, rename, set-main, delete
            code, _ = invoke("POST", f"/api/projects/{pid}/mkdir", {"rel_path": "figures"})
            self.assertEqual(code, 200)
            tiny_png = make_png(200, 150)
            b64_png = "data:image/png;base64," + base64.b64encode(tiny_png).decode("ascii")
            code, raw = invoke("POST", f"/api/projects/{pid}/upload-file", {"rel_path": "figures/small.png", "data_base64": b64_png})
            self.assertEqual(code, 200)
            code, raw_img = invoke("GET", f"/api/projects/{pid}/raw?path=figures/small.png")
            self.assertEqual(code, 200)
            self.assertEqual(raw_img, tiny_png)

            code, _ = invoke("PUT", f"/api/projects/{pid}/file", {"path": "appendix.tex", "content": "\\documentclass{article}\\begin{document}App\\end{document}\n"})
            self.assertEqual(code, 200)
            code, raw = invoke("POST", f"/api/projects/{pid}/set-main", {"main_file": "appendix.tex"})
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(raw.decode())["project"]["main_file"], "appendix.tex")
            code, _ = invoke("POST", f"/api/projects/{pid}/set-main", {"main_file": "main.tex"})
            self.assertEqual(code, 200)
            code, raw = invoke("POST", f"/api/projects/{pid}/file/rename", {"old_path": "appendix.tex", "new_path": "sec/appendix.tex"})
            self.assertEqual(code, 200)
            self.assertTrue((pdir / "sec" / "appendix.tex").is_file())
            code, _ = invoke("POST", f"/api/projects/{pid}/file/delete", {"path": "sec/appendix.tex"})
            self.assertEqual(code, 200)
            self.assertFalse((pdir / "sec" / "appendix.tex").exists())

            # 3. Cross-file global search & replace-all (with automatic safety snapshot!)
            code, raw = invoke("POST", f"/api/projects/{pid}/search", {"query": "Reconstruction"})
            self.assertEqual(code, 200)
            sres = json.loads(raw.decode())
            self.assertGreaterEqual(sres["total_matches"], 1)

            code, raw = invoke("POST", f"/api/projects/{pid}/replace-all", {"query": "Reconstruction", "replacement": "Neural Synthesis"})
            self.assertEqual(code, 200)
            rres = json.loads(raw.decode())
            self.assertGreaterEqual(rres["total_replacements"], 1)
            self.assertIn("Neural Synthesis", (pdir / "main.tex").read_text(encoding="utf-8"))

            # 4. Pre-submission paper health check
            (pdir / "sec" / "intro.tex").write_text(
                "\\section{Introduction}\n"
                "See Fig.~\\ref{fig:missing} and \\cite{missing2027}.\n"
                "% TODO: finish ablation study\n"
                "Value is ??? here.\n"
                "\\begin{figure}\\label{fig:unused_lbl}\\end{figure}\n",
                encoding="utf-8",
            )
            fake_log = "Overfull \\hbox (24.5pt too wide) in paragraph at lines 12--15\n"
            hc = run_paper_health_check(pdir, "main.tex", compile_log=fake_log)
            cats = {i["category"] for i in hc["issues"]}
            self.assertIn("broken_ref", cats)
            self.assertIn("broken_cite", cats)
            self.assertIn("unused_label", cats)
            self.assertIn("draft", cats)
            self.assertIn("overfull", cats)
            self.assertIn("low_res_image", cats)
            self.assertLess(hc["score"], 85)

            code, raw = invoke("POST", f"/api/projects/{pid}/health-check", {"compile_log": fake_log})
            self.assertEqual(code, 200)
            self.assertLess(json.loads(raw.decode())["score"], 85)

            # 5. Visual diff + Python latexdiff fallback + /history + /diff HTTP
            old_tex = "\\documentclass{article}\n\\begin{document}\nOld sentence here.\nKeep line.\n\\end{document}\n"
            new_tex = "\\documentclass{article}\n\\begin{document}\nNew improved sentence here.\nKeep line.\nAdded conclusion.\n\\end{document}\n"
            vd = compute_visual_diff(old_tex, new_tex)
            self.assertGreaterEqual(vd["added_lines"], 2)
            self.assertGreaterEqual(vd["removed_lines"], 1)
            self.assertTrue(len(vd["hunks"]) >= 1)

            with mock.patch("engine.diff_tools.shutil.which", return_value=None):
                diff_tex, diff_eng = generate_latexdiff_tex(old_tex, new_tex)
                self.assertEqual(diff_eng, "builtin-pydiff")
                self.assertIn("\\DIFadd{", diff_tex)
                self.assertIn("\\DIFdel{", diff_tex)

            code, raw = invoke("GET", f"/api/projects/{pid}/history")
            self.assertEqual(code, 200)
            hist = json.loads(raw.decode())
            self.assertGreaterEqual(len(hist["snapshots"]), 1)
            snap_id = hist["snapshots"][0]["id"]
            code, raw = invoke("POST", f"/api/projects/{pid}/diff", {"source_kind": "snapshot", "ref_id": snap_id, "file": "main.tex"})
            self.assertEqual(code, 200)
            self.assertGreaterEqual(json.loads(raw.decode())["hunk_count"], 1)

            # 6. Non-intrusive SQLite comments + inline TODO scan
            code, raw = invoke("POST", f"/api/projects/{pid}/comments", {"file_path": "sec/intro.tex", "line": 2, "quote": "See Fig", "note": "补充消融实验对比"})
            self.assertEqual(code, 200)
            cid = json.loads(raw.decode())["comment"]["id"]
            code, raw = invoke("GET", f"/api/projects/{pid}/comments")
            self.assertEqual(code, 200)
            cdata = json.loads(raw.decode())
            self.assertEqual(len(cdata["comments"]), 1)
            self.assertGreaterEqual(len(cdata["inline_todos"]), 1)
            code, _ = invoke("POST", f"/api/projects/{pid}/comments/{cid}/toggle", {})
            self.assertEqual(code, 200)
            code, _ = invoke("POST", f"/api/projects/{pid}/comments/{cid}/delete", {})
            self.assertEqual(code, 200)
            code, raw = invoke("GET", f"/api/projects/{pid}/comments")
            self.assertEqual(len(json.loads(raw.decode())["comments"]), 0)

            # 7. Zotero SQLite safe reader & external .bib sync
            zot_db = tmp_path / "zotero.sqlite"
            zconn = sqlite3.connect(str(zot_db))
            zconn.executescript(
                """
                CREATE TABLE itemTypes (itemTypeID INTEGER PRIMARY KEY, typeName TEXT);
                CREATE TABLE items (itemID INTEGER PRIMARY KEY, itemTypeID INTEGER, dateModified TEXT);
                CREATE TABLE deletedItems (itemID INTEGER PRIMARY KEY);
                CREATE TABLE fields (fieldID INTEGER PRIMARY KEY, fieldName TEXT);
                CREATE TABLE itemDataValues (valueID INTEGER PRIMARY KEY, value TEXT);
                CREATE TABLE itemData (itemID INTEGER, fieldID INTEGER, valueID INTEGER);
                CREATE TABLE creators (creatorID INTEGER PRIMARY KEY, firstName TEXT, lastName TEXT);
                CREATE TABLE itemCreators (itemID INTEGER, creatorID INTEGER, orderIndex INTEGER);
                CREATE TABLE collections (collectionID INTEGER PRIMARY KEY, collectionName TEXT);
                CREATE TABLE collectionItems (collectionID INTEGER, itemID INTEGER);

                INSERT INTO itemTypes VALUES (1, 'conferencePaper');
                INSERT INTO items VALUES (10, 1, '2026-01-01 00:00:00');
                INSERT INTO fields VALUES (1, 'title'), (2, 'date'), (3, 'proceedingsTitle'), (4, 'extra');
                INSERT INTO itemDataValues VALUES (1, 'Deep Residual Learning'), (2, '2016'), (3, 'CVPR'), (4, 'Citation Key: he2016resnet');
                INSERT INTO itemData VALUES (10, 1, 1), (10, 2, 2), (10, 3, 3), (10, 4, 4);
                INSERT INTO creators VALUES (1, 'Kaiming', 'He');
                INSERT INTO itemCreators VALUES (10, 1, 0);
                INSERT INTO collections VALUES (1, 'Vision Backbones');
                INSERT INTO collectionItems VALUES (1, 10);
                """
            )
            zconn.commit()
            zconn.close()

            zres = read_zotero_sqlite(zot_db)
            self.assertTrue(zres["ok"])
            self.assertEqual(len(zres["entries"]), 1)
            self.assertEqual(zres["entries"][0]["key"], "he2016resnet")
            self.assertTrue(any(c["name"] == "Vision Backbones" for c in zres["collections"]))

            code, raw = invoke("POST", f"/api/projects/{pid}/zotero/sync", {"bib_file": "refs.bib", "entries": zres["entries"]})
            self.assertEqual(code, 200)
            sdata = json.loads(raw.decode())
            self.assertEqual(sdata["added"], 1)
            self.assertIn("he2016resnet", (pdir / "refs.bib").read_text(encoding="utf-8"))

            ext_bib = read_external_bib_file(pdir / "refs.bib")
            self.assertTrue(ext_bib["ok"])
            self.assertTrue(any(it["key"] == "he2016resnet" for it in ext_bib["entries"]))

            # 8. Vision OCR client tests (demo guard, DeepSeek text-only guard, mocked Gemini multimodal)
            demo_client = LLMClient(LLMConfig(provider="demo"))
            with self.assertRaises(RuntimeError) as ctx_demo:
                demo_client.vision_ocr(b64_png, mode="formula")
            self.assertIn("Gemini", str(ctx_demo.exception))

            ds_client = LLMClient(LLMConfig(provider="deepseek", api_key="sk-test", model="deepseek-chat"))
            with self.assertRaises(RuntimeError) as ctx_ds:
                ds_client.vision_ocr(b64_png, mode="formula")
            self.assertIn("DeepSeek", str(ctx_ds.exception))

            gem_client = LLMClient(LLMConfig(provider="gemini", api_key="AIza-fake", model="gemini-2.5-flash"))
            fake_gem_resp = {"candidates": [{"content": {"parts": [{"text": "```latex\n\\mathcal{L} = \\sum_{i=1}^{N} (y_i - \\hat{y}_i)^2\n```"}]}}]}
            with mock.patch.object(gem_client, "_http_post_json", return_value=fake_gem_resp):
                gem_ocr = gem_client.vision_ocr(b64_png, mode="formula")
                self.assertEqual(gem_ocr["latex"], "\\mathcal{L} = \\sum_{i=1}^{N} (y_i - \\hat{y}_i)^2")

    def test_26_ai_cursor_agent_suite(self) -> None:
        """Verify Module A ('Cursor for LaTeX'): streaming SSE + usage, @context slicing, Diff patches, anti-hallucination Related Work, ⌘I inline edit, multimodal image-to-code, and 3-round self-healing compile loop."""
        import base64
        import io
        from unittest import mock
        from engine.agent import (
            apply_patch_to_text,
            build_agent_context,
            extract_current_section,
            parse_patches,
            validate_citations_against_bib,
        )
        from engine.llm import LLMClient, LLMConfig

        # 1. Targeted @section slicing (only sends active section, never unrelated sections!)
        doc = (
            "\\documentclass{article}\n\\begin{document}\n"
            "\\section{Introduction}\nIntro content alpha.\n\n"
            "\\section{Method}\nMethod line 1.\nMethod line 2.\n\n"
            "\\section{Conclusion}\nFinal remarks.\n\\end{document}\n"
        )
        sec = extract_current_section(doc, cursor_line=6)
        self.assertEqual(sec["title"], "Method")
        self.assertIn("Method line 1.", str(sec["text"]))
        self.assertNotIn("Intro content alpha.", str(sec["text"]))
        self.assertNotIn("Final remarks.", str(sec["text"]))

        # 2. Patch parsing & exact + fuzzy application
        sample_reply = (
            "已优化该段学术表达：\n"
            '<hachimitex_patch file="main.tex" reason="润色 Method 句子">\n'
            "<<<SEARCH\n  Method line 1.\n===\nWe propose a principled formulation.\n>>>REPLACE\n"
            "</hachimitex_patch>"
        )
        patches = parse_patches(sample_reply, default_file="main.tex")
        self.assertEqual(len(patches), 1)
        self.assertEqual(patches[0]["reason"], "润色 Method 句子")
        updated, ok, how = apply_patch_to_text(doc, str(patches[0]["search"]), str(patches[0]["replace"]))
        self.assertTrue(ok)
        self.assertEqual(how, "fuzzy_lines")
        self.assertIn("We propose a principled formulation.", updated)

        # 3. Anti-hallucination citation gate strips fake keys while keeping real keys
        cleaned_tex, stripped = validate_citations_against_bib(
            "Prior work~\\cite{vaswani2017, fakeHallucinated2099} and \\cite{onlyFake2099} studied this.",
            {"vaswani2017"},
        )
        self.assertEqual(stripped, ["fakeHallucinated2099", "onlyFake2099"])
        self.assertIn("\\cite{vaswani2017}", cleaned_tex)
        self.assertNotIn("fakeHallucinated2099", cleaned_tex)
        self.assertNotIn("onlyFake2099", cleaned_tex)

        # 4. Streaming LLM client (mocked OpenAI + Gemini + Claude SSE with exact token usage)
        oa_client = LLMClient(LLMConfig(provider="deepseek", api_key="sk-fake", model="deepseek-chat"))
        oa_lines = [
            json.dumps({"choices": [{"delta": {"content": "<think>internal</think>Hello "}}]}),
            json.dumps({"choices": [{"delta": {"content": "LaTeX!"}}]}),
            json.dumps({"choices": [], "usage": {"prompt_tokens": 42, "completion_tokens": 11, "total_tokens": 53}}),
        ]
        with mock.patch.object(oa_client, "_http_post_sse_lines", return_value=iter(oa_lines)):
            evs = list(oa_client.chat_messages_stream("sys", [{"role": "user", "content": "hi"}]))
            text_out = "".join(str(v) for k, v in evs if k == "delta")
            usage = [v for k, v in evs if k == "usage"][0]
            self.assertEqual(text_out, "Hello LaTeX!")
            self.assertEqual(usage["total_tokens"], 53)
            self.assertFalse(usage["estimated"])

        gem_client = LLMClient(LLMConfig(provider="gemini", api_key="AIza-fake", model="gemini-2.5-flash"))
        gem_lines = [
            json.dumps({"candidates": [{"content": {"parts": [{"text": "Gemini "}]}}]}),
            json.dumps({
                "candidates": [{"content": {"parts": [{"text": "Streams!"}]}}],
                "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 9, "totalTokenCount": 39},
            }),
        ]
        with mock.patch.object(gem_client, "_http_post_sse_lines", return_value=iter(gem_lines)):
            evs = list(gem_client.chat_messages_stream("sys", [{"role": "user", "content": "hi"}]))
            self.assertEqual("".join(str(v) for k, v in evs if k == "delta"), "Gemini Streams!")
            self.assertEqual([v for k, v in evs if k == "usage"][0]["total_tokens"], 39)

        cl_client = LLMClient(LLMConfig(provider="claude", api_key="sk-ant-fake", model="claude-sonnet-4-5"))
        cl_lines = [
            json.dumps({"type": "message_start", "message": {"usage": {"input_tokens": 25}}}),
            json.dumps({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Claude OK"}}),
            json.dumps({"type": "message_delta", "usage": {"output_tokens": 7}}),
        ]
        with mock.patch.object(cl_client, "_http_post_sse_lines", return_value=iter(cl_lines)):
            evs = list(cl_client.chat_messages_stream("sys", [{"role": "user", "content": "hi"}]))
            self.assertEqual("".join(str(v) for k, v in evs if k == "delta"), "Claude OK")
            self.assertEqual([v for k, v in evs if k == "usage"][0]["total_tokens"], 32)

        # 5. HTTP SSE tests: Grounded Related Work Agent + Multimodal Image + ⌘I Inline Edit + 3-Round Autofix Loop
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctx = AppContext(ROOT, tmp_path / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None, seed_demos=True)
            handler_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Type: application/json\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"\r\n"
                ).encode("utf-8")

                class _FakeSock:
                    def __init__(self) -> None:
                        self._in = io.BytesIO(req_head + raw_body)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSock()
                handler_cls(sock, ("127.0.0.1", 0), None)
                head, _, payload = sock._out.getvalue().partition(b"\r\n\r\n")
                status_code = int(head.splitlines()[0].decode().split()[1])
                return status_code, payload

            def parse_sse(raw_bytes: bytes):
                events = []
                cur_ev = "message"
                for ln in raw_bytes.decode("utf-8", errors="replace").splitlines():
                    if ln.startswith("event:"):
                        cur_ev = ln[6:].strip()
                    elif ln.startswith("data:"):
                        events.append((cur_ev, json.loads(ln[5:].strip())))
                return events

            # 5a. Grounded Research Agent writes real paper to refs.bib & strips hallucinated cite key!
            fake_search_res = {
                "results": [
                    {
                        "title": "Attention Is All You Need",
                        "authors": ["Ashish Vaswani", "Noam Shazeer"],
                        "year": "2017",
                        "venue": "NeurIPS",
                        "doi": "10.48550/arXiv.1706.03762",
                        "url": "https://arxiv.org/abs/1706.03762",
                        "cite_key": "vaswani2017attention",
                        "bibtex": "@inproceedings{vaswani2017attention,\n  title={Attention Is All You Need},\n  author={Vaswani, Ashish and Shazeer, Noam},\n  booktitle={NeurIPS},\n  year={2017}\n}",
                    }
                ]
            }
            fake_llm_stream = [
                (
                    "delta",
                    "已基于真实检索文献撰写 Related Work：\n"
                    '<hachimitex_patch file="main.tex" reason="添加 Related Work">\n'
                    "<<<SEARCH\n\n===\n"
                    "\\section{Related Work}\nTransformers~\\cite{vaswani2017attention, fakeHallucinated2099} revolutionized NLP.\n"
                    ">>>REPLACE\n</hachimitex_patch>",
                ),
                ("usage", {"prompt_tokens": 120, "completion_tokens": 60, "total_tokens": 180, "estimated": False, "mode": "gemini:test"}),
            ]

            with mock.patch("engine.agent.search_papers", return_value=fake_search_res), \
                 mock.patch.object(LLMClient, "chat_messages_stream", return_value=iter(fake_llm_stream)):
                code, raw = invoke(
                    "POST",
                    "/api/ai/agent/stream",
                    {
                        "project_id": "ieee_conference",
                        "current_file": "main.tex",
                        "source": doc,
                        "cursor_line": 6,
                        "selection": "",
                        "messages": [{"role": "user", "content": "Write Related Work on Transformer architectures"}],
                        "contexts": ["section", "bib"],
                        "mode": "research",
                    },
                )
            self.assertEqual(code, 200)
            sse_evs = parse_sse(raw)
            ev_names = [e[0] for e in sse_evs]
            self.assertIn("tool_done", ev_names)
            self.assertIn("done", ev_names)
            done_payload = [d for e, d in sse_evs if e == "done"][0]
            self.assertEqual(done_payload["verified_papers"], 1)
            self.assertIn("fakeHallucinated2099", done_payload["hallucinated_keys_stripped"])
            patch_rep = done_payload["patches"][0]["replace"]
            self.assertIn("vaswani2017attention", patch_rep)
            self.assertNotIn("fakeHallucinated2099", patch_rep)

            # Verify real BibTeX was actually written to project refs.bib!
            proj_dir = Path(str(ctx.store.get_project("ieee_conference")["path"]))
            self.assertIn("vaswani2017attention", (proj_dir / "refs.bib").read_text(encoding="utf-8"))

            # 5b. ⌘I Inline Edit endpoint
            code, raw = invoke(
                "POST",
                "/api/ai/inline-edit",
                {
                    "current_file": "main.tex",
                    "selection": "Our method is very good and very fast.",
                    "instruction": "学术润色",
                },
            )
            self.assertEqual(code, 200)
            ie_res = json.loads(raw.decode())
            self.assertTrue(ie_res["ok"])
            self.assertIn("highly effective", ie_res["revised"])
            self.assertGreaterEqual(ie_res["diff"]["hunk_count"], 1)

            # 5c. 3-Round Self-Healing Auto-Fix Compile Loop (real broken LaTeX -> auto-healed!)
            engines = detect_engines()
            if engines.get("pdflatex") or engines.get("xelatex") or engines.get("tectonic"):
                broken_tex = (
                    "\\documentclass{article}\n"
                    "\\begin{document}\n"
                    "\\begin{itemize}\n"
                    "\\item Broken environment missing end and unescaped model_score.\n"
                    "\\end{document}\n"
                )
                code, raw = invoke(
                    "POST",
                    "/api/ai/agent/autofix-loop",
                    {
                        "project_id": "ieee_conference",
                        "main_file": "main.tex",
                        "current_file": "main.tex",
                        "source": broken_tex,
                        "engine": "pdflatex" if engines.get("pdflatex") else "auto",
                        "max_rounds": 3,
                    },
                )
                self.assertEqual(code, 200)
                af_evs = parse_sse(raw)
                af_done = [d for e, d in af_evs if e == "done"][0]
                self.assertTrue(af_done["fixed"], f"Auto-fix loop failed to self-heal: {af_done.get('message')}")
                self.assertTrue(af_done["source_build"]["has_pdf"])
                self.assertIn("\\end{itemize}", af_done["updated_source"])

    def test_27_blank_workspace_custom_templates_and_beamer(self) -> None:
        """Verify Overleaf-style blank fresh workspace, untouched demo migration, 5 Beamer decks, custom templates, and safe delete."""
        import io

        # 1. Verify gallery contains blank_article, 4 math journals, and 5 Beamer decks
        self.assertGreaterEqual(len(TEMPLATES), 19)
        for tid in (
            "blank_article",
            "elsevier_journal",
            "springer_math",
            "ams_math",
            "siam_math",
            "beamer_modern",
            "beamer_slides",
            "beamer_warsaw",
            "beamer_cambridge",
            "beamer_zh_defense",
        ):
            self.assertIn(tid, TEMPLATES)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 2. Brand-new workspace starts 100% blank
            ctx = AppContext(ROOT, tmp_path / "clean_data", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            self.assertEqual(ctx.store.list_projects(), [])

            handler_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                payload = json.dumps(body).encode("utf-8") if body is not None else b""
                out_buf = io.BytesIO()
                status_holder = {"code": 0}

                class FakeHandler(handler_cls):
                    def __init__(self):
                        self.path = path
                        self.command = method
                        self.headers = {"Content-Length": str(len(payload))}
                        self.rfile = io.BytesIO(payload)
                        self.wfile = out_buf
                        self.close_connection = False

                    def send_response(self, code, message=None):
                        status_holder["code"] = code

                    def send_header(self, k, v):
                        pass

                    def end_headers(self):
                        pass

                    def log_message(self, fmt, *args):
                        pass

                h = FakeHandler()
                if method == "GET":
                    h.do_GET()
                else:
                    h.do_POST()
                return status_holder["code"], json.loads(out_buf.getvalue().decode("utf-8"))

            # 3. Import a local folder as a reusable custom template -> appears in /api/templates
            my_tpl_dir = tmp_path / "my_university_beamer"
            my_tpl_dir.mkdir()
            (my_tpl_dir / "slides.tex").write_text(
                "\\documentclass[aspectratio=169]{beamer}\n\\begin{document}\n\\begin{frame}{Custom}Hello\\end{frame}\n\\end{document}\n",
                encoding="utf-8",
            )
            (my_tpl_dir / "slides.aux").write_text("% junk should be ignored\n", encoding="utf-8")

            code, imp = invoke("POST", "/api/templates/import-folder", {"folder_path": str(my_tpl_dir), "name": "我的课题组 Beamer"})
            self.assertEqual(code, 200)
            ctid = imp["template"]["id"]
            self.assertEqual(imp["template"]["main_file"], "slides.tex")
            self.assertEqual(imp["template"]["preview_kind"], "slides")
            self.assertTrue(any(t["id"] == ctid and t.get("is_custom") for t in imp["templates"]))

            # 4. Create project from custom template & from blank_article
            code, created = invoke("POST", "/api/projects/create", {"name": "Seminar_2027", "template_id": ctid})
            self.assertEqual(code, 200)
            pid = created["project"]["id"]
            pdir = Path(str(created["project"]["path"]))
            self.assertTrue((pdir / "slides.tex").exists())
            self.assertFalse((pdir / "slides.aux").exists())

            # 5. Save an existing project as another custom template & delete custom template
            code, saved_tpl = invoke("POST", "/api/templates/save-project", {"project_id": pid, "name": "讨论班复用模板"})
            self.assertEqual(code, 200)
            stid = saved_tpl["template"]["id"]
            code, del_tpl = invoke("POST", f"/api/templates/{ctid}/delete", {})
            self.assertEqual(code, 200)
            self.assertFalse(any(t["id"] == ctid for t in del_tpl["templates"]))
            self.assertTrue(any(t["id"] == stid for t in del_tpl["templates"]))

            # 6. Delete managed project removes folder; deleting external opened folder NEVER deletes user's disk files!
            ext_dir = tmp_path / "external_paper"
            ext_dir.mkdir()
            (ext_dir / "main.tex").write_text("\\documentclass{article}\\begin{document}Hi\\end{document}", encoding="utf-8")
            code, ext_res = invoke("POST", "/api/projects/open-folder", {"folder_path": str(ext_dir)})
            self.assertEqual(code, 200)
            ext_pid = ext_res["project"]["id"]

            code, del_m = invoke("POST", f"/api/projects/{pid}/delete", {"delete_files": True})
            self.assertEqual(code, 200)
            self.assertTrue(del_m["files_deleted"])
            self.assertFalse(pdir.exists())

            code, del_e = invoke("POST", f"/api/projects/{ext_pid}/delete", {"delete_files": True})
            self.assertEqual(code, 200)
            self.assertFalse(del_e["files_deleted"])
            self.assertTrue((ext_dir / "main.tex").exists())

            # 7. Legacy untouched demo cleanup migration removes untouched demos but preserves user-edited demo!
            mig_dir = tmp_path / "legacy_upgrade"
            ctx_old = AppContext(ROOT, mig_dir, PDFRENDER_BIN if PDFRENDER_BIN.exists() else None, seed_demos=True)
            self.assertEqual(len(ctx_old.store.list_projects()), 3)
            # Simulate user editing zh_thesis so it MUST be preserved
            zh_proj = ctx_old.store.get_project("zh_thesis")
            assert zh_proj is not None
            zh_main = Path(str(zh_proj["path"])) / "main.tex"
            zh_main.write_text(zh_main.read_text(encoding="utf-8") + "\n% user edited!\n", encoding="utf-8")

            ctx_upgraded = AppContext(ROOT, mig_dir, PDFRENDER_BIN if PDFRENDER_BIN.exists() else None, seed_demos=False)
            remaining_ids = {p["id"] for p in ctx_upgraded.store.list_projects()}
            self.assertEqual(remaining_ids, {"zh_thesis"})

    def test_28_math_studio_pdf_search_docx_and_multipage_ocr(self) -> None:
        """Verify math symbol/theorem/conflict index, math-aware safe rename, DOCX export, PDF search, multi-page OCR, and compile status."""
        import base64
        import io
        import zipfile
        from unittest import mock

        from engine.exporter import export_word_docx
        from engine.math_tools import run_project_math_rename, scan_project_math_index

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctx = AppContext(ROOT, tmp_path / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            handler_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                payload = json.dumps(body).encode("utf-8") if body is not None else b""
                out_buf = io.BytesIO()
                status_holder = {"code": 0}

                class FakeHandler(handler_cls):
                    def __init__(self):
                        self.path = path
                        self.command = method
                        self.headers = {"Content-Length": str(len(payload))}
                        self.rfile = io.BytesIO(payload)
                        self.wfile = out_buf
                        self.close_connection = False

                    def send_response(self, code, message=None):
                        status_holder["code"] = code

                    def send_header(self, k, v):
                        pass

                    def end_headers(self):
                        pass

                    def log_message(self, fmt, *args):
                        pass

                h = FakeHandler()
                if method == "GET":
                    h.do_GET()
                else:
                    h.do_POST()
                return status_holder["code"], out_buf.getvalue()

            # Create multi-file math project
            code, raw = invoke("POST", "/api/projects/create", {"name": "Math_Analysis", "template_id": "elsevier_journal"})
            self.assertEqual(code, 200)
            proj = json.loads(raw.decode())["project"]
            pid = proj["id"]
            pdir = Path(str(proj["path"]))
            # Add a second file with a duplicate macro and cross-section symbol redefinition
            (pdir / "appendix.tex").write_text(
                "\\newcommand{\\eps}{\\epsilon}\n"
                "\\section{Appendix}\n"
                "Let $\\lambda > 0$ denote a Lagrange multiplier.\n"
                "% comment with \\eps and x should never be renamed\n"
                "In this example, $x + \\xi + \\eps + \\epsilon = 0$.\n"
                "\\begin{lemma}[Auxiliary Bound]\\label{lem:aux}\n"
                "$|x| \\le \\lambda$.\n"
                "\\end{lemma}\n"
                "\\begin{proof}\nImmediate from definition.\n\\end{proof}\n",
                encoding="utf-8",
            )

            # 1. Cross-file Math Index: labels, theorems, proofs, macros, conflicts, notation table
            code, raw = invoke("POST", f"/api/projects/{pid}/math-index", {})
            self.assertEqual(code, 200)
            idx = json.loads(raw.decode())
            self.assertTrue(idx["ok"])
            label_keys = {l["key"] for l in idx["labels"]}
            self.assertIn("thm:ldp", label_keys)
            self.assertIn("eq:gronwall", label_keys)
            self.assertIn("lem:aux", label_keys)
            self.assertGreaterEqual(len(idx["theorems"]), 3)
            self.assertGreaterEqual(len(idx["proofs"]), 2)
            self.assertTrue(any(c["kind"] == "duplicate_macro" and c["symbol"] == "\\eps" for c in idx["conflicts"]))
            self.assertIn("\\begin{tabular}", idx["notation_table_tex"])

            # 2. Math-Mode-Aware Safe Symbol Rename
            # 2a. Rename \eps -> \veps across project: must NOT corrupt \epsilon or % comments!
            code, raw = invoke(
                "POST",
                f"/api/projects/{pid}/math-rename",
                {"old_symbol": "\\eps", "new_symbol": "\\veps", "scope": "project", "apply": True},
            )
            self.assertEqual(code, 200)
            rres = json.loads(raw.decode())
            self.assertGreaterEqual(rres["total_replacements"], 2)
            app_txt = (pdir / "appendix.tex").read_text(encoding="utf-8")
            self.assertIn("\\veps + \\epsilon", app_txt)
            self.assertIn("% comment with \\eps", app_txt)

            # 2b. Rename x -> z in appendix.tex: must NOT touch 'example' or '\xi'!
            ren2 = run_project_math_rename(pdir, "main.tex", "x", "z", scope="file", current_file="appendix.tex", apply_changes=True)
            self.assertEqual(ren2["total_replacements"], 2)
            app_txt2 = (pdir / "appendix.tex").read_text(encoding="utf-8")
            self.assertIn("In this example, $z + \\xi", app_txt2)
            self.assertIn("$|z| \\le \\lambda$", app_txt2)

            # 3. Export Word (.docx) + HTTP download endpoint
            code, raw = invoke("POST", f"/api/projects/{pid}/export-docx", {"reveal": False})
            self.assertEqual(code, 200)
            dres = json.loads(raw.decode())
            self.assertTrue(dres["ok"])
            self.assertTrue(dres["filename"].endswith(".docx"))
            with zipfile.ZipFile(dres["docx_path"], "r") as zf:
                self.assertIn("word/document.xml", zf.namelist())
            code, dl_bytes = invoke("GET", dres["download_url"])
            self.assertEqual(code, 200)
            self.assertTrue(dl_bytes.startswith(b"PK"))

            # 4. Live compile-status endpoint
            code, raw = invoke("GET", f"/api/compile-status?project_id={pid}")
            self.assertEqual(code, 200)
            self.assertIn("active", json.loads(raw.decode()))

            # 5. Multi-page handwritten derivation OCR + verification report parsing
            fake_png = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii")
            gem_client = LLMClient(LLMConfig(provider="gemini", api_key="AIza-fake", model="gemini-2.5-flash"))
            fake_resp = {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": "\\begin{theorem}\n$a^2+b^2=c^2$.\n\\end{theorem}\n---REVIEW---\n第 2 步不等式方向正确，建议补充 $a,b>0$ 假设。"
                                }
                            ]
                        }
                    }
                ]
            }
            with mock.patch.object(gem_client, "_http_post_json", return_value=fake_resp) as m_post:
                ocr = gem_client.vision_ocr(
                    fake_png,
                    mode="derivation",
                    extra_images=[{"image_base64": fake_png, "mime_type": "image/png"}],
                    verify_derivation=True,
                )
                self.assertEqual(ocr["page_count"], 2)
                self.assertIn("\\begin{theorem}", str(ocr["latex"]))
                self.assertIn("不等式方向正确", str(ocr["review_notes"]))
                # Verify both image pages were sent in payload
                sent_parts = m_post.call_args[0][1]["contents"][0]["parts"]
                self.assertEqual(sum(1 for p in sent_parts if "inline_data" in p), 2)

            # 6. End-to-end PDF full-text & bounding-box search via /api/pdf/search
            bres = compile_tex(
                r"\documentclass{article}\begin{document}Banach fixed point theorem and Hilbert space.\end{document}",
                pdir,
                ctx.build_root,
                "search_sample.tex",
                pdfrender_bin=ctx.pdfrender_bin,
            )
            self.assertTrue(bres.get("success"), f"PDF compile for search failed: {bres}")
            code, raw = invoke("POST", "/api/pdf/search", {"build_id": bres["build_id"], "query": "Banach"})
            self.assertEqual(code, 200)
            sres = json.loads(raw.decode())
            self.assertTrue(sres.get("ok"), f"PDF search failed: {sres}")
            self.assertGreaterEqual(sres.get("count", 0), 1)
            first_hit = sres["matches"][0]
            self.assertEqual(first_hit["page"], 1)
            self.assertGreaterEqual(first_hit["left_pct"], 0.0)
            self.assertLessEqual(first_hit["left_pct"], 100.0)

    def test_29_github_collab_smart_merge_conflicts_and_comments(self) -> None:
        """Verify v0.6.0 GitHub collaboration: single-paper isolated collab repo, zero /user/repos scan,
        invitations, remote update checks, smart 3-way merge, auto comments.json union merge, visual
        conflict resolution/abort, arXiv zip exclusion, and collaborator commit latexdiff PDF.
        """
        import io
        import subprocess
        import zipfile
        from unittest import mock

        import engine.github_sync as gh_mod
        from engine.collab import merge_comments_json_texts, parse_conflict_hunks

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 1. Pure unit checks on conflict parser & comments JSON union merge
            sample_conf = (
                "line1\n"
                "<<<<<<< HEAD\n"
                "Theorem A (mine).\n"
                "=======\n"
                "Theorem A (theirs).\n"
                ">>>>>>> origin/main\n"
                "line_end\n"
            )
            parsed = parse_conflict_hunks(sample_conf)
            self.assertTrue(parsed["has_conflicts"])
            self.assertEqual(parsed["conflict_count"], 1)
            self.assertEqual(parsed["conflicts"][0]["ours"], "Theorem A (mine).")
            self.assertEqual(parsed["conflicts"][0]["theirs"], "Theorem A (theirs).")

            merged_cmts_json = merge_comments_json_texts(
                json.dumps({"version": 1, "comments": [{"id": "c1", "note": "from A", "updated_at": 100}], "deleted": {}}),
                json.dumps({"version": 1, "comments": [{"id": "c2", "note": "from B", "updated_at": 200}], "deleted": {}}),
            )
            merged_obj = json.loads(merged_cmts_json)
            self.assertEqual({c["id"] for c in merged_obj["comments"]}, {"c1", "c2"})

            # 2. Local bare Git repo + in-process mocked GitHub REST API (asserts ZERO GET /user/repos!)
            bare_collab = tmp_path / "collab_remote.git"
            subprocess.run(["git", "init", "--bare", "-b", "main", str(bare_collab)], check=True, capture_output=True)

            api_log = []
            invites_sent = []
            accepted_ids = []

            def fake_http_json(url, method="GET", headers=None, json_body=None, form_body=None, timeout=18):
                path = url.split("api.github.com", 1)[-1]
                api_log.append((method, path))
                if method == "GET" and path.startswith("/user/repository_invitations"):
                    return (
                        200,
                        {
                            "items": [
                                {
                                    "id": 901,
                                    "permissions": "write",
                                    "created_at": "2027-01-02T00:00:00Z",
                                    "inviter": {"login": "alice-math", "avatar_url": ""},
                                    "repository": {
                                        "id": 77,
                                        "name": "hachimitex-collab-paper",
                                        "full_name": "alice-math/hachimitex-collab-paper",
                                        "owner": {"login": "alice-math"},
                                        "private": True,
                                        "description": "Synced by Hachimitex: Joint Paper",
                                        "clone_url": str(bare_collab),
                                        "html_url": "https://github.com/alice-math/hachimitex-collab-paper",
                                        "default_branch": "main",
                                        "topics": ["hachimitex", "hachimitex-collab"],
                                    },
                                }
                            ]
                        },
                    )
                if method == "GET" and "/collaborators" in path:
                    return (
                        200,
                        {
                            "items": [
                                {"login": "alice-math", "permissions": {"admin": True, "push": True, "pull": True}},
                                {"login": "bob-math", "permissions": {"admin": False, "push": True, "pull": True}},
                            ]
                        },
                    )
                if method == "GET" and "/invitations" in path:
                    return (200, {"items": invites_sent})
                if method == "GET" and path.startswith("/repos/"):
                    return (
                        200,
                        {
                            "id": 77,
                            "name": "hachimitex-collab-paper",
                            "full_name": "alice-math/hachimitex-collab-paper",
                            "owner": {"login": "alice-math"},
                            "private": True,
                            "clone_url": str(bare_collab),
                            "html_url": "https://github.com/alice-math/hachimitex-collab-paper",
                            "default_branch": "main",
                        },
                    )
                if method == "POST" and path == "/user/repos":
                    rname = (json_body or {}).get("name", "hachimitex-collab-paper")
                    return (
                        201,
                        {
                            "id": 77,
                            "name": rname,
                            "full_name": f"alice-math/{rname}",
                            "owner": {"login": "alice-math"},
                            "private": True,
                            "clone_url": str(bare_collab),
                            "html_url": f"https://github.com/alice-math/{rname}",
                            "default_branch": "main",
                        },
                    )
                if method == "PUT" and "/topics" in path:
                    return (200, {"names": (json_body or {}).get("names", [])})
                if method == "PUT" and "/collaborators/" in path:
                    uname = path.rsplit("/", 1)[-1]
                    inv = {"id": 501, "invitee": {"login": uname}, "permissions": "write"}
                    invites_sent.append(inv)
                    return (201, inv)
                if method == "PATCH" and "/user/repository_invitations/" in path:
                    accepted_ids.append(int(path.rsplit("/", 1)[-1]))
                    return (204, {})
                if method == "DELETE":
                    return (204, {})
                return (404, {"message": f"unmocked {method} {path}"})

            with mock.patch.object(gh_mod, "_http_json", side_effect=fake_http_json):
                # Setup Author A (alice-math) and Author B (bob-math) contexts
                ctx_a = AppContext(ROOT, tmp_path / "app_a", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
                ctx_a.store.save_github_session("gho_alice_tok", {"login": "alice-math", "name": "Alice"}, auth_method="oauth")
                h_cls_a = make_handler(ctx_a)

                ctx_b = AppContext(ROOT, tmp_path / "app_b", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
                ctx_b.store.save_github_session("gho_bob_tok", {"login": "bob-math", "name": "Bob"}, auth_method="oauth")
                h_cls_b = make_handler(ctx_b)

                def invoke(h_cls, method: str, path: str, body: dict | None = None):
                    payload = json.dumps(body).encode("utf-8") if body is not None else b""
                    out_buf = io.BytesIO()
                    st_box = {"code": 0}

                    class FakeH(h_cls):
                        def __init__(self):
                            self.path = path
                            self.command = method
                            self.headers = {"Content-Length": str(len(payload))}
                            self.rfile = io.BytesIO(payload)
                            self.wfile = out_buf
                            self.close_connection = False

                        def send_response(self, code, message=None):
                            st_box["code"] = code

                        def send_header(self, k, v):
                            pass

                        def end_headers(self):
                            pass

                        def log_message(self, fmt, *args):
                            pass

                    inst = FakeH()
                    if method == "GET":
                        inst.do_GET()
                    else:
                        inst.do_POST()
                    return st_box["code"], json.loads(out_buf.getvalue().decode("utf-8"))

                # 3. Author A creates a paper inside simulated personal `workspace_repo` to verify isolation!
                ws_dir = ctx_a.store.workspace_repo_dir
                ws_paper = ws_dir / "joint_paper"
                ws_paper.mkdir(parents=True, exist_ok=True)
                subprocess.run(["git", "init", "-b", "main", str(ws_dir)], check=True, capture_output=True)
                (ws_dir / "secret_other_paper").mkdir(exist_ok=True)
                (ws_dir / "secret_other_paper" / "main.tex").write_text("SECRET", encoding="utf-8")
                (ws_paper / "main.tex").write_text(
                    "\\documentclass{article}\n"
                    "\\begin{document}\n"
                    "\\section{Introduction}\n"
                    "Initial joint theorem statement.\n"
                    "\\end{document}\n",
                    encoding="utf-8",
                )
                proj_a = ctx_a.store.register_project("proj_joint", "Joint_Paper", ws_paper, "main.tex", "ws:joint_paper")
                pid_a = str(proj_a["id"])
                ctx_a.store.add_comment(pid_a, "main.tex", 4, "Initial joint", "Alice initial note", author="alice-math")

                # Share ONLY this paper as isolated private collab repo + invite bob-math
                code, share_res = invoke(
                    h_cls_a,
                    "POST",
                    f"/api/projects/{pid_a}/collab/share",
                    {"repo_name": "hachimitex-collab-paper", "invite_usernames": ["bob-math"], "permission": "push"},
                )
                self.assertEqual(code, 200, f"share failed: {share_res}")
                self.assertTrue(share_res["ok"])
                self.assertTrue(share_res["created_new"])
                # Verify paper was split out of workspace_repo so secret_other_paper is NEVER exposed!
                new_path_a = Path(str(ctx_a.store.get_project(pid_a)["path"]))
                self.assertNotIn(ws_dir.resolve(), new_path_a.resolve().parents)
                self.assertFalse((new_path_a / "secret_other_paper").exists())
                self.assertTrue((new_path_a / ".hachimitex" / "comments.json").is_file())
                # Verify ZERO GET /user/repos scan!
                self.assertFalse(any(m == "GET" and p.startswith("/user/repos") for m, p in api_log))

                # 4. Author B lists invitations & accepts -> clones & automatically gets Alice's comment!
                code, inv_res = invoke(h_cls_b, "GET", "/api/collab/invitations")
                self.assertEqual(code, 200)
                self.assertEqual(inv_res["count"], 1)
                inv_item = inv_res["invitations"][0]

                code, acc_res = invoke(
                    h_cls_b,
                    "POST",
                    "/api/collab/invitations/accept",
                    {
                        "invitation_id": inv_item["id"],
                        "clone_url": inv_item["clone_url"],
                        "repo_name": inv_item["repo_name"],
                        "owner": inv_item["repo_owner"],
                    },
                )
                self.assertEqual(code, 200, f"accept failed: {acc_res}")
                self.assertIn(901, accepted_ids)
                pid_b = str(acc_res["project"]["id"])
                pdir_b = Path(str(acc_res["project"]["path"]))
                b_cmts = ctx_b.store.list_comments(pid_b)
                self.assertTrue(any(c["note"] == "Alice initial note" and c["author"] == "alice-math" for c in b_cmts))

                # 5. Author B adds sec2.tex + a comment & pushes -> Author A detects behind=1 & auto-merges cleanly!
                (pdir_b / "sec2.tex").write_text("\\section{Proof}\nBy Banach contraction principle.\n", encoding="utf-8")
                ctx_b.store.add_comment(pid_b, "sec2.tex", 2, "Banach", "Bob added proof section", author="bob-math")
                code, push_b = invoke(h_cls_b, "POST", f"/api/projects/{pid_b}/git/push", {"message": "Add proof section"})
                self.assertEqual(code, 200, f"bob push failed: {push_b}")

                # Author A makes a non-overlapping local dirty edit in main.tex before checking & pulling
                (new_path_a / "main.tex").write_text(
                    (new_path_a / "main.tex").read_text(encoding="utf-8") + "% Alice local note\n",
                    encoding="utf-8",
                )
                code, upd_a = invoke(h_cls_a, "GET", f"/api/projects/{pid_a}/collab/check-updates?fetch=1")
                self.assertEqual(code, 200)
                self.assertEqual(upd_a["behind"], 1)
                self.assertIn("sec2.tex", upd_a["changed_files"])

                code, pull_a = invoke(h_cls_a, "POST", f"/api/projects/{pid_a}/collab/pull", {})
                self.assertEqual(code, 200, f"smart pull failed: {pull_a}")
                self.assertEqual(pull_a["status"], "merged")
                self.assertTrue((new_path_a / "sec2.tex").is_file())
                self.assertIn("% Alice local note", (new_path_a / "main.tex").read_text(encoding="utf-8"))
                a_cmts = ctx_a.store.list_comments(pid_a)
                self.assertTrue(any(c["note"] == "Bob added proof section" and c["author"] == "bob-math" for c in a_cmts))

                # Verify arXiv submission zip NEVER leaks .hachimitex/comments.json!
                zip_res = export_submission_zip(new_path_a, tmp_path / "exports", "Joint_Paper")
                with zipfile.ZipFile(zip_res["zip_path"], "r") as zf:
                    self.assertFalse(any(".hachimitex" in n for n in zf.namelist()))

                # 6. Concurrent SAME-LINE edit + concurrent comments -> comments auto-merged, main.tex returns visual conflict hunks!
                code, _ = invoke(h_cls_a, "POST", f"/api/projects/{pid_a}/git/push", {"message": "Alice baseline"})
                self.assertEqual(code, 200)
                code, _ = invoke(h_cls_b, "POST", f"/api/projects/{pid_b}/collab/pull", {})
                self.assertEqual(code, 200)

                base_main = (new_path_a / "main.tex").read_text(encoding="utf-8")
                (pdir_b / "main.tex").write_text(base_main.replace("Initial joint theorem statement.", "Bob sharpened theorem bound."), encoding="utf-8")
                ctx_b.store.add_comment(pid_b, "main.tex", 4, "", "Bob concurrent comment", author="bob-math")
                code, _ = invoke(h_cls_b, "POST", f"/api/projects/{pid_b}/git/push", {"message": "Bob theorem edit"})
                self.assertEqual(code, 200)
                bob_thm_sha = ctx_b.store.git_list_commits(pid_b, limit=1)[0]["sha"]

                (new_path_a / "main.tex").write_text(base_main.replace("Initial joint theorem statement.", "Alice generalized theorem statement."), encoding="utf-8")
                ctx_a.store.add_comment(pid_a, "main.tex", 4, "", "Alice concurrent comment", author="alice-math")

                # Alice tries to push first -> should get friendly Chinese hint to pull & merge
                code, bad_push = invoke(h_cls_a, "POST", f"/api/projects/{pid_a}/git/push", {"message": "Alice theorem edit"})
                self.assertGreaterEqual(code, 400)
                self.assertIn("拉取合并", str(bad_push.get("error") or ""))

                # Alice pulls -> comments.json auto-merged, ONLY main.tex returned as structured conflict!
                code, conf_pull = invoke(h_cls_a, "POST", f"/api/projects/{pid_a}/collab/pull", {})
                self.assertEqual(code, 200)
                self.assertEqual(conf_pull["status"], "conflicts")
                conf_files = conf_pull["conflicts"]["files"]
                self.assertEqual([f["path"] for f in conf_files], ["main.tex"])
                self.assertEqual(conf_files[0]["conflict_count"], 1)
                self.assertIn("Alice generalized", conf_files[0]["conflicts"][0]["ours"])
                self.assertIn("Bob sharpened", conf_files[0]["conflicts"][0]["theirs"])

                # Test abort-merge works cleanly, then re-pull into conflict state
                code, ab_res = invoke(h_cls_a, "POST", f"/api/projects/{pid_a}/collab/abort-merge", {})
                self.assertEqual(code, 200)
                self.assertTrue(ab_res["ok"])
                code, conf_pull2 = invoke(h_cls_a, "POST", f"/api/projects/{pid_a}/collab/pull", {})
                self.assertEqual(conf_pull2["status"], "conflicts")

                # Reject resolution that still has conflict markers
                code, bad_res = invoke(
                    h_cls_a,
                    "POST",
                    f"/api/projects/{pid_a}/collab/resolve-conflicts",
                    {"resolutions": {"main.tex": "<<<<<<< HEAD\nbad\n>>>>>>>"}},
                )
                self.assertGreaterEqual(code, 400)

                # Submit clean visually-merged main.tex -> completes merge & preserves BOTH concurrent comments!
                resolved_main = base_main.replace(
                    "Initial joint theorem statement.",
                    "Alice generalized and Bob sharpened the theorem bound.",
                )
                code, res_ok = invoke(
                    h_cls_a,
                    "POST",
                    f"/api/projects/{pid_a}/collab/resolve-conflicts",
                    {"resolutions": {"main.tex": resolved_main}},
                )
                self.assertEqual(code, 200, f"resolve failed: {res_ok}")
                self.assertTrue(res_ok["ok"])
                self.assertNotIn("<<<<<<<", (new_path_a / "main.tex").read_text(encoding="utf-8"))
                merged_cmts = ctx_a.store.list_comments(pid_a)
                notes = {c["note"] for c in merged_cmts}
                self.assertIn("Alice concurrent comment", notes)
                self.assertIn("Bob concurrent comment", notes)

                # 7. One-click collaborator commit latexdiff PDF (target_ref = bob_thm_sha vs bob_thm_sha~1)
                code, ldiff_res = invoke(
                    h_cls_a,
                    "POST",
                    f"/api/projects/{pid_a}/latexdiff-pdf",
                    {"source_kind": "git", "ref_id": f"{bob_thm_sha}~1", "target_ref": bob_thm_sha, "file": "main.tex"},
                )
                self.assertEqual(code, 200, f"collab latexdiff failed: {ldiff_res}")
                self.assertTrue(ldiff_res["ok"], f"collab latexdiff pdf failed: {ldiff_res}")
                self.assertTrue(ldiff_res["build"]["has_pdf"])

    def test_30_anonymous_telemetry_opt_out_and_updater_params(self) -> None:
        """Verify privacy-first anonymous install ID, update-check piggybacking, GitHub isolation, and opt-out toggle."""
        import io
        from unittest import mock

        import engine.updater as upd_mod

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctx = AppContext(ROOT, tmp_path / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            h_cls = make_handler(ctx)

            # 1. Anonymous ID is random 32-hex and stable across calls
            cid1 = ctx.store.get_or_create_anon_client_id()
            cid2 = ctx.store.get_or_create_anon_client_id()
            self.assertEqual(cid1, cid2)
            self.assertRegex(cid1, r"^[0-9a-f]{32}$")

            # 2. Telemetry enabled by default -> attaches v/os/arch/cid ONLY to UPDATE_CHECK_URL
            seen_urls = []

            def fake_get_bytes(url, timeout=20, headers=None):
                seen_urls.append(url)
                return json.dumps({"tag_name": "v0.6.0", "assets": []}).encode("utf-8")

            with mock.patch.object(upd_mod, "_http_get_bytes", side_effect=fake_get_bytes):
                out_buf = io.BytesIO()
                st_box = {"code": 0}

                class FakeGet(h_cls):
                    def __init__(self):
                        self.path = "/api/update/check"
                        self.command = "GET"
                        self.headers = {}
                        self.rfile = io.BytesIO(b"")
                        self.wfile = out_buf
                        self.close_connection = False

                    def send_response(self, code, message=None):
                        st_box["code"] = code

                    def send_header(self, k, v):
                        pass

                    def end_headers(self):
                        pass

                    def log_message(self, fmt, *args):
                        pass

                FakeGet().do_GET()
                self.assertEqual(st_box["code"], 200)
                self.assertEqual(len(seen_urls), 1)
                self.assertIn(f"cid={cid1}", seen_urls[0])
                self.assertIn("os=", seen_urls[0])
                self.assertIn("v=", seen_urls[0])

            # 3. Fallback to GitHub NEVER sends cid!
            seen_fallback = []

            def fake_fail_primary(url, timeout=20, headers=None):
                seen_fallback.append(url)
                if "hachimitex.pages.dev" in url:
                    raise OSError("primary offline")
                return json.dumps({"tag_name": "v0.6.0", "assets": []}).encode("utf-8")

            with mock.patch.object(upd_mod, "_http_get_bytes", side_effect=fake_fail_primary):
                upd_mod.check_for_updates(ctx.data_dir, current_version="0.6.0", client_id=cid1, telemetry_enabled=True)
                self.assertEqual(len(seen_fallback), 2)
                self.assertIn(f"cid={cid1}", seen_fallback[0])
                self.assertNotIn("cid=", seen_fallback[1])

            # 4. User disables telemetry in settings -> ZERO params sent!
            ctx.store.update_settings({"telemetry": {"enabled": False}})
            self.assertFalse(ctx.store.get_all_settings()["telemetry"]["enabled"])
            seen_optout = []

            def fake_optout(url, timeout=20, headers=None):
                seen_optout.append(url)
                return json.dumps({"tag_name": "v0.6.0", "assets": []}).encode("utf-8")

            with mock.patch.object(upd_mod, "_http_get_bytes", side_effect=fake_optout):
                out_buf2 = io.BytesIO()

                class FakeGet2(h_cls):
                    def __init__(self):
                        self.path = "/api/update/check"
                        self.command = "GET"
                        self.headers = {}
                        self.rfile = io.BytesIO(b"")
                        self.wfile = out_buf2
                        self.close_connection = False

                    def send_response(self, code, message=None):
                        pass

                    def send_header(self, k, v):
                        pass

                    def end_headers(self):
                        pass

                    def log_message(self, fmt, *args):
                        pass

                FakeGet2().do_GET()
                self.assertEqual(seen_optout, [upd_mod.UPDATE_CHECK_URL])

    def test_31_v07_theorem_graph_beamer_journal_and_cloud_import(self) -> None:
        """Verify v0.7.0 features: theorem dependency graph, Beamer single-frame compile,
        lossless journal converter, tikz-cd auto-package & OCR mode, and local/cloud cross-project file import.
        """
        import base64
        import io
        from unittest import mock

        import engine.github_sync as gh_mod
        from engine.beamer_tools import extract_beamer_frame_at_line, is_beamer_document
        from engine.journal_convert import convert_journal_format
        from engine.llm import LLMClient, LLMConfig
        from engine.packages import analyze_packages
        from engine.parser import parse_latex

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctx = AppContext(ROOT, tmp_path / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            h_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                ).encode("utf-8")

                class _FakeSocket:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSocket(req_head + raw_body)
                h_cls(sock, ("127.0.0.1", 0), None)
                head, _, payload = sock._out.getvalue().partition(b"\r\n\r\n")
                return int(head.splitlines()[0].decode().split()[1]), json.loads(payload.decode())

            # ---------- 1. Cross-File Theorem Dependency Graph ----------
            pdir = tmp_path / "paper_dag"
            (pdir / "sections").mkdir(parents=True)
            main_dag_tex = (
                "\\documentclass{article}\n"
                "\\usepackage{amsmath,amssymb,amsthm,booktabs}\n"
                "\\newcommand{\\R}{\\mathbb{R}}\n"
                "\\newtheorem{theorem}{Theorem}[section]\n"
                "\\newtheorem{lemma}[theorem]{Lemma}\n"
                "\\newtheorem{proposition}[theorem]{Proposition}\n"
                "\\newtheorem{definition}[theorem]{Definition}\n"
                "\\title{Spectral Gap Bounds}\n"
                "\\author{Alice Researcher}\n"
                "\\begin{document}\n"
                "\\maketitle\n"
                "\\begin{abstract}\n"
                "We establish sharp spectral bounds on $\\R^d$.\n"
                "\\end{abstract}\n"
                "\\section{Preliminaries}\n"
                "\\begin{definition}[Energy Functional]\\label{def:base}\n"
                "Let $E(u) = \\int_{\\R^d} |\\nabla u|^2\\,dx$.\n"
                "\\end{definition}\n"
                "\\begin{lemma}[Auxiliary Bound]\\label{lem:aux}\n"
                "By Definition~\\ref{def:base}, $E(u) \\ge 0$.\n"
                "\\end{lemma}\n"
                "\\begin{lemma}[Unused Orphan]\\label{lem:unused}\n"
                "Never referenced anywhere.\n"
                "\\end{lemma}\n"
                "\\begin{theorem}[Main Result]\\label{thm:main}\n"
                "Every minimizer satisfies $\\|u\\| \\le 1$.\n"
                "\\end{theorem}\n"
                "\\input{sections/proofs}\n"
                "\\end{document}\n"
            )
            proofs_tex = (
                "\\section{Proofs}\n"
                "\\begin{proof}[Proof of Theorem~\\ref{thm:main}]\n"
                "Applying Lemma~\\ref{lem:aux} completes the bound.\n"
                "\\end{proof}\n"
                "\\begin{proposition}[Cycle A]\\label{prop:cyc1}\n"
                "Follows from Proposition~\\ref{prop:cyc2}.\n"
                "\\end{proposition}\n"
                "\\begin{proposition}[Cycle B]\\label{prop:cyc2}\n"
                "Follows from Proposition~\\ref{prop:cyc1}.\n"
                "\\end{proposition}\n"
            )
            (pdir / "main.tex").write_text(main_dag_tex, encoding="utf-8")
            (pdir / "sections" / "proofs.tex").write_text(proofs_tex, encoding="utf-8")
            ctx.store.register_project("p_dag", "DAG Paper", pdir, "main.tex", "blank")

            code, g_res = invoke("POST", "/api/projects/p_dag/theorem-graph", {})
            self.assertEqual(code, 200)
            self.assertTrue(g_res["ok"])
            by_lbl = {n["label"]: n for n in g_res["nodes"] if n.get("label")}
            self.assertIn("def:base", by_lbl)
            self.assertIn("lem:aux", by_lbl)
            self.assertIn("thm:main", by_lbl)
            self.assertTrue(by_lbl["thm:main"]["has_proof"])
            self.assertTrue(by_lbl["lem:unused"]["is_orphan"])
            self.assertFalse(by_lbl["lem:aux"]["is_orphan"])
            self.assertTrue(by_lbl["prop:cyc1"]["in_cycle"])
            self.assertTrue(by_lbl["prop:cyc2"]["in_cycle"])
            self.assertGreaterEqual(g_res["counts"]["cycles"], 1)
            self.assertGreater(by_lbl["thm:main"]["layer"], by_lbl["lem:aux"]["layer"])
            self.assertGreater(by_lbl["lem:aux"]["layer"], by_lbl["def:base"]["layer"])

            # ---------- 2. Beamer Single-Frame Fast Preview ----------
            bdir = tmp_path / "beamer_deck"
            bdir.mkdir()
            beamer_tex = (
                "\\documentclass{beamer}\n"
                "\\title{Math Seminar}\n"
                "\\begin{document}\n"
                "\\begin{frame}\n"
                "  \\titlepage\n"
                "\\end{frame}\n"
                "\\section{Main Results}\n"
                "\\begin{frame}\n"
                "  \\frametitle{Key Lemma}\n"
                "  We prove $\\sum_{n=1}^{\\infty} n^{-2} = \\pi^2/6$.\n"
                "\\end{frame}\n"
                "\\begin{frame}{Conclusion}\n"
                "  Thank you.\n"
                "\\end{frame}\n"
                "\\end{document}\n"
            )
            (bdir / "slides.tex").write_text(beamer_tex, encoding="utf-8")
            ctx.store.register_project("p_beamer", "Seminar Slides", bdir, "slides.tex", "beamer")

            self.assertTrue(is_beamer_document(beamer_tex))
            self.assertFalse(is_beamer_document(main_dag_tex))
            ext = extract_beamer_frame_at_line(beamer_tex, cursor_line=10)
            self.assertTrue(ext["ok"])
            self.assertEqual(ext["frame_index"], 2)
            self.assertEqual(ext["total_frames"], 3)
            self.assertEqual(ext["frame_title"], "Key Lemma")
            self.assertIn("\\section{Main Results}", str(ext["single_frame_tex"]))
            self.assertNotIn("Thank you.", str(ext["single_frame_tex"]))

            code, bf_res = invoke(
                "POST",
                "/api/projects/p_beamer/beamer/frame-preview",
                {"file": "slides.tex", "cursor_line": 10},
            )
            self.assertEqual(code, 200, f"Beamer single-frame compile failed: {bf_res}")
            self.assertTrue(bf_res["ok"], f"Beamer single-frame PDF failed: {bf_res}")
            self.assertEqual(bf_res["frame_index"], 2)
            self.assertTrue(bf_res["build"]["has_pdf"])

            # Non-beamer document returns 400 cleanly
            code_nb, nb_res = invoke(
                "POST",
                "/api/projects/p_dag/beamer/frame-preview",
                {"file": "main.tex", "cursor_line": 5},
            )
            self.assertEqual(code_nb, 400)
            self.assertFalse(nb_res["is_beamer"])

            # ---------- 3. Lossless Journal Template Re-Formatter ----------
            code, jt = invoke("GET", "/api/journal/targets")
            self.assertEqual(code, 200)
            self.assertGreaterEqual(len(jt["targets"]), 6)

            for fmt in ("amsart", "elsarticle", "springer", "siam", "IEEEtran", "article"):
                conv = convert_journal_format(main_dag_tex, target_format=fmt, project_dir=pdir, prefer_compilable=True)
                out_tex = str(conv["converted_tex"])
                self.assertIn("\\newcommand{\\R}{\\mathbb{R}}", out_tex)
                self.assertIn("\\usepackage{booktabs}", out_tex)
                self.assertIn("\\begin{theorem}[Main Result]\\label{thm:main}", out_tex)
                self.assertIn("Every minimizer satisfies $\\|u\\| \\le 1$.", out_tex)
                self.assertIn("\\input{sections/proofs}", out_tex)

            # Official (non-fallback) Springer & SIAM emit official publisher documentclasses
            conv_sn = convert_journal_format(main_dag_tex, "springer", project_dir=pdir, prefer_compilable=False)
            self.assertIn("{sn-jnl}", str(conv_sn["converted_tex"]))
            conv_si = convert_journal_format(main_dag_tex, "siam", project_dir=pdir, prefer_compilable=False)
            self.assertIn("{siamart220329}", str(conv_si["converted_tex"]))

            # Apply amsart conversion via HTTP -> creates snapshot, writes file, and compiles cleanly!
            code, app_conv = invoke(
                "POST",
                "/api/projects/p_dag/journal/convert",
                {"file": "main.tex", "target_format": "amsart", "apply": True},
            )
            self.assertEqual(code, 200)
            self.assertTrue(app_conv["applied"])
            self.assertIn("\\documentclass[11pt,reqno]{amsart}", (pdir / "main.tex").read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(ctx.store.list_snapshots("p_dag")), 1)
            comp_ams = compile_tex(
                (pdir / "main.tex").read_text(encoding="utf-8"),
                pdir,
                ctx.build_root,
                "main.tex",
                "auto",
                True,
                "src",
                ctx.pdfrender_bin,
            )
            self.assertTrue(comp_ams["has_pdf"], f"Converted amsart failed to compile: {comp_ams}")

            # ---------- 4. tikz-cd Auto-Package Detection & Vision OCR tikz Mode ----------
            cd_tex = "\\documentclass{article}\n\\begin{document}\n\\begin{tikzcd}\nA \\arrow[r, \"f\"] & B\n\\end{tikzcd}\n\\end{document}\n"
            pkg_ana = analyze_packages(parse_latex(cd_tex))
            self.assertIn("tikz-cd", [m.package for m in pkg_ana.missing])

            dummy_png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
            captured_ocr_payloads: list = []

            def fake_post_json(url, payload, headers):
                captured_ocr_payloads.append(payload)
                return {
                    "choices": [
                        {
                            "message": {
                                "content": "\\begin{tikzcd}\nA \\arrow[r, \"f\"] & B\n\\end{tikzcd}"
                            }
                        }
                    ]
                }

            cli_vis = LLMClient(LLMConfig(provider="openai", api_key="sk-test-v07", model="gpt-4o-mini"))
            with mock.patch.object(cli_vis, "_http_post_json", side_effect=fake_post_json):
                tikz_ocr = cli_vis.vision_ocr(dummy_png, mode="tikz")
            self.assertEqual(tikz_ocr["page_count"], 1)
            self.assertIn("\\begin{tikzcd}", str(tikz_ocr["latex"]))
            self.assertIn("tikzcd", json.dumps(captured_ocr_payloads))

            # ---------- 5. Cross-Project Local & Cloud (hachimitex-workspace) File Import ----------
            src_local = tmp_path / "source_paper"
            src_local.mkdir()
            (src_local / "main.tex").write_text("\\documentclass{article}\n\\begin{document}Source\\end{document}\n", encoding="utf-8")
            (src_local / "my_macros.sty").write_text("\\ProvidesPackage{my_macros}\n\\newcommand{\\myop}{\\operatorname{Op}}\n", encoding="utf-8")
            (src_local / "refs.bib").write_text(
                "@article{evans2010pde,\n"
                "  title = {Partial Differential Equations},\n"
                "  author = {Lawrence C. Evans},\n"
                "  journal = {AMS Graduate Studies},\n"
                "  year = {2010},\n"
                "  doi = {10.1090/gsm/019}\n"
                "}\n"
                "@article{brezis2011fa,\n"
                "  title = {Functional Analysis, Sobolev Spaces and Partial Differential Equations},\n"
                "  author = {Haim Brezis},\n"
                "  journal = {Springer},\n"
                "  year = {2011}\n"
                "}\n",
                encoding="utf-8",
            )
            ctx.store.register_project("p_src", "Source Paper", src_local, "main.tex", "blank")

            # Seed target with 1 existing ref matching evans2010pde
            (pdir / "refs.bib").write_text(
                "@article{evans2010pde,\n"
                "  title = {Partial Differential Equations},\n"
                "  author = {Lawrence C. Evans},\n"
                "  year = {2010},\n"
                "  doi = {10.1090/gsm/019}\n"
                "}\n",
                encoding="utf-8",
            )

            # 5a. Local import: .bib smart merge (1 added, 1 dedup skipped) + .sty copy + colliding main.tex auto-rename
            code, src_list = invoke("GET", "/api/projects/p_dag/import-sources?cloud=0")
            self.assertEqual(code, 200)
            self.assertTrue(any(s["source_id"] == "p_src" for s in src_list["sources"]))

            code, flist = invoke("POST", "/api/projects/p_dag/import-sources/files", {"source_kind": "local", "source_id": "p_src"})
            self.assertEqual(code, 200)
            self.assertIn("refs.bib", [f["path"] for f in flist["files"]])

            code, imp_res = invoke(
                "POST",
                "/api/projects/p_dag/import-from-source",
                {
                    "source_kind": "local",
                    "source_id": "p_src",
                    "file_paths": ["refs.bib", "my_macros.sty", "main.tex"],
                    "bib_mode": "merge",
                    "target_bib": "refs.bib",
                },
            )
            self.assertEqual(code, 200)
            self.assertEqual(imp_res["total_bib_added"], 1)
            self.assertEqual(imp_res["total_bib_skipped"], 1)
            self.assertTrue((pdir / "my_macros.sty").is_file())
            self.assertTrue((pdir / "main_imported.tex").is_file())
            # Target main.tex must NOT be overwritten!
            self.assertIn("\\documentclass[11pt,reqno]{amsart}", (pdir / "main.tex").read_text(encoding="utf-8"))

            # 5b. Cloud hachimitex-workspace import (mocked GitHub API, ZERO /user/repos GET calls!)
            ctx.store.save_github_session("gho_test_token_v07", {"login": "alice", "name": "Alice"}, auth_method="token")
            cloud_bib = (
                "@article{tao2006disp,\n"
                "  title = {Nonlinear Dispersive Equations},\n"
                "  author = {Terence Tao},\n"
                "  year = {2006}\n"
                "}\n"
                "@article{brezis2011fa,\n"
                "  title = {Functional Analysis, Sobolev Spaces and Partial Differential Equations},\n"
                "  author = {Haim Brezis},\n"
                "  year = {2011}\n"
                "}\n"
            )
            cloud_sty = "\\ProvidesPackage{cloud_theme}\n\\newcommand{\\C}{\\mathbb{C}}\n"
            api_calls: list = []

            def fake_gh_http(url, method="GET", headers=None, json_body=None, form_body=None, timeout=18):
                api_calls.append((method, url))
                if url.endswith("/repos/alice/hachimitex-workspace"):
                    return 200, {
                        "name": "hachimitex-workspace",
                        "full_name": "alice/hachimitex-workspace",
                        "owner": {"login": "alice"},
                        "private": True,
                        "default_branch": "main",
                        "clone_url": "https://github.com/alice/hachimitex-workspace.git",
                        "html_url": "https://github.com/alice/hachimitex-workspace",
                    }
                if "/git/trees/main" in url:
                    return 200, {
                        "tree": [
                            {"path": "cloud-paper-1/main.tex", "type": "blob", "size": 200},
                            {"path": "cloud-paper-1/shared.bib", "type": "blob", "size": len(cloud_bib)},
                            {"path": "cloud-paper-1/cloud_theme.sty", "type": "blob", "size": len(cloud_sty)},
                            {"path": "cloud-paper-1/main.aux", "type": "blob", "size": 90},
                        ]
                    }
                if "/contents/cloud-paper-1/shared.bib" in url:
                    return 200, {"encoding": "base64", "content": base64.b64encode(cloud_bib.encode("utf-8")).decode("ascii")}
                if "/contents/cloud-paper-1/cloud_theme.sty" in url:
                    return 200, {"encoding": "base64", "content": base64.b64encode(cloud_sty.encode("utf-8")).decode("ascii")}
                return 404, {"message": "Not Found"}

            with mock.patch.object(gh_mod, "_http_json", side_effect=fake_gh_http):
                code, srcs_all = invoke("GET", "/api/projects/p_dag/import-sources?cloud=1")
                self.assertEqual(code, 200)
                self.assertTrue(srcs_all["cloud_logged_in"])
                cloud_srcs = [s for s in srcs_all["sources"] if s["source_kind"] == "workspace_cloud"]
                self.assertEqual(len(cloud_srcs), 1)
                self.assertEqual(cloud_srcs[0]["source_id"], "cloud-paper-1")

                code, cfiles = invoke(
                    "POST",
                    "/api/projects/p_dag/import-sources/files",
                    {"source_kind": "workspace_cloud", "source_id": "cloud-paper-1"},
                )
                self.assertEqual(code, 200)
                cpaths = [f["path"] for f in cfiles["files"]]
                self.assertIn("shared.bib", cpaths)
                self.assertIn("cloud_theme.sty", cpaths)
                self.assertNotIn("main.aux", cpaths)

                code, cimp = invoke(
                    "POST",
                    "/api/projects/p_dag/import-from-source",
                    {
                        "source_kind": "workspace_cloud",
                        "source_id": "cloud-paper-1",
                        "file_paths": ["shared.bib", "cloud_theme.sty"],
                        "bib_mode": "merge",
                        "target_bib": "refs.bib",
                    },
                )
                self.assertEqual(code, 200)
                self.assertEqual(cimp["total_bib_added"], 1)  # tao2006disp added
                self.assertEqual(cimp["total_bib_skipped"], 1)  # brezis2011fa deduplicated!
                self.assertTrue((pdir / "cloud_theme.sty").is_file())
                bib_final = (pdir / "refs.bib").read_text(encoding="utf-8")
                self.assertIn("tao2006disp", bib_final)
                self.assertIn("brezis2011fa", bib_final)
                self.assertIn("evans2010pde", bib_final)

            # Privacy guardrail: NEVER scan /user/repos!
            self.assertFalse(any(m == "GET" and "/user/repos" in u for m, u in api_calls))

    def test_32_agent_section_replace_and_truncation_recovery(self) -> None:
        """Verify first-class section-level replacement patches (no old-section echo), long-section preservation, and unclosed-patch recovery."""
        from engine.agent import (
            apply_patch_to_text,
            build_agent_context,
            detect_unclosed_patch,
            extract_current_section,
            find_section_by_query,
            list_document_sections,
            parse_patches,
        )

        # 1. Long section (> 9000 chars, previously trimmed at 7500) is now preserved verbatim!
        long_para = "Let $u_n \\in H^1(\\Omega)$ satisfy the energy estimate $\\|\\nabla u_n\\|_2 \\le C$.\n" * 130
        doc = (
            "\\documentclass{amsart}\n"
            "\\begin{document}\n"
            "\\section{Introduction}\n"
            "\\label{sec:intro}\n"
            "Old intro text.\n\n"
            "\\section{Main Results}\n"
            "\\label{sec:main}\n"
            + long_para
            + "\n\\section{Proofs}\n"
            "Old proof text.\n"
            "\\end{document}\n"
        )
        sec_cur = extract_current_section(doc, cursor_line=12)
        self.assertEqual(sec_cur["title"], "Main Results")
        self.assertFalse(sec_cur.get("trimmed"))
        self.assertIn(long_para.strip()[:80], str(sec_cur["text"]))

        # 2. Section directory & flexible query matching (by title, Chinese ordinal, English ordinal)
        secs = list_document_sections(doc)
        self.assertEqual([s["title"] for s in secs], ["Introduction", "Main Results", "Proofs"])
        self.assertEqual(find_section_by_query(doc, "第2节")["title"], "Main Results")
        self.assertEqual(find_section_by_query(doc, "Section 3")["title"], "Proofs")
        self.assertEqual(find_section_by_query(doc, "introduction")["title"], "Introduction")

        # 3. Document section outline is automatically included in agent context
        ctx_text, _meta = build_agent_context(
            project_dir=Path("."),
            main_file="main.tex",
            current_file="main.tex",
            current_source=doc,
            cursor_line=4,
            selection="",
            contexts=["section"],
        )
        self.assertIn("文档章节目录", ctx_text)
        self.assertIn("\\section{Main Results}", ctx_text)
        self.assertIn("\\section{Proofs}", ctx_text)

        # 4. REPLACE_SECTION patch replaces an entire 10k-char section WITHOUT echoing the old text!
        reply_with_sec_patch = (
            "好的，已用你提供的新代码替换第 2 节。\n\n"
            '<hachimitex_patch file="main.tex" section="第2节" reason="用新代码替换 Main Results 整节">\n'
            "<<<REPLACE_SECTION\n"
            "\\begin{theorem}\\label{thm:new}\n"
            "New sharp bound holds.\n"
            "\\end{theorem}\n"
            ">>>END_SECTION\n"
            "</hachimitex_patch>"
        )
        patches = parse_patches(reply_with_sec_patch, default_file="main.tex", source_by_file={"main.tex": doc}, cursor_line=4)
        self.assertEqual(len(patches), 1)
        p0 = patches[0]
        self.assertEqual(p0["kind"], "replace_section")
        self.assertEqual(p0["section"], "Main Results")
        # Auto-preserved original \section{Main Results} + \label{sec:main} when model only wrote body!
        self.assertIn("\\section{Main Results}\n\\label{sec:main}\n\\begin{theorem}\\label{thm:new}", str(p0["replace"]))

        updated_doc, ok, _how = apply_patch_to_text(doc, str(p0["search"]), str(p0["replace"]))
        self.assertTrue(ok)
        self.assertIn("Old intro text.", updated_doc)
        self.assertIn("New sharp bound holds.", updated_doc)
        self.assertNotIn("satisfy the energy estimate", updated_doc)
        self.assertIn("Old proof text.", updated_doc)

        # 5. Unclosed / max_tokens-truncated patch is cleanly detected with partial code preserved!
        truncated_reply = (
            "正在替换第 3 节：\n"
            '<hachimitex_patch file="main.tex" section="Proofs" reason="替换证明节">\n'
            "<<<REPLACE_SECTION\n"
            "\\section{Proofs}\n"
            "\\begin{proof}\n"
            "Step 1..."
        )
        unclosed = detect_unclosed_patch(truncated_reply)
        self.assertIsNotNone(unclosed)
        assert unclosed is not None
        self.assertEqual(unclosed["section"], "Proofs")
        self.assertIn("\\begin{proof}", str(unclosed["partial_code"]))

    def test_33_v08_ai_upgrades_macros_reasoning_multifile_rebuttal_and_chat_persistence(self) -> None:
        """Verify all 8 v0.8.0 AI upgrades: per-project chat persistence, reasoning models & thinking stream,
        custom-macro auto-context, multi-file @subfiles & subfile autofix, rebuttal mode, and streaming inline edit.
        """
        import io
        from unittest import mock

        from engine.agent import (
            _detect_error_target_file,
            build_agent_context,
            extract_project_custom_macros,
            stream_agent_turn,
            stream_autofix_loop,
            stream_inline_edit,
        )
        from engine.llm import LLMClient, LLMConfig

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctx = AppContext(ROOT, tmp_path / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            h_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                ).encode("utf-8")

                class _FakeSocket:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSocket(req_head + raw_body)
                h_cls(sock, ("127.0.0.1", 0), None)
                head, _, payload = sock._out.getvalue().partition(b"\r\n\r\n")
                status_code = int(head.splitlines()[0].decode().split()[1])
                return status_code, payload.decode("utf-8", errors="replace")

            # ---------- 1. Per-Project Persisted AI Chat History Isolation ----------
            p_a = tmp_path / "proj_a"
            p_b = tmp_path / "proj_b"
            p_a.mkdir()
            p_b.mkdir()
            (p_a / "main.tex").write_text("\\documentclass{article}\n\\begin{document}A\\end{document}\n", encoding="utf-8")
            (p_b / "main.tex").write_text("\\documentclass{article}\n\\begin{document}B\\end{document}\n", encoding="utf-8")
            ctx.store.register_project("proj_a", "Paper A", p_a, "main.tex", "blank")
            ctx.store.register_project("proj_b", "Paper B", p_b, "main.tex", "blank")

            c, raw = invoke(
                "PUT",
                "/api/projects/proj_a/ai-chat",
                {
                    "messages": [{"role": "user", "content": "check Thm 1", "images": [{"dataUrl": "data:image/png;base64,HUGE"}]}],
                    "history": [{"role": "user", "content": "check Thm 1"}],
                    "usage": {"prompt": 100, "completion": 50, "total": 150},
                },
            )
            self.assertEqual(c, 200)
            c, raw_a = invoke("GET", "/api/projects/proj_a/ai-chat")
            data_a = json.loads(raw_a)
            self.assertEqual(len(data_a["messages"]), 1)
            self.assertEqual(data_a["messages"][0]["images"], [])  # base64 stripped cleanly
            self.assertEqual(data_a["usage"]["total"], 150)

            c, raw_b = invoke("GET", "/api/projects/proj_b/ai-chat")
            self.assertEqual(json.loads(raw_b)["messages"], [])  # Paper B completely isolated!

            c, _ = invoke("POST", "/api/projects/proj_a/ai-chat/clear", {})
            self.assertEqual(c, 200)
            _, raw_a2 = invoke("GET", "/api/projects/proj_a/ai-chat")
            self.assertEqual(json.loads(raw_a2)["messages"], [])

            # ---------- 2. Reasoning Models (o4-mini no temperature, DeepSeek 8192 + reasoning_content, Gemini thought) ----------
            captured_o4 = []
            cli_o4 = LLMClient(LLMConfig(provider="openai", api_key="sk-test", model="o4-mini"))

            def fake_o4_sse(url, payload, headers):
                captured_o4.append(payload)
                yield json.dumps({"choices": [{"delta": {"content": "QED"}}]})

            with mock.patch.object(cli_o4, "_http_post_sse_lines", side_effect=fake_o4_sse):
                evs_o4 = list(cli_o4.chat_messages_stream("sys", [{"role": "user", "content": "hi"}]))
            self.assertNotIn("temperature", captured_o4[0])
            self.assertTrue(any(k == "delta" and v == "QED" for k, v in evs_o4))

            captured_ds = []
            cli_ds = LLMClient(LLMConfig(provider="deepseek", api_key="sk-ds", model="deepseek-reasoner"))

            def fake_ds_sse(url, payload, headers):
                captured_ds.append(payload)
                yield json.dumps({"choices": [{"delta": {"reasoning_content": "Step 1 check..."}}]})
                yield json.dumps({"choices": [{"delta": {"content": "Answer ok"}, "finish_reason": "stop"}]})

            with mock.patch.object(cli_ds, "_http_post_sse_lines", side_effect=fake_ds_sse):
                evs_ds = list(cli_ds.chat_messages_stream("sys", [{"role": "user", "content": "prove"}]))
            self.assertEqual(captured_ds[0].get("max_tokens"), 32768)
            self.assertTrue(any(k == "reasoning" and "Step 1" in str(v) for k, v in evs_ds))
            self.assertTrue(any(k == "delta" and "Answer ok" in str(v) for k, v in evs_ds))

            # ---------- 3. Custom Macro Auto-Injection & Multi-File @Subfiles & Rebuttal Mode ----------
            pdir = tmp_path / "multi_math"
            (pdir / "sections").mkdir(parents=True)
            (pdir / "custom_macros.sty").write_text(
                "\\ProvidesPackage{custom_macros}\n"
                "\\DeclareMathOperator{\\Tr}{Tr}\n",
                encoding="utf-8",
            )
            main_tex = (
                "\\documentclass{article}\n"
                "\\usepackage{amsmath,amssymb,amsthm}\n"
                "\\newcommand{\\R}{\\mathbb{R}}\n"
                "\\newtheorem{theorem}{Theorem}\n"
                "\\begin{document}\n"
                "\\section{Introduction}\n"
                "Let $x \\in \\R^d$.\n"
                "\\begin{theorem}\\label{thm:alpha}\n"
                "Uniform bound holds.\n"
                "\\end{theorem}\n"
                "\\input{sections/proofs}\n"
                "\\end{document}\n"
            )
            proofs_bad_tex = (
                "\\section{Proofs}\n"
                "\\begin{proof}\n"
                "By the broken command \\myUndefinedCmd we conclude.\n"
                "\\end{proof}\n"
            )
            (pdir / "main.tex").write_text(main_tex, encoding="utf-8")
            (pdir / "sections" / "proofs.tex").write_text(proofs_bad_tex, encoding="utf-8")
            ctx.store.register_project("p_multi", "Multi Math", pdir, "main.tex", "blank")

            macros_str = extract_project_custom_macros(pdir, "main.tex", "main.tex", main_tex)
            self.assertIn("\\newcommand{\\R}{\\mathbb{R}}", macros_str)
            self.assertIn("\\DeclareMathOperator{\\Tr}{Tr}", macros_str)

            ctx_blk, _ = build_agent_context(
                project_dir=pdir,
                main_file="main.tex",
                current_file="main.tex",
                current_source=main_tex,
                cursor_line=7,
                selection="",
                contexts=["section"],
                extra_files=["sections/proofs.tex"],
                mode="rebuttal",
            )
            self.assertIn("\\newcommand{\\R}{\\mathbb{R}}", ctx_blk)
            self.assertIn("\\DeclareMathOperator{\\Tr}{Tr}", ctx_blk)
            self.assertIn("@附加文件 — sections/proofs.tex", ctx_blk)
            self.assertIn("thm:alpha", ctx_blk)

            # Rebuttal demo mode yields clean rebuttal + patch
            reb_evs = list(
                stream_agent_turn(
                    llm_config=LLMConfig(provider="demo"),
                    project_dir=pdir,
                    main_file="main.tex",
                    current_file="main.tex",
                    current_source=main_tex,
                    cursor_line=7,
                    selection="",
                    messages=[{"role": "user", "content": "Reviewer 1 asks about regularity assumptions."}],
                    contexts=["section"],
                    mode="rebuttal",
                )
            )
            reb_done = next(e["data"] for e in reb_evs if e["event"] == "done")
            self.assertIn("Response to Reviewer", str(reb_done["reply"]))
            self.assertGreaterEqual(len(reb_done["patches"]), 1)

            # ---------- 4. Multi-File Subfile-Aware Auto-Fix Loop ----------
            det_file, _det_ln = _detect_error_target_file(
                pdir, "main.tex", [], "(./sections/proofs.tex\n! Undefined control sequence.\nl.3 By \\myUndefinedCmd"
            )
            self.assertEqual(det_file, "sections/proofs.tex")

            def fake_autofix_stream(self_cli, sys_p, msgs, images=None):
                patch_reply = (
                    '<hachimitex_patch file="sections/proofs.tex" reason="移除未定义命令">\n'
                    "<<<SEARCH\n"
                    "By the broken command \\myUndefinedCmd we conclude.\n"
                    "===\n"
                    "By the energy bound on $\\R^d$ we conclude.\n"
                    ">>>REPLACE\n"
                    "</hachimitex_patch>"
                )
                yield ("delta", patch_reply)
                yield ("usage", {"prompt_tokens": 50, "completion_tokens": 40, "total_tokens": 90})

            with mock.patch.object(LLMClient, "chat_messages_stream", new=fake_autofix_stream):
                af_evs = list(
                    stream_autofix_loop(
                        llm_config=LLMConfig(provider="openai", api_key="sk-test"),
                        project_dir=pdir,
                        main_file="main.tex",
                        build_root=ctx.build_root,
                        engine_pref="auto",
                        pdfrender_bin=ctx.pdfrender_bin,
                        max_rounds=2,
                    )
                )
            af_done = next(e["data"] for e in af_evs if e["event"] == "done")
            self.assertTrue(af_done["fixed"], f"Multi-file autofix did not succeed: {af_done}")
            self.assertIn("sections/proofs.tex", af_done["updated_files"])
            self.assertIn("energy bound", (pdir / "sections" / "proofs.tex").read_text(encoding="utf-8"))

            # ---------- 5. Streaming Inline Edit SSE Endpoint (/api/ai/inline-edit/stream) ----------
            c_ie, sse_ie = invoke(
                "POST",
                "/api/ai/inline-edit/stream",
                {
                    "project_id": "p_multi",
                    "current_file": "main.tex",
                    "source": main_tex,
                    "selection": "This is a very good bound.",
                    "instruction": "学术润色",
                },
            )
            self.assertEqual(c_ie, 200)
            self.assertIn("event: delta", sse_ie)
            self.assertIn("event: done", sse_ie)
            self.assertIn("highly effective", sse_ie)

    def test_34_model_output_limits_and_3round_auto_continuation(self) -> None:
        """Verify model-aware generous output caps, HTTP 400 downgrade retry, overlap stitching, and 3-round seamless auto-continuation."""
        from unittest import mock

        from engine.agent import (
            MAX_CONTINUATION_ROUNDS,
            _stitch_continuation,
            apply_patch_to_text,
            stream_agent_turn,
            stream_inline_edit,
        )
        from engine.llm import LLMClient, LLMConfig

        self.assertEqual(MAX_CONTINUATION_ROUNDS, 3)

        # 1. Model-aware output caps (thinking models get full budget, deepseek-chat keeps 8192, o4-mini uses max_completion_tokens)
        self.assertEqual(LLMClient._recommended_max_output_tokens("gemini", "gemini-2.5-flash", True), 65536)
        self.assertEqual(LLMClient._recommended_max_output_tokens("gemini", "gemini-2.0-flash", True), 8192)
        self.assertEqual(LLMClient._recommended_max_output_tokens("deepseek", "deepseek-reasoner", True), 32768)
        self.assertEqual(LLMClient._recommended_max_output_tokens("deepseek", "deepseek-chat", True), 8192)
        self.assertEqual(LLMClient._recommended_max_output_tokens("claude", "claude-sonnet-4-5", True), 32768)
        self.assertEqual(LLMClient._recommended_max_output_tokens("openai", "gpt-4.1", True), 32768)
        self.assertEqual(LLMClient._recommended_max_output_tokens("openai", "gpt-4o", True), 16384)
        self.assertEqual(LLMClient._recommended_max_output_tokens("openai", "o4-mini", True), 32768)

        # Verify Gemini 2.5 HTTP 400 fallback automatically drops 65536 -> 8192 cleanly
        gem_payloads = []
        cli_gem = LLMClient(LLMConfig(provider="gemini", api_key="AIza-test", model="gemini-2.5-pro"))

        def fake_gem_sse(url, payload, headers):
            gem_payloads.append(dict(payload["generationConfig"]))
            if payload["generationConfig"]["maxOutputTokens"] > 8192:
                raise RuntimeError("LLM API HTTP 400: maxOutputTokens exceeds limit")
            yield json.dumps({"candidates": [{"content": {"parts": [{"text": "Fallback OK"}]}, "finishReason": "STOP"}]})

        with mock.patch.object(cli_gem, "_http_post_sse_lines", side_effect=fake_gem_sse):
            evs_g = list(cli_gem.chat_messages_stream("sys", [{"role": "user", "content": "hi"}]))
        self.assertEqual(gem_payloads[0]["maxOutputTokens"], 65536)
        self.assertEqual(gem_payloads[1]["maxOutputTokens"], 8192)
        self.assertTrue(any(k == "delta" and v == "Fallback OK" for k, v in evs_g))

        # Verify o4-mini sends max_completion_tokens (not max_tokens / not temperature)
        o4_payloads = []
        cli_o4 = LLMClient(LLMConfig(provider="openai", api_key="sk-test", model="o4-mini"))

        def fake_o4_sse(url, payload, headers):
            o4_payloads.append(dict(payload))
            yield json.dumps({"choices": [{"delta": {"content": "OK"}, "finish_reason": "stop"}]})

        with mock.patch.object(cli_o4, "_http_post_sse_lines", side_effect=fake_o4_sse):
            list(cli_o4.chat_messages_stream("sys", [{"role": "user", "content": "hi"}]))
        self.assertNotIn("temperature", o4_payloads[0])
        self.assertNotIn("max_tokens", o4_payloads[0])
        self.assertEqual(o4_payloads[0].get("max_completion_tokens"), 32768)

        # 2. _stitch_continuation overlap & accidental fence/header deduplication
        st1, f1 = _stitch_continuation("...\\begin{pr", "oof}\nBody.\n\\end{proof}", inside_patch=True)
        self.assertEqual(st1, "oof}\nBody.\n\\end{proof}")
        self.assertFalse(f1)

        prev_lines = "\\section{Method}\nLet $u \\in H^1(\\Omega)$.\n\\begin{lemma}\nBound A.\n\\end{lemma}\n"
        cont_dup = "```latex\n<hachimitex_patch file=\"main.tex\" section=\"Method\">\n<<<REPLACE_SECTION\n\\begin{lemma}\nBound A.\n\\end{lemma}\n\\begin{proof}\nProof B.\n\\end{proof}\n>>>END_SECTION\n</hachimitex_patch>\n```"
        st2, f2 = _stitch_continuation(prev_lines, cont_dup, inside_patch=True)
        self.assertTrue(f2)
        self.assertNotIn("<hachimitex_patch", st2)
        self.assertNotIn("Bound A.", st2)
        self.assertIn("\\begin{proof}\nProof B.\n\\end{proof}", st2)
        self.assertTrue(st2.endswith("</hachimitex_patch>"))

        # 3. End-to-end 3-round seamless auto-continuation in stream_agent_turn (4 total segments -> 1 clean Diff patch!)
        doc = (
            "\\documentclass{article}\n\\begin{document}\n"
            "\\section{Introduction}\nIntro text.\n\n"
            "\\section{Main Proof}\n\\label{sec:main}\nOld short proof.\n\n"
            "\\section{Conclusion}\nEnd text.\n\\end{document}\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "cont_proj"
            pdir.mkdir()
            (pdir / "main.tex").write_text(doc, encoding="utf-8")

            rounds_output = [
                # Round 0 (initial): cut off mid-patch
                (
                    "已为你按整节替换输出新证明：\n"
                    '<hachimitex_patch file="main.tex" section="Main Proof" reason="替换为完整新证明">\n'
                    "<<<REPLACE_SECTION\n"
                    "\\section{Main Proof}\n\\label{sec:main}\nStep 1: Energy estimate.\n",
                    {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150, "truncated": True, "mode": "deepseek:deepseek-chat"},
                ),
                # Continuation Round 1 (repeats tail line + still cut off)
                (
                    "Step 1: Energy estimate.\nStep 2: Compactness argument.\n",
                    {"prompt_tokens": 140, "completion_tokens": 40, "total_tokens": 180, "truncated": True, "mode": "deepseek:deepseek-chat"},
                ),
                # Continuation Round 2 (wrapped in accidental ```latex fence + still cut off)
                (
                    "```latex\nStep 2: Compactness argument.\nStep 3: Passing to the li\n```",
                    {"prompt_tokens": 180, "completion_tokens": 35, "total_tokens": 215, "truncated": True, "mode": "deepseek:deepseek-chat"},
                ),
                # Continuation Round 3 (mid-word join + closes patch cleanly!)
                (
                    "mit gives the desired result.\n>>>END_SECTION\n</hachimitex_patch>",
                    {"prompt_tokens": 220, "completion_tokens": 30, "total_tokens": 250, "truncated": False, "mode": "deepseek:deepseek-chat"},
                ),
            ]
            call_idx = {"n": 0}

            def fake_multi_round_stream(self_cli, sys_p, msgs, images=None):
                idx = call_idx["n"]
                call_idx["n"] += 1
                txt, u = rounds_output[idx]
                yield ("delta", txt)
                yield ("usage", u)

            with mock.patch.object(LLMClient, "chat_messages_stream", new=fake_multi_round_stream):
                evs = list(
                    stream_agent_turn(
                        llm_config=LLMConfig(provider="deepseek", api_key="sk-fake", model="deepseek-chat"),
                        project_dir=pdir,
                        main_file="main.tex",
                        current_file="main.tex",
                        current_source=doc,
                        cursor_line=5,
                        selection="",
                        messages=[{"role": "user", "content": "用新证明替换 Main Proof 这一节"}],
                        contexts=["section"],
                    )
                )

            self.assertEqual(call_idx["n"], 4)  # 1 initial + 3 continuation rounds
            done_ev = next(e["data"] for e in evs if e["event"] == "done")
            self.assertEqual(done_ev["continuation_rounds"], 3)
            self.assertFalse(done_ev["truncated"])
            self.assertIsNone(done_ev["truncated_patch"])
            self.assertEqual(len(done_ev["patches"]), 1)
            p = done_ev["patches"][0]
            self.assertEqual(p["kind"], "replace_section")
            self.assertEqual(p["section"], "Main Proof")
            self.assertEqual(str(p["replace"]).count("Step 1: Energy estimate."), 1)
            self.assertEqual(str(p["replace"]).count("Step 2: Compactness argument."), 1)
            self.assertIn("Step 3: Passing to the limit gives the desired result.", str(p["replace"]))
            self.assertEqual(done_ev["usage"]["completion_tokens"], 50 + 40 + 35 + 30)

            updated_doc, applied_ok, _ = apply_patch_to_text(doc, str(p["search"]), str(p["replace"]))
            self.assertTrue(applied_ok)
            self.assertIn("Step 3: Passing to the limit gives the desired result.", updated_doc)
            self.assertIn("\\section{Conclusion}", updated_doc)

            # 4. Hard cap after 3 continuation rounds if STILL unclosed -> preserves partial_code cleanly
            never_closes = {"n": 0}

            def fake_never_close(self_cli, sys_p, msgs, images=None):
                n = never_closes["n"]
                never_closes["n"] += 1
                if n == 0:
                    yield ("delta", '<hachimitex_patch file="main.tex" section="Main Proof">\n<<<REPLACE_SECTION\nPart 0.\n')
                else:
                    yield ("delta", f"Part {n}.\n")
                yield ("usage", {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70, "truncated": True})

            with mock.patch.object(LLMClient, "chat_messages_stream", new=fake_never_close):
                evs_cap = list(
                    stream_agent_turn(
                        llm_config=LLMConfig(provider="deepseek", api_key="sk-fake", model="deepseek-chat"),
                        project_dir=pdir,
                        main_file="main.tex",
                        current_file="main.tex",
                        current_source=doc,
                        cursor_line=5,
                        selection="",
                        messages=[{"role": "user", "content": "replace huge section"}],
                        contexts=["section"],
                    )
                )
            self.assertEqual(never_closes["n"], 4)  # initial + max 3 continuations
            done_cap = next(e["data"] for e in evs_cap if e["event"] == "done")
            self.assertEqual(done_cap["continuation_rounds"], 3)
            self.assertTrue(done_cap["truncated"])
            self.assertIsNotNone(done_cap["truncated_patch"])
            for part_i in range(4):
                self.assertIn(f"Part {part_i}.", str(done_cap["truncated_patch"]["partial_code"]))

            # 5. Inline edit (⌘I) auto-continuation when truncated
            ie_calls = {"n": 0}

            def fake_ie_cont(self_cli, sys_p, msgs, images=None):
                n = ie_calls["n"]
                ie_calls["n"] += 1
                if n == 0:
                    yield ("delta", "First half of theorem ")
                    yield ("usage", {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40, "truncated": True})
                else:
                    yield ("delta", "of theorem and second half.")
                    yield ("usage", {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50, "truncated": False})

            with mock.patch.object(LLMClient, "chat_messages_stream", new=fake_ie_cont):
                ie_evs = list(
                    stream_inline_edit(
                        llm_config=LLMConfig(provider="openai", api_key="sk-test"),
                        current_file="main.tex",
                        selection="Old theorem.",
                        instruction="expand",
                    )
                )
            ie_done = next(e["data"] for e in ie_evs if e["event"] == "done")
            self.assertEqual(ie_calls["n"], 2)
            self.assertEqual(ie_done["revised"], "First half of theorem and second half.")
            self.assertEqual(ie_done["usage"]["continuation_rounds"], 1)

    def test_35_v09_autonomous_agent_depchain_tools_precheck_and_rules(self) -> None:
        """Verify v0.9.0 AI intelligence upgrades:
        1. Auto dependency-chain context assembly (1-hop transitive \\ref + \\cite across subfiles)
        2. Autonomous multi-step Tool-Use Agent loop (lookup_label, read_section, search_project, list_project_structure, search_papers)
        3. Patch sandbox pre-check + silent 1-round auto-repair
        4. Per-project AI writing rules / persistent memory (CRUD, append dedup, isolation, prompt injection)
        """
        import io
        from unittest import mock

        from engine.agent import (
            build_agent_context,
            execute_agent_tool,
            parse_tool_calls,
            precheck_patch,
            resolve_dependency_chain_context,
            stream_agent_turn,
        )
        from engine.llm import LLMClient, LLMConfig

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ctx = AppContext(ROOT, tmp_path / "appdata", PDFRENDER_BIN if PDFRENDER_BIN.exists() else None)
            h_cls = make_handler(ctx)

            def invoke(method: str, path: str, body: dict | None = None):
                raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
                req_head = (
                    f"{method} {path} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1\r\n"
                    f"Content-Length: {len(raw_body)}\r\n"
                    f"Content-Type: application/json\r\n\r\n"
                ).encode("utf-8")

                class _FakeSock:
                    def __init__(self, payload: bytes) -> None:
                        self._in = io.BytesIO(payload)
                        self._out = io.BytesIO()

                    def makefile(self, mode: str, *args, **kwargs):
                        return self._in if "r" in mode else self._out

                    def sendall(self, data: bytes) -> None:
                        self._out.write(data)

                    def close(self) -> None:
                        pass

                sock = _FakeSock(req_head + raw_body)
                h_cls(sock, ("127.0.0.1", 0), None)
                head, _, payload = sock._out.getvalue().partition(b"\r\n\r\n")
                status_code = int(head.splitlines()[0].decode().split()[1])
                return status_code, payload.decode("utf-8", errors="replace")

            pdir = tmp_path / "pde_paper"
            (pdir / "sections").mkdir(parents=True)
            prelim_tex = (
                "\\section{Preliminaries}\n"
                "\\begin{assumption}\\label{assump:reg}\n"
                "Assume $p > 2$ and $\\Omega \\subset \\mathbb{R}^d$ is smooth.\n"
                "\\end{assumption}\n\n"
                "\\begin{lemma}\\label{lem:energy}\n"
                "Under Assumption~\\ref{assump:reg}, there exists $C_0 > 0$ such that $\\|u\\|_{H^1} \\le C_0$.\n"
                "\\end{lemma}\n"
            )
            main_tex = (
                "\\documentclass{article}\n"
                "\\usepackage{amsmath,amssymb,amsthm}\n"
                "\\begin{document}\n"
                "\\input{sections/prelim}\n\n"
                "\\section{Main Proof}\n"
                "\\begin{theorem}\\label{thm:main}\n"
                "Global existence holds.\n"
                "\\end{theorem}\n"
                "\\begin{proof}\n"
                "By Lemma~\\ref{lem:energy} and Theorem~\\ref{thm:main}, following \\cite{evans2010}, we bound $u$.\n"
                "\\end{proof}\n"
                "\\end{document}\n"
            )
            refs_bib = (
                "@book{evans2010,\n"
                "  title={Partial Differential Equations},\n"
                "  author={Lawrence C. Evans},\n"
                "  year={2010},\n"
                "  publisher={AMS}\n"
                "}\n"
            )
            (pdir / "sections" / "prelim.tex").write_text(prelim_tex, encoding="utf-8")
            (pdir / "main.tex").write_text(main_tex, encoding="utf-8")
            (pdir / "refs.bib").write_text(refs_bib, encoding="utf-8")
            ctx.store.register_project("pde1", "PDE Paper", pdir, "main.tex", "blank")

            pdir2 = tmp_path / "other_paper"
            pdir2.mkdir()
            (pdir2 / "main.tex").write_text("\\documentclass{article}\\begin{document}Hi\\end{document}", encoding="utf-8")
            ctx.store.register_project("pde2", "Other Paper", pdir2, "main.tex", "blank")

            # ---------- 1. Auto Dependency-Chain Context (1-hop transitive \ref + \cite, skips self-label) ----------
            ctx_blk, ctx_meta = build_agent_context(
                project_dir=pdir,
                main_file="main.tex",
                current_file="main.tex",
                current_source=main_tex,
                cursor_line=11,
                selection="",
                contexts=["section"],
                project_rules="- 微分算子统一用 \\mathrm{d}x",
            )
            self.assertIn("项目专属写作规范与记忆", ctx_blk)
            self.assertIn("\\mathrm{d}x", ctx_blk)
            self.assertIn("自动追踪的引用链上下文", ctx_blk)
            self.assertIn("lem:energy", ctx_blk)
            self.assertIn("C_0 > 0", ctx_blk)
            self.assertIn("assump:reg", ctx_blk)  # 1-hop transitive expansion!
            self.assertIn("p > 2", ctx_blk)
            self.assertIn("Partial Differential Equations", ctx_blk)  # resolved \cite{evans2010}!
            self.assertTrue(any(p["id"] == "dep_chain" for p in ctx_meta["parts"]))
            self.assertTrue(any(p["id"] == "rules" for p in ctx_meta["parts"]))

            # Direct check that self-defined thm:main is NOT re-injected as upstream dep
            dep_only, dep_cnt = resolve_dependency_chain_context(
                pdir, "main.tex", "main.tex", main_tex,
                "\\begin{theorem}\\label{thm:main}X\\end{theorem}\\ref{thm:main} \\ref{lem:energy}",
            )
            self.assertNotIn("[main.tex:L7] 定理 (`\\label{thm:main}`)", dep_only)
            self.assertGreaterEqual(dep_cnt["refs"], 2)  # lem:energy + assump:reg

            # ---------- 2. Autonomous Multi-Step Tool-Use Agent Loop ----------
            tcalls = parse_tool_calls(
                '<hachimitex_tool name="lookup_label" label="lem:energy" />\n'
                '<hachimitex_tool name="search_project" query="C_0" />'
            )
            self.assertEqual(len(tcalls), 2)
            self.assertEqual(tcalls[0]["name"], "lookup_label")
            self.assertEqual(tcalls[0]["args"]["label"], "lem:energy")

            struct_res = execute_agent_tool("list_project_structure", {}, pdir, "main.tex", "main.tex", main_tex)
            self.assertIn("sections/prelim.tex", str(struct_res["output"]))
            self.assertIn("lem:energy", str(struct_res["output"]))

            fake_paper_res = {
                "results": [
                    {
                        "title": "Sobolev Spaces",
                        "authors": ["Robert A. Adams"],
                        "year": "2003",
                        "venue": "Academic Press",
                        "doi": "",
                        "url": "https://example.org/adams",
                        "cite_key": "adams2003sobolev",
                        "bibtex": "@book{adams2003sobolev,\n  title={Sobolev Spaces},\n  author={Adams, Robert A.},\n  year={2003}\n}",
                    }
                ]
            }
            tool_turn_idx = {"n": 0}
            seen_prompts: list[str] = []

            def fake_tool_agent_stream(self_cli, sys_p, msgs, images=None):
                n = tool_turn_idx["n"]
                tool_turn_idx["n"] += 1
                seen_prompts.append(str(msgs[-1]["content"]))
                if n == 0:
                    yield (
                        "delta",
                        '<hachimitex_tool name="lookup_label" label="lem:energy" />\n'
                        '<hachimitex_tool name="search_project" query="C_0" />',
                    )
                    yield ("usage", {"prompt_tokens": 120, "completion_tokens": 25, "total_tokens": 145})
                elif n == 1:
                    yield (
                        "delta",
                        '<hachimitex_tool name="read_section" file="sections/prelim.tex" section="Preliminaries" />\n'
                        '<hachimitex_tool name="search_papers" query="Sobolev Spaces" limit="1" />',
                    )
                    yield ("usage", {"prompt_tokens": 200, "completion_tokens": 30, "total_tokens": 230})
                else:
                    yield (
                        "delta",
                        "已跨文件核对 `lem:energy` 与 `assump:reg` 并补充文献引用：\n"
                        '<hachimitex_patch file="main.tex" reason="补充引用 Adams 2003">\n'
                        "<<<SEARCH\n"
                        "By Lemma~\\ref{lem:energy} and Theorem~\\ref{thm:main}, following \\cite{evans2010}, we bound $u$.\n"
                        "===\n"
                        "By Lemma~\\ref{lem:energy} (under $p > 2$) and Theorem~\\ref{thm:main}, following \\cite{evans2010, adams2003sobolev}, we bound $u$.\n"
                        ">>>REPLACE\n"
                        "</hachimitex_patch>",
                    )
                    yield ("usage", {"prompt_tokens": 300, "completion_tokens": 80, "total_tokens": 380})

            with mock.patch("engine.agent.search_papers", return_value=fake_paper_res), \
                 mock.patch.object(LLMClient, "chat_messages_stream", new=fake_tool_agent_stream):
                tool_evs = list(
                    stream_agent_turn(
                        llm_config=LLMConfig(provider="openai", api_key="sk-test", model="gpt-4.1"),
                        project_dir=pdir,
                        main_file="main.tex",
                        current_file="main.tex",
                        current_source=main_tex,
                        cursor_line=11,
                        selection="",
                        messages=[{"role": "user", "content": "核对证明依赖并补充 Sobolev 参考文献"}],
                        contexts=["section"],
                    )
                )

            self.assertEqual(tool_turn_idx["n"], 3)
            self.assertIn("C_0 > 0", seen_prompts[1])
            self.assertIn("adams2003sobolev", seen_prompts[2])
            self.assertIn("adams2003sobolev", (pdir / "refs.bib").read_text(encoding="utf-8"))
            self.assertTrue(any(e["event"] == "clear_stream_prose" for e in tool_evs))
            done_t = next(e["data"] for e in tool_evs if e["event"] == "done")
            self.assertEqual(done_t["tool_calls"], 4)
            self.assertNotIn("<hachimitex_tool", str(done_t["reply"]))
            self.assertEqual(done_t["usage"]["completion_tokens"], 25 + 30 + 80)
            self.assertEqual(len(done_t["patches"]), 1)
            self.assertTrue(done_t["patches"][0]["precheck"]["ok"])
            self.assertFalse(done_t["patches"][0]["precheck"]["auto_repaired"])

            # ---------- 3. Patch Pre-Check & Silent 1-Round Auto-Repair ----------
            bad_patch = {
                "file": "main.tex",
                "search": "Global existence holds.",
                "replace": "Global existence holds:\n\\begin{align}\n  \\|u\\|_{H^1} \\le C_0.\n",  # missing \end{align}!
            }
            chk_bad = precheck_patch(main_tex, bad_patch, project_dir=pdir, main_file="main.tex")
            self.assertFalse(chk_bad["ok"])
            self.assertTrue(len(chk_bad["issues"]) >= 1)

            rep_idx = {"n": 0}

            def fake_repair_stream(self_cli, sys_p, msgs, images=None):
                n = rep_idx["n"]
                rep_idx["n"] += 1
                if n == 0:
                    # First round outputs broken patch missing \end{align}
                    yield (
                        "delta",
                        "为你补充能量估计公式：\n"
                        '<hachimitex_patch file="main.tex" reason="补充能量估计">\n'
                        "<<<SEARCH\nGlobal existence holds.\n===\n"
                        "Global existence holds:\n\\begin{align}\n  \\|u\\|_{H^1} \\le C_0.\n"
                        ">>>REPLACE\n</hachimitex_patch>",
                    )
                    yield ("usage", {"prompt_tokens": 90, "completion_tokens": 40, "total_tokens": 130})
                else:
                    # Silent repair round receives diagnostic & fixes missing \end{align}
                    self.assertIn("预检未通过", str(msgs[-1]["content"]))
                    yield (
                        "delta",
                        '<hachimitex_patch file="main.tex" reason="补充能量估计（已修正环境闭合）">\n'
                        "<<<SEARCH\nGlobal existence holds.\n===\n"
                        "Global existence holds:\n\\begin{align}\n  \\|u\\|_{H^1} \\le C_0.\n\\end{align}\n"
                        ">>>REPLACE\n</hachimitex_patch>",
                    )
                    yield ("usage", {"prompt_tokens": 110, "completion_tokens": 45, "total_tokens": 155})

            with mock.patch.object(LLMClient, "chat_messages_stream", new=fake_repair_stream):
                rep_evs = list(
                    stream_agent_turn(
                        llm_config=LLMConfig(provider="openai", api_key="sk-test", model="gpt-4.1"),
                        project_dir=pdir,
                        main_file="main.tex",
                        current_file="main.tex",
                        current_source=main_tex,
                        cursor_line=8,
                        selection="",
                        messages=[{"role": "user", "content": "把能量估计公式补到定理中"}],
                        contexts=["section"],
                    )
                )
            self.assertEqual(rep_idx["n"], 2)
            done_rep = next(e["data"] for e in rep_evs if e["event"] == "done")
            self.assertTrue(done_rep["patch_repaired"])
            self.assertEqual(len(done_rep["patches"]), 1)
            self.assertTrue(done_rep["patches"][0]["precheck"]["ok"])
            self.assertTrue(done_rep["patches"][0]["precheck"]["auto_repaired"])
            self.assertIn("\\end{align}", str(done_rep["patches"][0]["replace"]))

            # ---------- 4. Per-Project AI Rules HTTP API (CRUD, Append Dedup, Isolation, Inline Edit Injection) ----------
            c, r1 = invoke("PUT", "/api/projects/pde1/ai-rules", {"rules": "- 微分统一用 \\mathrm{d}x"})
            self.assertEqual(c, 200)
            self.assertIn("\\mathrm{d}x", json.loads(r1)["rules"])

            c, r_app1 = invoke("POST", "/api/projects/pde1/ai-rules/append", {"rule": "目标期刊 Trans. AMS"})
            self.assertEqual(c, 200)
            d_app1 = json.loads(r_app1)
            self.assertTrue(d_app1["added"])
            self.assertIn("Trans. AMS", d_app1["rules"])

            # Duplicate append should be cleanly ignored
            c, r_app2 = invoke("POST", "/api/projects/pde1/ai-rules/append", {"rule": "目标期刊 Trans. AMS"})
            self.assertEqual(c, 200)
            self.assertFalse(json.loads(r_app2)["added"])

            # Project 2 is completely isolated
            c, r_p2 = invoke("GET", "/api/projects/pde2/ai-rules")
            self.assertEqual(c, 200)
            self.assertEqual(json.loads(r_p2)["rules"], "")

            # Inline edit endpoint automatically injects pde1's project_rules into prompt!
            captured_ie_prompt = []

            def fake_ie_rules_stream(self_cli, sys_p, msgs, images=None):
                captured_ie_prompt.append(str(msgs[0]["content"]))
                yield ("delta", "Revised with \\mathrm{d}x.")
                yield ("usage", {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40})

            with mock.patch.object(LLMClient, "chat_messages_stream", new=fake_ie_rules_stream):
                c_ie, sse_ie = invoke(
                    "POST",
                    "/api/ai/inline-edit/stream",
                    {
                        "project_id": "pde1",
                        "current_file": "main.tex",
                        "source": main_tex,
                        "selection": "Global existence holds.",
                        "instruction": "润色",
                    },
                )
            self.assertEqual(c_ie, 200)
            self.assertIn("Trans. AMS", captured_ie_prompt[0])
            self.assertIn("\\mathrm{d}x", captured_ie_prompt[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
