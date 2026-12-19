"""Benchmark answer key (AT-2) from public Google Patents pages.

robots.txt on patents.google.com allows /patent/ pages (and disallows search), so we only read
individual patent pages, slowly, and cache them. For each granted patent we take:
claim 1, priority date, and the references marked "cited by examiner" (patents and non-patent
literature, NPL). NPL items that look like journal papers are the paper-side answer key.
"""
from __future__ import annotations

import html as H
import json
import os
import re
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "cache", "public", "gpatents")
UA = "Mozilla/5.0 (compatible; inventcheck-benchmark/0.1)"
DELAY_S = 2.0
_last = [0.0]


def fetch(pub: str) -> str:
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, pub + ".html")
    if os.path.exists(path):
        return open(path).read()
    wait = DELAY_S - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.time()
    r = requests.get(f"https://patents.google.com/patent/{pub}/en", headers={"User-Agent": UA}, timeout=40)
    r.raise_for_status()
    open(path, "w").write(r.text)
    return r.text


def _txt(s: str) -> str:
    return re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def _rows(h: str, prop: str) -> list[str]:
    return re.findall(rf'<tr itemprop="{prop}" itemscope repeat>(.*?)</tr>', h, re.S)


# NPL that is clearly not a journal/conference paper
NOT_PAPER = re.compile(r"(U\.S\. Appl|Appl\. No|Application No|Office Action|Search Report|Written Opinion|"
                       r"Notice of|translat|Patent Application|Communication|See the Abstract|retrieved|"
                       r"Examination Report|Notification|Wikipedia|Handbook|https?://(?!doi))", re.I)
JOURNALISH = re.compile(r"(\bJ\.|Journal|Chem|Mater|Soc\.|Sci\.|Science|Interfaces|Energy|Adv\.|Nano|Lett\.|"
                        r"Electrochim|Ionics|Power Sources|Nature|\bvol\b|\bpp\.)", re.I)


def looks_like_paper(t: str) -> bool:
    return (len(t) > 40 and not NOT_PAPER.search(t) and bool(re.search(r"(19|20)\d\d", t))
            and bool(JOURNALISH.search(t)))


def parse(pub: str) -> dict:
    h = fetch(pub)
    title = _txt(re.search(r'<meta name="DC.title" content="([^"]*)"', h).group(1)) if 'name="DC.title"' in h else ""
    m = re.search(r'itemprop="priorityDate" datetime="([\d-]+)"', h)
    prio = m.group(1) if m else None
    ab = re.search(r'<div class="abstract"[^>]*>(.*?)</div>', h, re.S)
    claims = re.findall(r'<div class="claim" id="CLM-0*(\d+)"[^>]*>(.*?)</div>\s*</div>', h, re.S)
    claim1 = ""
    for num, body in claims:
        t = _txt(body)
        if "claim-ref" not in body and not re.search(r"\b(of|according to|as claimed in) claim \d", t[:200]):
            claim1 = t
            break
    pats, npl = [], []
    for row in _rows(h, "backwardReferencesOrig") + _rows(h, "backwardReferencesFamily"):
        num = re.search(r'itemprop="publicationNumber">([^<]+)<', row)
        if num:
            pats.append({"pub": num.group(1), "examiner": 'itemprop="examinerCited"' in row,
                         "title": _txt((re.search(r'itemprop="title">(.*?)</td>', row, re.S) or [None, ""])[1])})
    for row in _rows(h, "detailedNonPatentLiterature"):
        t = _txt((re.search(r'itemprop="title">(.*?)</span>', row, re.S) or [None, ""])[1])
        npl.append({"text": t, "examiner": 'itemprop="examinerCited"' in row, "paper": looks_like_paper(t)})
    fwd = re.findall(r'<tr itemprop="forwardReferences(?:Orig|Family)" itemscope repeat>.*?'
                     r'itemprop="publicationNumber">([^<]+)<', h, re.S)
    return {"pub": pub, "title": title, "priority_date": prio, "abstract": _txt(ab.group(1)) if ab else "",
            "claim1": claim1, "cited_patents": pats, "cited_npl": npl, "cited_by": sorted(set(fwd))}


def pick(seeds: list[str], want: int, min_paper_npl: int = 2, max_pages: int = 80) -> list[dict]:
    """Walk 'cited by' links from seed patents; keep granted US patents (B1/B2) whose examiner
    cited >= min_paper_npl papers. Deterministic order."""
    queue, seen, picked = list(seeds), set(), []
    while queue and len(picked) < want and len(seen) < max_pages:
        pub = queue.pop(0)
        if pub in seen:
            continue
        seen.add(pub)
        try:
            p = parse(pub)
        except Exception as e:
            print(f"  skip {pub}: {e}")
            continue
        queue += [x for x in p["cited_by"] if re.match(r"US\d+B[12]$", x) and x not in seen]
        if not re.match(r"US\d+B[12]$", pub) or not p["claim1"] or not p["priority_date"]:
            continue
        exam_papers = [n for n in p["cited_npl"] if n["examiner"] and n["paper"]]
        print(f"  {pub} ({p['priority_date']}): {len(exam_papers)} examiner-cited papers, "
              f"{sum(c['examiner'] for c in p['cited_patents'])} examiner-cited patents")
        if len(exam_papers) >= min_paper_npl:
            picked.append(p)
    return picked


if __name__ == "__main__":
    import sys
    want = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    seeds = sys.argv[2:] or ["US10734673B2"]
    ps = pick(seeds, want)
    os.makedirs(os.path.join(ROOT, "bench", "data"), exist_ok=True)
    with open(os.path.join(ROOT, "bench", "data", "answer_key.json"), "w") as f:
        json.dump(ps, f, indent=1)
    print(f"picked {len(ps)} patents")
