"""Multi-Source Academic Paper Search & BibTeX Auto-Adder (zero external dependencies).

Supports parallel querying & deduplicated merging across:
- Crossref REST API (DOIs, IEEE, ACM, Springer, Nature, Elsevier, journals/conferences)
- arXiv Atom API (arXiv IDs, URLs, CS/AI/Math/Physics preprints)
- DBLP JSON API (top CS venues: NeurIPS, ICML, ICLR, CVPR, ACL, SIGCOMM, etc.)
- Semantic Scholar Graph API (citation counts & official BibTeX when unthrottled)

Also manages reading, deduplicating, appending to project `.bib` files, and
optionally wiring `\\bibliographystyle` / `\\bibliography` into `main.tex`.
"""

from __future__ import annotations

import concurrent.futures
import json
import re
import ssl
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from .parser import parse_latex

USER_AGENT = "Hachimitex/0.2 (mailto:support@hachimitex.local)"

_DOI_RE = re.compile(r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", re.IGNORECASE)
_ARXIV_URL_RE = re.compile(
    r"(?:https?://)?arxiv\.org/(?:abs|pdf)/([a-z\-]+(?:\.[A-Z]{2})?/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?",
    re.IGNORECASE,
)
_ARXIV_ID_RE = re.compile(r"^(?:arXiv:)?(\d{4}\.\d{4,5})(?:v\d+)?$", re.IGNORECASE)
_ARXIV_DOI_RE = re.compile(r"10\.48550/arXiv\.(\d{4}\.\d{4,5})", re.IGNORECASE)

_TITLE_STOPWORDS: Set[str] = {
    "a", "an", "the", "on", "of", "in", "for", "to", "with", "by", "from", "and",
    "or", "via", "using", "towards", "toward", "towards:", "beyond", "under",
    "into", "at", "as", "is", "are", "be", "its", "their", "our", "new",
}

_BIB_ENTRY_RE = re.compile(
    r"@([A-Za-z]+)\s*\{\s*([^,\s]+)\s*,([\s\S]*?)(?=\n@|\Z)",
    re.MULTILINE,
)


@dataclass
class PaperRecord:
    title: str
    authors: List[str] = field(default_factory=list)
    year: str = ""
    venue: str = ""
    entry_type: str = "article"  # 'inproceedings', 'article', 'misc', 'book'
    doi: str = ""
    arxiv_id: str = ""
    url: str = ""
    volume: str = ""
    number: str = ""
    pages: str = ""
    publisher: str = ""
    primary_category: str = ""
    citation_count: Optional[int] = None
    abstract: str = ""
    sources: List[str] = field(default_factory=list)
    cite_key: str = ""
    bibtex: str = ""

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


def detect_query_kind(raw_query: str) -> Tuple[str, str]:
    """Classify user query into ('doi', doi), ('arxiv', arxiv_id), or ('text', query)."""
    q = raw_query.strip()
    if not q:
        return "text", ""

    m_arxiv_doi = _ARXIV_DOI_RE.search(q)
    if m_arxiv_doi:
        return "arxiv", m_arxiv_doi.group(1)

    m_arxiv_url = _ARXIV_URL_RE.search(q)
    if m_arxiv_url:
        return "arxiv", m_arxiv_url.group(1)

    m_arxiv_id = _ARXIV_ID_RE.fullmatch(q)
    if m_arxiv_id:
        return "arxiv", m_arxiv_id.group(1)

    m_doi = _DOI_RE.search(q)
    if m_doi and (len(q) <= len(m_doi.group(0)) + 12 or q.lower().startswith(("10.", "doi:", "http"))):
        doi = m_doi.group(1).rstrip(".,;)]")
        return "doi", doi

    return "text", q


def _to_ascii_slug(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text)
    ascii_only = norm.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-zA-Z0-9]+", "", ascii_only).lower()


def _extract_first_author_surname(authors: List[str]) -> str:
    if not authors:
        return "paper"
    first = authors[0].strip()
    if not first:
        return "paper"
    if "," in first:
        surname = first.split(",", 1)[0].strip()
    else:
        parts = [p for p in re.split(r"\s+", first) if p]
        surname = parts[-1] if parts else first
    slug = _to_ascii_slug(surname)
    return slug or "paper"


