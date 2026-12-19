"""Hard checks done by code, not by the LLM.

CF-1/CF-2: no disclosure text leaks into search queries.
SC-1: every doc_id an agent returns exists in its input slice.
SC-2: every quote is a substring of the doc text.
"""
from __future__ import annotations

import re
import unicodedata

MAX_QUERY_WORDS = 12
MAX_COPIED_RUN = 6  # CF-2: 6+ consecutive disclosure words is a leak


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", s.lower())


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).lower()  # PDF ligatures (ﬁ -> fi) etc.
    s = re.sub(r"[\u2010-\u2015]", "-", s)
    s = re.sub(r"[\u2018\u2019]", "'", s)
    s = re.sub(r"[\u201c\u201d]", '"', s)
    return re.sub(r"\s+", " ", s).strip()


def query_leak_reason(query: str, disclosure: str) -> str | None:
    q = _words(query)
    if not q:
        return "empty"
    if len(q) > MAX_QUERY_WORDS:
        return f"over {MAX_QUERY_WORDS} words"
    d = " " + " ".join(_words(disclosure)) + " "
    for i in range(len(q) - MAX_COPIED_RUN + 1):
        run = " " + " ".join(q[i:i + MAX_COPIED_RUN]) + " "
        if run in d:
            return f"copies {MAX_COPIED_RUN}+ words from the disclosure"
    return None


def filter_queries(queries: list[str], disclosure: str, limit: int) -> tuple[list[str], list[dict]]:
    ok, rejected = [], []
    for q in queries:
        q = q.strip()
        why = query_leak_reason(q, disclosure)
        if why:
            rejected.append({"query": q, "reason": why})
        elif q.lower() not in {x.lower() for x in ok}:
            ok.append(q)
    if len(ok) > limit:
        rejected += [{"query": q, "reason": "over per-run query limit"} for q in ok[limit:]]
        ok = ok[:limit]
    return ok, rejected


def check_hits(hits: list[dict], allowed: dict[str, str]) -> list[str]:
    """Return a list of violations. allowed = {doc_id: doc_text}."""
    errs = []
    for h in hits:
        did = h.get("doc_id")
        if did not in allowed:
            errs.append(f"SC-1: doc_id {did!r} is not in your input")
            continue
        if h.get("match") in ("disclosed", "partial"):
            q = _norm(h.get("quote") or "")
            if not q:
                errs.append(f"SC-2: {did} is rated {h['match']} but has no quote")
            elif q not in _norm(allowed[did]):
                errs.append(f"SC-2: quote for {did} is not verbatim from its text: {h['quote'][:80]!r}")
    return errs
