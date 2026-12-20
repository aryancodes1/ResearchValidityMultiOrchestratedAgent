"""Harvest (code only, no LLM). HV-1, HV-3, HV-5, HV-6, HV-7.

Papers: OpenAlex (no key needed).
Patents: India only, via the Lens.org Patent API (needs LENS_API_KEY).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time

import requests

UA = "inventcheck/0.1 (research tool)"
_rate_lock = threading.Lock()
_last_call = [0.0]


class HarvestError(RuntimeError):
    pass


class Cache:
    """Disk cache keyed by request hash (HV-5). Shared: public data only."""

    def __init__(self, root: str):
        self.root = root
        os.makedirs(root, exist_ok=True)
        self.network_calls = 0

    def get(self, url: str, params: dict) -> dict:
        key = hashlib.sha256((url + json.dumps(params, sort_keys=True)).encode()).hexdigest()
        path = os.path.join(self.root, key + ".json")
        if os.path.exists(path):
            with open(path) as f:
                return json.load(f)
        with _rate_lock:  # HV-6: <= 10 req/s
            wait = 0.11 - (time.time() - _last_call[0])
            if wait > 0:
                time.sleep(wait)
            _last_call[0] = time.time()
        key = os.environ.get("OPENALEX_API_KEY")
        if key and "openalex.org" in url:
            params = {**params, "api_key": key}
        for attempt in range(3):
            r = requests.get(url, params=params, headers={"User-Agent": UA}, timeout=30)
            self.network_calls += 1
            if r.status_code == 429 and "budget" not in r.text.lower():
                time.sleep(2 ** attempt)
                continue
            break
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code != 200 or "error" in data:  # never cache failures; fail loudly
            raise HarvestError(f"{url} -> HTTP {r.status_code}: {str(data.get('message') or r.text)[:200]}")
        with open(path, "w") as f:
            json.dump(data, f)
        return data


def openalex_preflight() -> None:
    """One uncached request before any agent runs, so a used-up allowance costs nothing.
    Raises HarvestError if OpenAlex refuses or reports no allowance left."""
    params = {"search": "research", "per_page": 1, "select": "id"}
    key = os.environ.get("OPENALEX_API_KEY")
    if key:
        params["api_key"] = key
    try:
        r = requests.get("https://api.openalex.org/works", params=params, headers={"User-Agent": UA}, timeout=30)
    except requests.RequestException as e:
        raise HarvestError(f"cannot reach api.openalex.org: {type(e).__name__}") from None
    if r.status_code != 200:
        raise HarvestError(f"https://api.openalex.org/works -> HTTP {r.status_code}: {r.text[:200]}")
    left = r.headers.get("x-ratelimit-remaining-usd")
    try:
        if left is not None and float(left) <= 0:
            raise HarvestError("OpenAlex: today's free allowance is used up (HTTP 429 'Insufficient budget' would follow)")
    except ValueError:
        pass


def _abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    pos = {}
    for word, idxs in inv.items():
        for i in idxs:
            pos[i] = word
    return " ".join(pos[i] for i in sorted(pos))


def openalex_search(cache: Cache, query: str, before_date: str | None, from_year: int,
                    per_query: int) -> list[dict]:
    filters = [f"from_publication_date:{from_year}-01-01", "type:article|preprint|review"]
    if before_date:
        filters.append(f"to_publication_date:{before_date}")
    params = {
        "search": query,
        "filter": ",".join(filters),
        "per_page": per_query,
        "select": OA_SELECT,
    }
    return _oa_docs(cache.get("https://api.openalex.org/works", params))


OA_SELECT = ("id,doi,title,publication_year,publication_date,abstract_inverted_index,primary_location,"
             "authorships,cited_by_count,referenced_works,best_oa_location,open_access")


def openalex_by_ids(cache: Cache, work_ids: list[str], before_date: str | None) -> list[dict]:
    """Fetch specific works (e.g. a paper's reference list). Max 50 ids per call."""
    out = []
    for i in range(0, len(work_ids), 50):
        ids = "|".join(w.rsplit("/", 1)[-1] for w in work_ids[i:i + 50])
        f = f"openalex_id:{ids}" + (f",to_publication_date:{before_date}" if before_date else "")
        out += _oa_docs(cache.get("https://api.openalex.org/works",
                                  {"filter": f, "per_page": 50, "select": OA_SELECT}))
    return out


def openalex_cited_by(cache: Cache, work_id: str, before_date: str | None, n: int = 25) -> list[dict]:
    """Works that cite this work (published before the priority date), most cited first."""
    f = f"cites:{work_id.rsplit('/', 1)[-1]}" + (f",to_publication_date:{before_date}" if before_date else "")
    return _oa_docs(cache.get("https://api.openalex.org/works", {
        "filter": f, "per_page": n, "sort": "cited_by_count:desc", "select": OA_SELECT}))


def _pdf_url(w: dict) -> str | None:
    doi = (w.get("doi") or "").lower()
    m = re.search(r"10\.48550/arxiv\.(\S+)$", doi)
    if m:
        return f"https://export.arxiv.org/pdf/{m.group(1)}"
    loc = w.get("best_oa_location") or {}
    url = loc.get("pdf_url") or (w.get("open_access") or {}).get("oa_url")
    if url and "arxiv.org/abs/" in url:
        return url.replace("arxiv.org/abs/", "export.arxiv.org/pdf/")
    return url


def _oa_docs(data: dict) -> list[dict]:
    out = []
    for w in data.get("results", []):
        abstract = _abstract(w.get("abstract_inverted_index"))
        venue = ((w.get("primary_location") or {}).get("source") or {}).get("display_name")
        insts = []
        for a in w.get("authorships", [])[:10]:
            for i in a.get("institutions", []):
                if i.get("display_name") and i["display_name"] not in insts:
                    insts.append(i["display_name"])
        out.append({
            "doc_id": "oa:" + w["id"].rsplit("/", 1)[-1],
            "kind": "paper",
            "title": w.get("title") or "",
            "abstract": abstract,
            "text_quality": "full_abstract" if abstract else "title_only",
            "year": w.get("publication_year"),
            "date": w.get("publication_date"),
            "venue": venue,
            "institutions": insts[:5],
            "cited_by": w.get("cited_by_count", 0),
            "doi": w.get("doi"),
            "url": w.get("doi") or w["id"],
            "refs": [r.rsplit("/", 1)[-1] for r in (w.get("referenced_works") or [])],
            "pdf_url": _pdf_url(w),
        })
    return out


LENS_PATENT_SEARCH = "https://api.lens.org/patent/search"


def _first_text(items) -> str:
    """Lens returns titles/abstracts as lists of {text, lang}; prefer English."""
    items = items or []
    for it in items:
        if (it.get("lang") or "").lower() == "en" and it.get("text"):
            return it["text"]
    return next((it.get("text") for it in items if it.get("text")), "")


def lens_india_search(cache_root: str, query: str, before_date: str | None, limit: int = 25) -> list[dict]:
    """Indian patents only (jurisdiction IN) from the Lens.org Patent API. Needs LENS_API_KEY.

    Full-text search over title, abstract and claims; only documents published before the
    priority date. Written from docs.api.lens.org (request: POST JSON with query/size/include,
    header Authorization: Bearer <token>). UNTESTED against a live response: no key yet.
    IP India's own search (InPASS) has no API and is behind a CAPTCHA, so it is not used.
    """
    key = os.environ.get("LENS_API_KEY")
    if not key:
        return []
    filters = [{"term": {"jurisdiction": "IN"}}]
    if before_date:
        filters.append({"range": {"date_published": {"lt": before_date}}})
    body = {
        "query": {"bool": {
            "must": [{"query_string": {"query": query, "fields": ["title", "abstract", "claim"],
                                       "default_operator": "or"}}],
            "filter": filters}},
        "size": limit,
        "include": ["lens_id", "jurisdiction", "doc_number", "kind", "date_published",
                    "biblio.invention_title", "biblio.parties.applicants", "abstract"],
    }
    os.makedirs(cache_root, exist_ok=True)
    path = os.path.join(cache_root, "lens-in-" + hashlib.sha256(json.dumps(body, sort_keys=True).encode())
                        .hexdigest() + ".json")
    if os.path.exists(path):
        data = json.load(open(path))
    else:
        for attempt in range(4):
            r = requests.post(LENS_PATENT_SEARCH, json=body, timeout=40,
                              headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                       "User-Agent": UA})
            if r.status_code != 429:
                break
            time.sleep(int(r.headers.get("x-rate-limit-retry-after-seconds", 2 ** attempt)))
        if r.status_code != 200:  # never cache failures
            raise HarvestError(f"Lens -> HTTP {r.status_code}: {r.text[:200]}")
        data = r.json()
        json.dump(data, open(path, "w"))
    out = []
    for item in data.get("data", []):
        if item.get("jurisdiction") != "IN":  # belt and braces: India only
            continue
        b = item.get("biblio", {})
        pub = f"IN{item.get('doc_number', '')}{item.get('kind', '')}"
        abstract = _first_text(item.get("abstract"))
        apps = [(a.get("extracted_name") or {}).get("value") for a in (b.get("parties", {}).get("applicants") or [])]
        date = item.get("date_published")
        out.append({
            "doc_id": f"in:{pub}", "kind": "patent", "title": _first_text(b.get("invention_title")),
            "abstract": abstract, "text_quality": "full_abstract" if abstract else "title_only",
            "year": int(date[:4]) if date else None, "date": date, "venue": "Indian Patent Office",
            "institutions": [a for a in apps if a][:5], "cited_by": 0, "doi": None,
            "url": f"https://www.lens.org/lens/patent/{item.get('lens_id')}",
        })
    return out


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", (t or "").lower()).strip()


def dedupe(docs: list[dict]) -> list[dict]:
    """HV-3: same id / DOI / normalized title -> one doc."""
    seen_id, seen_doi, seen_title, out = set(), set(), set(), []
    for d in docs:
        t = norm_title(d["title"])
        if d["doc_id"] in seen_id or (d.get("doi") and d["doi"] in seen_doi) or (t and t in seen_title):
            continue
        seen_id.add(d["doc_id"])
        if d.get("doi"):
            seen_doi.add(d["doi"])
        if t:
            seen_title.add(t)
        out.append(d)
    return out


def doc_text(d: dict) -> str:
    return f"{d['title']}. {d['abstract']}".strip()