def _extract_title_keyword(title: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii"))
    for w in words:
        lw = w.lower()
        if len(lw) >= 3 and lw not in _TITLE_STOPWORDS and not lw.isdigit():
            return lw
    for w in words:
        lw = w.lower()
        if lw:
            return lw
    return "ref"


def generate_cite_key(
    title: str,
    authors: List[str],
    year: str,
    existing_keys: Optional[Set[str]] = None,
) -> str:
    """Generate a clean, readable BibTeX cite key like `vaswani2017attention`."""
    surname = _extract_first_author_surname(authors)
    yr = re.sub(r"[^0-9]", "", str(year))[:4]
    kw = _extract_title_keyword(title)
    base = f"{surname}{yr}{kw}"
    if not existing_keys or base not in existing_keys:
        return base
    for suffix in "bcdefghijklmnopqrstuvwxyz":
        cand = f"{base}_{suffix}"
        if cand not in existing_keys:
            return cand
    idx = 2
    while f"{base}_{idx}" in existing_keys:
        idx += 1
    return f"{base}_{idx}"


def _escape_bibtex_value(val: str) -> str:
    """Escape unescaped LaTeX special characters inside BibTeX field values."""
    s = re.sub(r"\s+", " ", val).strip()
    s = re.sub(r"(?<!\\)&", r"\&", s)
    s = re.sub(r"(?<!\\)%", r"\%", s)
    s = re.sub(r"(?<!\\)#", r"\#", s)
    s = re.sub(r"(?<!\\)_", r"\_", s)
    return s


def _protect_title_case(title: str) -> str:
    """Protect acronyms and CamelCase tokens (e.g., LLM, GPT-4, IEEE, LaTeX) with braces."""
    escaped = _escape_bibtex_value(title)

    def _wrap(m: re.Match) -> str:
        word = m.group(0)
        if word.startswith("{") and word.endswith("}"):
            return word
        # Preserve ALL-CAPS acronyms (len >= 2) or mixed internal capitals like LaTeX/ResNet/PyTorch
        has_internal_upper = any(c.isupper() for c in word[1:])
        is_all_upper = len(word) >= 2 and word.isupper()
        if has_internal_upper or is_all_upper:
            return "{" + word + "}"
        return word

    return re.sub(r"\b[A-Za-z][A-Za-z0-9\-]*\b", _wrap, escaped)


def format_bibtex(rec: PaperRecord, existing_keys: Optional[Set[str]] = None) -> Tuple[str, str]:
    """Generate (cite_key, formatted_bibtex) for a PaperRecord."""
    key = rec.cite_key or generate_cite_key(rec.title, rec.authors, rec.year, existing_keys)
    etype = rec.entry_type or "article"
    if etype == "article" and not rec.venue and rec.arxiv_id:
        etype = "misc"

    fields: List[Tuple[str, str]] = []
    if rec.title:
        fields.append(("title", _protect_title_case(rec.title)))
    if rec.authors:
        author_str = " and ".join(_escape_bibtex_value(a) for a in rec.authors if a.strip())
        if author_str:
            fields.append(("author", author_str))

    if etype == "inproceedings":
        if rec.venue:
            fields.append(("booktitle", _escape_bibtex_value(rec.venue)))
    elif etype == "article":
        if rec.venue:
            fields.append(("journal", _escape_bibtex_value(rec.venue)))
    elif etype == "book":
        if rec.publisher or rec.venue:
            fields.append(("publisher", _escape_bibtex_value(rec.publisher or rec.venue)))
    else:
        if rec.venue and "arxiv" not in rec.venue.lower():
            fields.append(("howpublished", _escape_bibtex_value(rec.venue)))

    if rec.year:
        fields.append(("year", re.sub(r"[^0-9]", "", str(rec.year))[:4] or str(rec.year)))
    if rec.volume:
        fields.append(("volume", _escape_bibtex_value(rec.volume)))
    if rec.number:
        fields.append(("number", _escape_bibtex_value(rec.number)))
    if rec.pages:
        fields.append(("pages", _escape_bibtex_value(rec.pages.replace("–", "--").replace("—", "--"))))
    if rec.publisher and etype != "book":
        fields.append(("publisher", _escape_bibtex_value(rec.publisher)))
    if rec.doi:
        fields.append(("doi", rec.doi.strip()))
    if rec.arxiv_id:
        fields.append(("eprint", rec.arxiv_id.strip()))
        fields.append(("archivePrefix", "arXiv"))
        if rec.primary_category:
            fields.append(("primaryClass", rec.primary_category.strip()))
    elif rec.url and not rec.doi:
        fields.append(("url", rec.url.strip()))

    pad = max((len(k) for k, _ in fields), default=6)
    body_lines = [f"  {k.ljust(pad)} = {{{v}}}" for k, v in fields]
    bibtex = f"@{etype}{{{key},\n" + ",\n".join(body_lines) + "\n}"
    return key, bibtex


def _http_get(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 7.0) -> bytes:
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.read()


# ---------- Source 1: Crossref ----------
def _parse_crossref_item(item: Dict[str, object]) -> Optional[PaperRecord]:
    titles = item.get("title")
    title = ""
    if isinstance(titles, list) and titles:
        title = str(titles[0])
    elif isinstance(titles, str):
        title = titles
    title = re.sub(r"<[^>]+>", "", title).strip()
    if not title:
        return None

    authors: List[str] = []
    for a in (item.get("author") or []):
        if not isinstance(a, dict):
            continue
        fam = str(a.get("family") or "").strip()
        giv = str(a.get("given") or "").strip()
        if fam and giv:
            authors.append(f"{fam}, {giv}")
        elif fam:
            authors.append(fam)
        elif a.get("name"):
            authors.append(str(a["name"]).strip())

    year = ""
    for date_key in ("published-print", "published-online", "issued", "created"):
        d = item.get(date_key)
        if isinstance(d, dict):
            parts = d.get("date-parts")
            if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
                year = str(parts[0][0])
                break

    containers = item.get("container-title")
    venue = str(containers[0]).strip() if isinstance(containers, list) and containers else ""
    cr_type = str(item.get("type") or "").lower()
    if "proceedings" in cr_type:
        entry_type = "inproceedings"
    elif "book" in cr_type or "monograph" in cr_type:
        entry_type = "book"
    elif "journal" in cr_type or venue:
        entry_type = "article"
    else:
        entry_type = "misc"

    doi = str(item.get("DOI") or "").strip()
    arxiv_id = ""
    m_ax = _ARXIV_DOI_RE.search(doi)
    if m_ax:
        arxiv_id = m_ax.group(1)

    abstract = re.sub(r"<[^>]+>", "", str(item.get("abstract") or "")).strip()
    cites = item.get("is-referenced-by-count")
    citation_count = int(cites) if isinstance(cites, int) else None

    return PaperRecord(
        title=title,
        authors=authors,
        year=year,
        venue=venue,
        entry_type=entry_type,
        doi=doi,
        arxiv_id=arxiv_id,
        url=str(item.get("URL") or (f"https://doi.org/{doi}" if doi else "")),
        volume=str(item.get("volume") or ""),
        number=str(item.get("issue") or ""),
        pages=str(item.get("page") or ""),
        publisher=str(item.get("publisher") or ""),
        citation_count=citation_count,
        abstract=abstract[:400],
        sources=["Crossref"],
    )


def search_crossref(query: str, limit: int = 8, is_doi: bool = False) -> List[PaperRecord]:
    if is_doi:
        url = f"https://api.crossref.org/works/{urllib.parse.quote(query, safe='')}"
        raw = _http_get(url, headers={"Accept": "application/json"})
        data = json.loads(raw.decode("utf-8", errors="replace"))
        msg = data.get("message")
        if isinstance(msg, dict):
            rec = _parse_crossref_item(msg)
            return [rec] if rec else []
        return []

    qs = urllib.parse.urlencode({"query": query, "rows": str(limit)})
    url = f"https://api.crossref.org/works?{qs}"
    raw = _http_get(url, headers={"Accept": "application/json"})
    data = json.loads(raw.decode("utf-8", errors="replace"))
    items = (data.get("message") or {}).get("items") or []
    out: List[PaperRecord] = []
    for it in items:
        if isinstance(it, dict):
            rec = _parse_crossref_item(it)
            if rec:
                out.append(rec)
    return out


# ---------- Source 2: arXiv ----------
def _parse_arxiv_atom(xml_bytes: bytes) -> List[PaperRecord]:
    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "arxiv": "http://arxiv.org/schemas/atom",
    }
    root = ET.fromstring(xml_bytes)
    out: List[PaperRecord] = []
    for entry in root.findall("atom:entry", ns):
        title_el = entry.find("atom:title", ns)
        title = re.sub(r"\s+", " ", (title_el.text or "")).strip() if title_el is not None else ""
        if not title or title.lower() == "error":
            continue

        id_el = entry.find("atom:id", ns)
        id_url = (id_el.text or "").strip() if id_el is not None else ""
        m_id = re.search(r"/abs/([^/?#]+)$", id_url)
        arxiv_id = re.sub(r"v\d+$", "", m_id.group(1)) if m_id else ""

        authors: List[str] = []
        for a_el in entry.findall("atom:author", ns):
            n_el = a_el.find("atom:name", ns)
            if n_el is not None and n_el.text and n_el.text.strip():
                authors.append(n_el.text.strip())

        pub_el = entry.find("atom:published", ns)
        year = (pub_el.text or "")[:4] if pub_el is not None else ""

        sum_el = entry.find("atom:summary", ns)
        abstract = re.sub(r"\s+", " ", (sum_el.text or "")).strip() if sum_el is not None else ""

        doi_el = entry.find("arxiv:doi", ns)
        doi = (doi_el.text or "").strip() if doi_el is not None else ""

        jref_el = entry.find("arxiv:journal_ref", ns)
        jref = (jref_el.text or "").strip() if jref_el is not None else ""

        pcat_el = entry.find("arxiv:primary_category", ns)
        pcat = pcat_el.attrib.get("term", "") if pcat_el is not None else ""

        venue = jref or (f"arXiv preprint arXiv:{arxiv_id}" if arxiv_id else "arXiv preprint")
        entry_type = "article" if jref else "misc"

        out.append(
            PaperRecord(
                title=title,
                authors=authors,
                year=year,
                venue=venue,
                entry_type=entry_type,
                doi=doi,
                arxiv_id=arxiv_id,
                url=f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else id_url,
                primary_category=pcat,
                abstract=abstract[:400],
                sources=["arXiv"],
            )
        )
    return out


