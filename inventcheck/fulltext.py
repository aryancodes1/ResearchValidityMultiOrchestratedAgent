"""Open-access full texts for the Deep Reader agent.

Sources: arXiv (export.arxiv.org, arXiv's host for programmatic access, at most one request every
3 s) and the open-access PDF link OpenAlex gives. Text is extracted with pypdf and cached. PDFs are
untrusted input: they are only parsed for text, never executed, and the text is passed to agents
as data.
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import threading
import time

import requests

logging.getLogger("pypdf").setLevel(logging.CRITICAL)  # malformed PDFs are common; failures fall back to the abstract
UA = "inventcheck/0.2 (research tool; open-access full-text reader)"
MAX_BYTES = 25 * 1024 * 1024
MAX_CHARS = 120_000
_arxiv_lock = threading.Lock()
_arxiv_last = [0.0]


def _cache_path(root: str, doc_id: str) -> str:
    d = os.path.join(root, "fulltext")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, hashlib.sha256(doc_id.encode()).hexdigest()[:32] + ".txt")


def fetch_fulltext(cache_root: str, doc: dict) -> tuple[str | None, str]:
    """Return (text, note). text is None when no open-access PDF could be read."""
    url = doc.get("pdf_url")
    if not url:
        return None, "no open-access PDF link"
    path = _cache_path(cache_root, doc["doc_id"])
    if os.path.exists(path):
        t = open(path).read()
        return (t or None), ("cached" if t else "cached: unreadable")
    if "arxiv.org" in url:
        with _arxiv_lock:
            wait = 3.1 - (time.time() - _arxiv_last[0])
            if wait > 0:
                time.sleep(wait)
            _arxiv_last[0] = time.time()
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=60, stream=True, allow_redirects=True)
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}"
        buf = io.BytesIO()
        for chunk in r.iter_content(1 << 16):
            buf.write(chunk)
            if buf.tell() > MAX_BYTES:
                return None, "PDF over 25 MB"
        data = buf.getvalue()
        if not data.startswith(b"%PDF"):
            return None, "link did not return a PDF (often a publisher landing page)"
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        pages = []
        for page in reader.pages[:60]:
            try:
                pages.append(page.extract_text() or "")
            except Exception:
                continue
        text = clean(" ".join(pages))
    except Exception as e:  # network or parse error: the agent falls back to the abstract
        return None, f"could not read PDF: {type(e).__name__}"
    open(path, "w").write(text if len(text) > 2000 else "")
    if len(text) <= 2000:
        return None, "PDF had too little extractable text (scanned?)"
    return text, f"{len(text):,} chars"


def clean(t: str) -> str:
    t = re.sub(r"-\s*\n\s*", "", t)            # re-join hyphenated line breaks
    t = re.sub(r"\s+", " ", t).strip()
    cut = re.search(r"\b(References|REFERENCES|Bibliography)\b(?!.*\b(References|REFERENCES)\b)", t[-60000:])
    if cut and len(t) > 20000:                  # drop the reference list: it is not the paper's own content
        t = t[: len(t) - 60000 + cut.start()] if len(t) > 60000 else t[: cut.start()]
    return t[:MAX_CHARS]
