"""Local-First Zero-Config Zotero Linkage (SQLite + Better BibTeX `.bib` sync).

Reads local Zotero 6/7 libraries directly via a safe temporary copy of `zotero.sqlite`
(never locks a running Zotero process!) OR parses any Better BibTeX / exported `.bib` file,
converting entries cleanly into BibTeX ready for 1-click sync into the active project.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from .bibtex import parse_bib_entries

_ZOTERO_TYPE_MAP = {
    "journalArticle": "article",
    "conferencePaper": "inproceedings",
    "book": "book",
    "bookSection": "incollection",
    "thesis": "phdthesis",
    "preprint": "misc",
    "report": "techreport",
    "webpage": "misc",
}


def detect_zotero_sources() -> Dict[str, object]:
    """Auto-discover local Zotero SQLite database and exported `.bib` libraries."""
    home = Path.home()
    candidates = [
        home / "Zotero" / "zotero.sqlite",
        home / "zotero" / "zotero.sqlite",
    ]
    # Also check custom profile path if set via env
    env_zot = os.environ.get("ZOTERO_DATA_DIR", "").strip()
    if env_zot:
        candidates.insert(0, Path(env_zot).expanduser() / "zotero.sqlite")

    sqlite_path = ""
    for cand in candidates:
        if cand.is_file():
            sqlite_path = str(cand)
            break

    bib_files: List[Dict[str, str]] = []
    seen: set = set()
    scan_dirs = [home / "Zotero", home / "Documents", home / "Desktop"]
    for d in scan_dirs:
        if not d.is_dir():
            continue
        try:
            for p in sorted(d.glob("*.bib"))[:15]:
                rp = str(p.resolve())
                if rp not in seen and p.is_file():
                    seen.add(rp)
                    bib_files.append({"name": p.name, "path": str(p)})
        except OSError:
            pass

    return {
        "ok": True,
        "available": bool(sqlite_path or bib_files),
        "sqlite_path": sqlite_path,
        "bib_files": bib_files,
    }


def _make_cite_key(first_author: str, year: str, title: str, item_id: int) -> str:
    surname = re.sub(r"[^a-zA-Z0-9]+", "", (first_author or "").split(",")[0].split()[-1] if first_author else "").lower()
    if not surname:
        surname = f"zot{item_id}"
    yr = re.search(r"\b(19|20)\d{2}\b", year or "")
    y_str = yr.group(0) if yr else ""
    words = [w.lower() for w in re.findall(r"[A-Za-z]{3,}", title or "") if w.lower() not in {"the", "and", "for", "with", "from", "via", "using", "based"}]
    kw = words[0][:12] if words else ""
    return f"{surname}{y_str}{kw}" or f"zotero{item_id}"


def _format_bibtex_entry(
    entry_type: str,
    cite_key: str,
    title: str,
    authors: List[str],
    year: str,
    venue: str,
    doi: str,
    url: str,
) -> str:
    lines = [f"@{entry_type}{{{cite_key},"]
    if title:
        lines.append(f"  title     = {{{title}}},")
    if authors:
        lines.append(f"  author    = {{{' and '.join(authors)}}},")
    if year:
        yr_m = re.search(r"\b(19|20)\d{2}\b", year)
        lines.append(f"  year      = {{{yr_m.group(0) if yr_m else year}}},")
    if venue:
        vfield = "booktitle" if entry_type in {"inproceedings", "incollection"} else ("publisher" if entry_type == "book" else "journal")
        lines.append(f"  {vfield:<9} = {{{venue}}},")
    if doi:
        lines.append(f"  doi       = {{{doi}}},")
    if url and not doi:
        lines.append(f"  url       = {{{url}}},")
    if len(lines) > 1 and lines[-1].endswith(","):
        lines[-1] = lines[-1][:-1]
    lines.append("}")
    return "\n".join(lines)


def read_zotero_sqlite(
    sqlite_path: Path,
    query: str = "",
    collection_id: Optional[int] = None,
    limit: int = 80,
) -> Dict[str, object]:
    """Safely read Zotero items & collections from a temp copy of `zotero.sqlite`."""
    if not sqlite_path.is_file():
        raise ValueError(f"未找到 Zotero 数据库文件：{sqlite_path}")

    with tempfile.TemporaryDirectory() as td:
        tmp_db = Path(td) / "zotero.sqlite"
        shutil.copy2(sqlite_path, tmp_db)
        for suffix in ("-wal", "-shm"):
            side = Path(str(sqlite_path) + suffix)
            if side.is_file():
                try:
                    shutil.copy2(side, Path(str(tmp_db) + suffix))
                except OSError:
                    pass

        conn = sqlite3.connect(str(tmp_db))
        conn.row_factory = sqlite3.Row
        try:
            # 1. Read collections
            collections: List[Dict[str, object]] = []
            try:
                for row in conn.execute("SELECT collectionID, collectionName FROM collections ORDER BY collectionName"):
                    collections.append({"id": int(row["collectionID"]), "name": str(row["collectionName"])})
            except sqlite3.OperationalError:
                pass

            # 2. Read non-attachment / non-note / non-deleted items
            sql = """
                SELECT i.itemID, it.typeName, i.dateModified
                FROM items i
                JOIN itemTypes it ON i.itemTypeID = it.itemTypeID
                LEFT JOIN deletedItems di ON i.itemID = di.itemID
                WHERE di.itemID IS NULL
                  AND it.typeName NOT IN ('attachment', 'note', 'annotation')
            """
            params: List[object] = []
            if collection_id is not None:
                sql += " AND i.itemID IN (SELECT itemID FROM collectionItems WHERE collectionID = ?)"
                params.append(int(collection_id))
            sql += " ORDER BY i.dateModified DESC LIMIT 400"

            item_rows = conn.execute(sql, params).fetchall()
            if not item_rows:
                return {"ok": True, "source": "zotero_sqlite", "collections": collections, "entries": []}

            item_ids = [int(r["itemID"]) for r in item_rows]
            placeholders = ",".join("?" for _ in item_ids)

            # Batch load fields
            fields_by_item: Dict[int, Dict[str, str]] = {iid: {} for iid in item_ids}
            f_sql = f"""
                SELECT id.itemID, f.fieldName, idv.value
                FROM itemData id
                JOIN fields f ON id.fieldID = f.fieldID
                JOIN itemDataValues idv ON id.valueID = idv.valueID
                WHERE id.itemID IN ({placeholders})
                  AND f.fieldName IN ('title', 'date', 'publicationTitle', 'proceedingsTitle', 'bookTitle', 'publisher', 'DOI', 'url', 'extra')
            """
            for r in conn.execute(f_sql, item_ids):
                fields_by_item[int(r["itemID"])][str(r["fieldName"])] = str(r["value"] or "")

            # Batch load creators
            creators_by_item: Dict[int, List[str]] = {iid: [] for iid in item_ids}
            c_sql = f"""
                SELECT ic.itemID, c.firstName, c.lastName
                FROM itemCreators ic
                JOIN creators c ON ic.creatorID = c.creatorID
                WHERE ic.itemID IN ({placeholders})
                ORDER BY ic.orderIndex ASC
            """
            for r in conn.execute(c_sql, item_ids):
                last = str(r["lastName"] or "").strip()
                first = str(r["firstName"] or "").strip()
                full = f"{last}, {first}" if (last and first) else (last or first)
                if full:
                    creators_by_item[int(r["itemID"])].append(full)

            kw = (query or "").strip().lower()
            entries: List[Dict[str, object]] = []
            used_keys: set = set()

            for r in item_rows:
                iid = int(r["itemID"])
                tname = str(r["typeName"])
                flds = fields_by_item.get(iid, {})
                title = flds.get("title", "").strip()
                if not title:
                    continue
                authors = creators_by_item.get(iid, [])
                year = flds.get("date", "").strip()
                venue = (
                    flds.get("publicationTitle")
                    or flds.get("proceedingsTitle")
                    or flds.get("bookTitle")
                    or flds.get("publisher")
                    or ""
                ).strip()
                doi = flds.get("DOI", "").strip()
                url = flds.get("url", "").strip()

                # Respect Better BibTeX pinned Citation Key in `extra` field if present!
                ck_match = re.search(r"Citation Key:\s*([^\s\r\n]+)", flds.get("extra", ""))
                base_key = ck_match.group(1) if ck_match else _make_cite_key(authors[0] if authors else "", year, title, iid)
                key = base_key
                n_dup = 2
                while key in used_keys:
                    key = f"{base_key}_{n_dup}"
                    n_dup += 1
                used_keys.add(key)

                if kw:
                    hay = f"{key} {title} {' '.join(authors)} {year} {venue} {doi}".lower()
                    if kw not in hay:
                        continue

                btype = _ZOTERO_TYPE_MAP.get(tname, "misc")
                yr_m = re.search(r"\b(19|20)\d{2}\b", year)
                bib = _format_bibtex_entry(btype, key, title, authors, year, venue, doi, url)
                entries.append(
                    {
                        "key": key,
                        "type": btype,
                        "title": title,
                        "authors": "; ".join(authors[:4]) + (" et al." if len(authors) > 4 else ""),
                        "year": yr_m.group(0) if yr_m else year[:4],
                        "venue": venue,
                        "doi": doi,
                        "bibtex": bib,
                    }
                )
                if len(entries) >= limit:
                    break

            return {
                "ok": True,
                "source": "zotero_sqlite",
                "path": str(sqlite_path),
                "collections": collections,
                "entries": entries,
            }
        finally:
            conn.close()


def read_external_bib_file(bib_path: Path, query: str = "", limit: int = 120) -> Dict[str, object]:
    """Read entries from any Better BibTeX / Zotero exported `.bib` file."""
    if not bib_path.is_file():
        raise ValueError(f"未找到 .bib 文件：{bib_path}")
    text = bib_path.read_text(encoding="utf-8", errors="replace")
    parsed = parse_bib_entries(text)
    kw = (query or "").strip().lower()
    entries: List[Dict[str, object]] = []
    for e in parsed:
        key = str(e.get("key") or "")
        title = str(e.get("title") or "")
        author = str(e.get("author") or "")
        year = str(e.get("year") or "")
        venue = str(e.get("venue") or "")
        raw_bib = str(e.get("raw") or "")
        if kw and kw not in f"{key} {title} {author} {year} {venue}".lower():
            continue
        entries.append(
            {
                "key": key,
                "type": str(e.get("type") or "article"),
                "title": title or key,
                "authors": author,
                "year": year,
                "venue": venue,
                "bibtex": raw_bib,
            }
        )
        if len(entries) >= limit:
            break
    return {
        "ok": True,
        "source": "bib_file",
        "path": str(bib_path),
        "collections": [],
        "entries": entries,
    }