def search_arxiv(query: str, limit: int = 8, is_id: bool = False) -> List[PaperRecord]:
    if is_id:
        qs = urllib.parse.urlencode({"id_list": query})
    else:
        qs = urllib.parse.urlencode({"search_query": f"all:{query}", "start": "0", "max_results": str(limit)})
    url = f"https://export.arxiv.org/api/query?{qs}"
    raw = _http_get(url)
    return _parse_arxiv_atom(raw)


# ---------- Source 3: DBLP ----------
def _parse_dblp_json(data: Dict[str, object]) -> List[PaperRecord]:
    hits = (((data.get("result") or {}).get("hits") or {}).get("hit")) or []
    out: List[PaperRecord] = []
    for hit in hits:
        info = hit.get("info") if isinstance(hit, dict) else None
        if not isinstance(info, dict):
            continue
        title = str(info.get("title") or "").strip().rstrip(".")
        if not title:
            continue

        raw_authors = (info.get("authors") or {}).get("author")
        if isinstance(raw_authors, dict):
            raw_authors = [raw_authors]
        elif isinstance(raw_authors, str):
            raw_authors = [{"text": raw_authors}]
        authors: List[str] = []
        for a in (raw_authors or []):
            name = a.get("text") if isinstance(a, dict) else str(a)
            if name:
                # Strip DBLP homonym numbers like "Wei Wang 0001"
                clean_name = re.sub(r"\s+\d{4}$", "", str(name).strip())
                authors.append(clean_name)

        venue = str(info.get("venue") or "").strip()
        if isinstance(info.get("venue"), list):
            venue = " / ".join(str(v) for v in info["venue"])
        dtype = str(info.get("type") or "").lower()
        if "conference" in dtype or "workshop" in dtype:
            entry_type = "inproceedings"
        elif "book" in dtype:
            entry_type = "book"
        elif venue.lower() == "corr":
            entry_type = "misc"
            venue = "arXiv (CoRR)"
        else:
            entry_type = "article"

        doi = str(info.get("doi") or "").strip()
        arxiv_id = ""
        ee = info.get("ee")
        ee_str = ee[0] if isinstance(ee, list) and ee else str(ee or "")
        m_ax = _ARXIV_URL_RE.search(ee_str) or _ARXIV_DOI_RE.search(doi)
        if m_ax:
            arxiv_id = m_ax.group(1)

        out.append(
            PaperRecord(
                title=title,
                authors=authors,
                year=str(info.get("year") or "").strip(),
                venue=venue,
                entry_type=entry_type,
                doi=doi,
                arxiv_id=arxiv_id,
                url=ee_str or str(info.get("url") or ""),
                volume=str(info.get("volume") or ""),
                number=str(info.get("number") or ""),
                pages=str(info.get("pages") or ""),
                sources=["DBLP"],
            )
        )
    return out


def search_dblp(query: str, limit: int = 8) -> List[PaperRecord]:
    qs = urllib.parse.urlencode({"q": query, "format": "json", "h": str(limit)})
    url = f"https://dblp.org/search/publ/api?{qs}"
    raw = _http_get(url, headers={"Accept": "application/json"})
    data = json.loads(raw.decode("utf-8", errors="replace"))
    return _parse_dblp_json(data)


# ---------- Source 4: Semantic Scholar ----------
def _parse_s2_item(item: Dict[str, object]) -> Optional[PaperRecord]:
    title = str(item.get("title") or "").strip()
    if not title:
        return None
    authors = [
        str(a.get("name")).strip()
        for a in (item.get("authors") or [])
        if isinstance(a, dict) and a.get("name")
    ]
    ext_ids = item.get("externalIds") if isinstance(item.get("externalIds"), dict) else {}
    doi = str(ext_ids.get("DOI") or "").strip()
    arxiv_id = str(ext_ids.get("ArXiv") or "").strip()
    venue = str(item.get("venue") or "").strip()
    if not venue and isinstance(item.get("journal"), dict):
        venue = str(item["journal"].get("name") or "").strip()

    pub_types = [str(x).lower() for x in (item.get("publicationTypes") or [])]
    if "conference" in pub_types:
        entry_type = "inproceedings"
    elif "journalarticle" in pub_types or venue:
        entry_type = "article"
    else:
        entry_type = "misc"

    cites = item.get("citationCount")
    citation_count = int(cites) if isinstance(cites, int) else None

    return PaperRecord(
        title=title,
        authors=authors,
        year=str(item.get("year") or ""),
        venue=venue or (f"arXiv preprint arXiv:{arxiv_id}" if arxiv_id else ""),
        entry_type=entry_type,
        doi=doi,
        arxiv_id=arxiv_id,
        url=str(item.get("url") or ""),
        citation_count=citation_count,
        abstract=str(item.get("abstract") or "")[:400],
        sources=["Semantic Scholar"],
    )


def search_semantic_scholar(query: str, limit: int = 8) -> List[PaperRecord]:
    fields = "title,authors,year,venue,journal,publicationTypes,citationCount,externalIds,url,abstract"
    qs = urllib.parse.urlencode({"query": query, "limit": str(limit), "fields": fields})
    url = f"https://api.semanticscholar.org/graph/v1/paper/search?{qs}"
    raw = _http_get(url, headers={"Accept": "application/json"}, timeout=6.0)
    data = json.loads(raw.decode("utf-8", errors="replace"))
    out: List[PaperRecord] = []
    for item in (data.get("data") or []):
        if isinstance(item, dict):
            rec = _parse_s2_item(item)
            if rec:
                out.append(rec)
    return out


# ---------- Merge, Deduplicate & Rank ----------
def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", title.lower())


def _is_preprint_venue(venue: str) -> bool:
    v = venue.lower().strip()
    return not v or "arxiv" in v or v == "corr"


def merge_and_rank_papers(
    records: List[PaperRecord],
    query: str,
    existing_keys: Optional[Set[str]] = None,
    limit: int = 12,
) -> List[PaperRecord]:
    """Deduplicate records across APIs by DOI / arXiv ID / normalized title and rank."""
    merged: List[PaperRecord] = []
    by_doi: Dict[str, int] = {}
    by_arxiv: Dict[str, int] = {}
    by_title: Dict[str, int] = {}

    for rec in records:
        doi_k = rec.doi.lower().strip()
        ax_k = rec.arxiv_id.lower().strip()
        t_k = _norm_title(rec.title)
        if not t_k:
            continue

        match_idx: Optional[int] = None
        if doi_k and doi_k in by_doi:
            match_idx = by_doi[doi_k]
        elif ax_k and ax_k in by_arxiv:
            match_idx = by_arxiv[ax_k]
        elif t_k in by_title:
            match_idx = by_title[t_k]

        if match_idx is None:
            idx = len(merged)
            merged.append(rec)
            if doi_k:
                by_doi[doi_k] = idx
            if ax_k:
                by_arxiv[ax_k] = idx
            by_title[t_k] = idx
        else:
            cur = merged[match_idx]
            for s in rec.sources:
                if s not in cur.sources:
                    cur.sources.append(s)
            # Prefer real published venue over bare arXiv/CoRR preprint
            if _is_preprint_venue(cur.venue) and not _is_preprint_venue(rec.venue):
                cur.venue = rec.venue
                cur.entry_type = rec.entry_type
            elif not cur.venue and rec.venue:
                cur.venue = rec.venue
            if not cur.doi and rec.doi:
                cur.doi = rec.doi
                by_doi[rec.doi.lower().strip()] = match_idx
            if not cur.arxiv_id and rec.arxiv_id:
                cur.arxiv_id = rec.arxiv_id
                by_arxiv[rec.arxiv_id.lower().strip()] = match_idx
            if len(rec.authors) > len(cur.authors):
                cur.authors = rec.authors
            if not cur.year and rec.year:
                cur.year = rec.year
            if not cur.pages and rec.pages:
                cur.pages = rec.pages
            if not cur.volume and rec.volume:
                cur.volume = rec.volume
            if not cur.number and rec.number:
                cur.number = rec.number
            if not cur.publisher and rec.publisher:
                cur.publisher = rec.publisher
            if not cur.primary_category and rec.primary_category:
                cur.primary_category = rec.primary_category
            if not cur.abstract and rec.abstract:
                cur.abstract = rec.abstract
            if rec.citation_count is not None:
                if cur.citation_count is None or rec.citation_count > cur.citation_count:
                    cur.citation_count = rec.citation_count

    q_norm = _norm_title(query)
    q_tokens = set(re.findall(r"[a-z0-9\u4e00-\u9fff]{2,}", query.lower()))

    def _score(r: PaperRecord) -> float:
        t_norm = _norm_title(r.title)
        score = 0.0
        if q_norm and t_norm == q_norm:
            score += 100.0
        elif q_norm and q_norm in t_norm:
            score += 45.0
        if q_tokens:
            t_tokens = set(re.findall(r"[a-z0-9\u4e00-\u9fff]{2,}", (r.title + " " + " ".join(r.authors)).lower()))
            overlap = len(q_tokens & t_tokens) / max(1, len(q_tokens))
            score += overlap * 40.0
        if not _is_preprint_venue(r.venue):
            score += 10.0
        if r.doi:
            score += 4.0
        if len(r.sources) > 1:
            score += 6.0 * (len(r.sources) - 1)
        if r.citation_count:
            import math
            score += min(20.0, math.log10(r.citation_count + 1) * 5.0)
        return score

    merged.sort(key=_score, reverse=True)
    top = merged[:limit]
    used_keys = set(existing_keys or set())
    for rec in top:
        key, bib = format_bibtex(rec, used_keys)
        rec.cite_key = key
        rec.bibtex = bib
        used_keys.add(key)
    return top


def search_papers(
    query: str,
    source: str = "all",
    limit: int = 10,
    existing_keys: Optional[Set[str]] = None,
) -> Dict[str, object]:
    """Search papers across academic databases in parallel and generate ready-to-use BibTeX."""
    kind, normalized = detect_query_kind(query)
    if not normalized:
        return {"query": query, "kind": kind, "results": [], "source_errors": {}}

    tasks: Dict[str, Tuple[object, tuple, dict]] = {}
    if kind == "doi":
        tasks["Crossref"] = (search_crossref, (normalized,), {"limit": 1, "is_doi": True})
        if source in {"all", "s2"}:
            tasks["Semantic Scholar"] = (search_semantic_scholar, (normalized,), {"limit": 3})
    elif kind == "arxiv":
        tasks["arXiv"] = (search_arxiv, (normalized,), {"limit": 1, "is_id": True})
        if source in {"all", "crossref"}:
            tasks["Crossref"] = (search_crossref, (f"10.48550/arXiv.{normalized}",), {"limit": 1, "is_doi": True})
    else:
        per_src = max(6, min(12, limit))
        if source in {"all", "dblp"}:
            tasks["DBLP"] = (search_dblp, (normalized,), {"limit": per_src})
        if source in {"all", "crossref"}:
            tasks["Crossref"] = (search_crossref, (normalized,), {"limit": per_src, "is_doi": False})
        if source in {"all", "arxiv"}:
            tasks["arXiv"] = (search_arxiv, (normalized,), {"limit": per_src, "is_id": False})
        if source in {"all", "s2"}:
            tasks["Semantic Scholar"] = (search_semantic_scholar, (normalized,), {"limit": per_src})

    collected: List[PaperRecord] = []
    source_errors: Dict[str, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(tasks))) as pool:
        futs = {
            pool.submit(fn, *args, **kwargs): name
            for name, (fn, args, kwargs) in tasks.items()
        }
        for fut in concurrent.futures.as_completed(futs):
            name = futs[fut]
            try:
                recs = fut.result()
                collected.extend(recs)
            except Exception as exc:
                source_errors[name] = str(exc)[:180]

    # If arXiv ID hit also has a DOI or title, we already merged whatever returned; format & rank
    ranked = merge_and_rank_papers(collected, normalized, existing_keys=existing_keys, limit=limit)
    return {
        "query": query,
        "kind": kind,
        "normalized_query": normalized,
        "results": [r.to_dict() for r in ranked],
        "sources_queried": list(tasks.keys()),
        "source_errors": source_errors,
    }


# ---------- Project .bib File Management ----------
def parse_bib_entries(bib_text: str) -> List[Dict[str, str]]:
    """Extract lightweight metadata (type, key, title, author, year, doi) from a .bib file."""
    entries: List[Dict[str, str]] = []
    for m in _BIB_ENTRY_RE.finditer(bib_text):
        etype = m.group(1).lower()
        if etype in {"comment", "preamble", "string"}:
            continue
        key = m.group(2).strip()
        body = m.group(3)

        def _get_field(fname: str) -> str:
            fm = re.search(
                rf"\b{fname}\s*=\s*(?:\{{([^{{}}]*(?:\{{[^{{}}]*\}}[^{{}}]*)*)\}}|\"([^\"]*)\"|(\d+))",
                body,
                flags=re.IGNORECASE,
            )
            if not fm:
                return ""
            val = fm.group(1) or fm.group(2) or fm.group(3) or ""
            return re.sub(r"\s+", " ", val.replace("{", "").replace("}", "")).strip()

        entries.append(
            {
                "type": etype,
                "key": key,
                "title": _get_field("title"),
                "author": _get_field("author"),
                "year": _get_field("year"),
                "venue": _get_field("booktitle") or _get_field("journal") or _get_field("publisher"),
                "doi": _get_field("doi"),
                "raw": m.group(0).strip(),
            }
        )
    return entries


def resolve_project_bib_files(project_dir: Path, main_file: str = "main.tex") -> Tuple[List[str], str, bool]:
    """Return (all_bib_rel_paths, default_target_bib_rel, has_bibliography_cmd_in_main)."""
    declared: List[str] = []
    main_path = project_dir / main_file
    if main_path.exists():
        try:
            ast = parse_latex(main_path.read_text(encoding="utf-8", errors="ignore"))
            for bf in ast.bib_files:
                rel = bf if bf.endswith(".bib") else f"{bf}.bib"
                if rel not in declared:
                    declared.append(rel)
        except OSError:
            pass

    existing_on_disk = sorted(
        str(p.relative_to(project_dir)).replace("\\", "/")
        for p in project_dir.rglob("*.bib")
        if not any(part.startswith(".") or part == "_build" for part in p.relative_to(project_dir).parts)
    )

    all_bibs = list(declared)
    for b in existing_on_disk:
        if b not in all_bibs:
            all_bibs.append(b)

    default_bib = all_bibs[0] if all_bibs else "refs.bib"
    if default_bib not in all_bibs:
        all_bibs.append(default_bib)

    return all_bibs, default_bib, bool(declared)


def list_project_bib_entries(project_dir: Path, main_file: str = "main.tex") -> Dict[str, object]:
    """List all .bib files and their parsed entries in the project."""
    all_bibs, default_bib, has_bib_cmd = resolve_project_bib_files(project_dir, main_file)
    entries: List[Dict[str, str]] = []
    all_keys: Set[str] = set()
    for rel in all_bibs:
        fp = project_dir / rel
        if fp.exists():
            try:
                parsed = parse_bib_entries(fp.read_text(encoding="utf-8", errors="replace"))
                for item in parsed:
                    item["bib_file"] = rel
                    entries.append(item)
                    all_keys.add(item["key"])
            except OSError:
                pass
    return {
        "bib_files": all_bibs,
        "default_bib": default_bib,
        "has_bibliography_cmd": has_bib_cmd,
        "entries": entries,
        "keys": sorted(all_keys),
    }


def _rewrite_bibtex_key(bibtex: str, new_key: str) -> str:
    return re.sub(r"^(@[A-Za-z]+\s*\{\s*)([^,\s]+)(\s*,)", rf"\g<1>{new_key}\g<3>", bibtex.strip(), count=1)


def _extract_key_from_bibtex(bibtex: str) -> str:
    m = re.match(r"^\s*@[A-Za-z]+\s*\{\s*([^,\s]+)\s*,", bibtex)
    return m.group(1).strip() if m else "ref_entry"


def wire_bibliography_in_tex(source: str, bib_rel_path: str) -> Tuple[str, bool]:
    """If `source` has no \\bibliography or \\addbibresource, insert style + \\bibliography before \\end{document}."""
    ast = parse_latex(source)
    if ast.bib_files or "\\printbibliography" in source:
        return source, False

    stem = bib_rel_path[:-4] if bib_rel_path.endswith(".bib") else bib_rel_path
    cls_name = str(ast.documentclass.get("name", "")) if ast.documentclass else ""
    if cls_name == "IEEEtran":
        style = "IEEEtran"
    elif cls_name == "acmart":
        style = "ACM-Reference-Format"
    else:
        style = "plain"

    snippet = f"\n\\bibliographystyle{{{style}}}\n\\bibliography{{{stem}}}\n"
    if ast.body_end is not None:
        return source[: ast.body_end] + snippet + source[ast.body_end :], True
    return source + snippet, True


def add_bibtex_entry_to_project(
    project_dir: Path,
    bibtex: str,
    bib_file: Optional[str] = None,
    main_file: str = "main.tex",
    title: str = "",
    doi: str = "",
) -> Dict[str, object]:
    """Append a BibTeX entry to the project's `.bib` file with duplicate & key-collision handling."""
    all_bibs, default_bib, has_bib_cmd = resolve_project_bib_files(project_dir, main_file)
    target_rel = (bib_file or default_bib).strip() or "refs.bib"
    if not target_rel.endswith(".bib"):
        target_rel += ".bib"

    resolved = (project_dir / target_rel).resolve()
    root = project_dir.resolve()
    if root not in resolved.parents:
        raise ValueError("非法 .bib 文件路径")

    existing_text = resolved.read_text(encoding="utf-8", errors="replace") if resolved.exists() else ""
    existing_entries = parse_bib_entries(existing_text)
    existing_keys = {e["key"] for e in existing_entries}

    # Check if this exact paper is already present (by DOI or normalized title)
    clean_doi = doi.strip().lower()
    norm_t = _norm_title(title) if title else ""
    for e in existing_entries:
        if clean_doi and e.get("doi", "").strip().lower() == clean_doi:
            return {
                "ok": True,
                "added": False,
                "already_exists": True,
                "cite_key": e["key"],
                "bib_file": target_rel,
                "has_bibliography_cmd": has_bib_cmd,
                "message": f"该文献已存在于 {target_rel} 中（key: {e['key']}）",
            }
        if norm_t and len(norm_t) >= 12 and _norm_title(e.get("title", "")) == norm_t:
            return {
                "ok": True,
                "added": False,
                "already_exists": True,
                "cite_key": e["key"],
                "bib_file": target_rel,
                "has_bibliography_cmd": has_bib_cmd,
                "message": f"同名文献已存在于 {target_rel} 中（key: {e['key']}）",
            }

    # Ensure cite key is unique
    orig_key = _extract_key_from_bibtex(bibtex)
    final_key = orig_key
    if final_key in existing_keys:
        for suffix in "bcdefghijklmnopqrstuvwxyz":
            cand = f"{orig_key}_{suffix}"
            if cand not in existing_keys:
                final_key = cand
                break
        else:
            idx = 2
            while f"{orig_key}_{idx}" in existing_keys:
                idx += 1
            final_key = f"{orig_key}_{idx}"
        bibtex = _rewrite_bibtex_key(bibtex, final_key)

    resolved.parent.mkdir(parents=True, exist_ok=True)
    prefix = ""
    if existing_text and not existing_text.endswith("\n"):
        prefix = "\n\n"
    elif existing_text and not existing_text.endswith("\n\n"):
        prefix = "\n"

    new_content = existing_text + prefix + bibtex.strip() + "\n"
    resolved.write_text(new_content, encoding="utf-8")

    return {
        "ok": True,
        "added": True,
        "already_exists": False,
        "cite_key": final_key,
        "bib_file": target_rel,
        "created_file": not bool(existing_text),
        "has_bibliography_cmd": has_bib_cmd,
        "message": f"已添加 @{final_key} 到 {target_rel}",
    }
